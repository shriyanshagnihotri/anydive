package browser

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"runtime"
	"strings"
	"testing"
	"time"

	cdpbrowser "github.com/chromedp/cdproto/browser"
	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/chromedp"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// windowOrder lists on-screen app windows front to back as owner PIDs
// (macOS, through the CoreGraphics window list; reads no window contents).
const windowOrder = `ObjC.import('CoreGraphics');
function run() {
  const ref = $.CGWindowListCopyWindowInfo($.kCGWindowListOptionOnScreenOnly | $.kCGWindowListExcludeDesktopElements, 0);
  const all = ObjC.deepUnwrap(ObjC.castRefToObject(ref));
  return JSON.stringify(all.filter(w => w.kCGWindowLayer === 0).map(w => w.kCGWindowOwnerPID));
}`

// frontIndex is the position of pid's first window in front-to-back order, or -1.
func frontIndex(t *testing.T, pid int) int {
	t.Helper()
	out, err := exec.Command("osascript", "-l", "JavaScript", "-e", windowOrder).Output()
	if err != nil {
		t.Fatalf("window list: %v", err)
	}
	var pids []int
	if err := json.Unmarshal(out, &pids); err != nil {
		t.Fatalf("window list %s: %v", out, err)
	}
	for i, p := range pids {
		if p == pid {
			return i
		}
	}
	return -1
}

// headedCanvas starts a headed target on the canvas page.
func headedCanvas(t *testing.T) *Target {
	t.Helper()
	if runtime.GOOS != "darwin" || os.Getenv("ANYDIVE_HEADED_TESTS") != "1" {
		t.Skip("set ANYDIVE_BROWSER_TESTS=1 ANYDIVE_HEADED_TESTS=1 on macOS to run headed window checks")
	}
	tg, base := startTargetWith(t, map[string]string{OptHeadless: "false"})
	u := base + "/canvas.html"
	do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{URL: &u})
	eventually(t, "canvas page", func() bool {
		var ready bool
		evalMain(t, tg, "Array.isArray(window.__log)", &ready)
		return ready
	})
	return tg
}

// rafIn500ms counts the page's animation frames in half a second.
const rafIn500ms = `new Promise(r => { let n = 0; const f = () => { n++; requestAnimationFrame(f) };
  requestAnimationFrame(f); setTimeout(() => r(n), 500) })`

// strokeAt200 drags across y=200 and reports where the canvas has no ink.
func strokeAt200(t *testing.T, tg *Target) (targets.Outcome, []int) {
	t.Helper()
	out := do(t, tg, proto.CommandTypeDrag, &proto.DragArgs{From: proto.Point{X: 100, Y: 200},
		To: proto.Point{X: 500, Y: 200}, DurationMs: ptr(int64(300))})
	var missing []int
	for _, x := range []int{150, 300, 495} {
		var ink bool
		evalMain(t, tg, fmt.Sprintf("__ink(%d,200)", x), &ink)
		if !ink {
			missing = append(missing, x)
		}
	}
	return out, missing
}

// A headed window that is behind another window keeps rendering, so what the
// target draws paints. The occluder is a second Chromium this test starts
// over the target's window; no other app is touched, and the real pointer is
// never moved.
func TestHeadedOccludedWindowStillPaints(t *testing.T) {
	tg := headedCanvas(t)
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	win, err := cdp.Call(ctx, tg.brw, cdpbrowser.GetWindowForTarget, cdpbrowser.GetWindowForTargetParams{TargetID: tg.tab.TargetID})
	if err != nil {
		t.Fatal(err)
	}
	b := win.Bounds
	opts := append([]chromedp.ExecAllocatorOption{}, chromedp.DefaultExecAllocatorOptions[:]...)
	opts = append(opts, chromedp.VisibleWindow, chromedp.Flag("start-maximized", false),
		chromedp.UserDataDir(t.TempDir()),
		chromedp.WindowSize(int(b.Width)+40, int(b.Height)+40),
		chromedp.Flag("window-position", fmt.Sprintf("%d,%d", *b.Left-20, *b.Top-20)))
	if c := os.Getenv("ANYDIVE_BROWSER_TESTS_CHROME"); c != "" {
		opts = append(opts, chromedp.ExecPath(c))
	}
	actx, acancel := chromedp.NewExecAllocator(context.Background(), opts...)
	defer acancel()
	occ, ocancel := chromedp.NewContext(actx)
	defer ocancel()
	if _, err := chromedp.Run(occ, chromedp.Navigate("data:text/html,<body style='background:#c33'><h1>occluder</h1>")); err != nil {
		t.Fatal(err)
	}
	occPID := chromedp.FromContext(occ).Browser.Process().Pid
	myPID := tg.brw.Process().Pid
	eventually(t, "occluder in front of the target window", func() bool {
		o, m := frontIndex(t, occPID), frontIndex(t, myPID)
		return o >= 0 && m >= 0 && o < m
	})
	var frames int
	evalMain(t, tg, rafIn500ms, &frames)
	out, missing := strokeAt200(t, tg)
	if frames < 10 || len(missing) > 0 {
		t.Fatalf("occluded: %d animation frames in 500 ms, no ink at x=%v", frames, missing)
	}
	if out.Detail != "" {
		t.Errorf("an occluded window needs no recovery, got detail %q", out.Detail)
	}
	if o, m := frontIndex(t, occPID), frontIndex(t, myPID); o > m {
		t.Errorf("the target came to the front although it was visible")
	}
}

// A minimized window, or a hidden app, stops rendering whatever the flags; the
// target brings its own window back before input and says so.
func TestHeadedHiddenWindowIsBroughtBack(t *testing.T) {
	cases := map[string]func(t *testing.T, tg *Target){
		"minimized": func(t *testing.T, tg *Target) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			win, err := cdp.Call(ctx, tg.brw, cdpbrowser.GetWindowForTarget, cdpbrowser.GetWindowForTargetParams{TargetID: tg.tab.TargetID})
			if err != nil {
				t.Fatal(err)
			}
			if _, err := cdp.Call(ctx, tg.brw, cdpbrowser.SetWindowBounds, cdpbrowser.SetWindowBoundsParams{
				WindowID: win.WindowID, Bounds: &cdpbrowser.Bounds{WindowState: cdpbrowser.WindowStateMinimized},
			}); err != nil {
				t.Fatal(err)
			}
		},
		"app hidden": func(t *testing.T, tg *Target) {
			// Hides only the Chromium this test started (its own PID).
			js := fmt.Sprintf("ObjC.import('AppKit'); $.NSRunningApplication.runningApplicationWithProcessIdentifier(%d).hide", tg.brw.Process().Pid)
			if out, err := exec.Command("osascript", "-l", "JavaScript", "-e", js).CombinedOutput(); err != nil {
				t.Fatalf("hide: %v %s", err, out)
			}
		},
	}
	for name, hide := range cases {
		t.Run(name, func(t *testing.T) {
			tg := headedCanvas(t)
			hide(t, tg)
			eventually(t, "page hidden", func() bool {
				var s string
				evalMain(t, tg, "document.visibilityState", &s)
				return s == "hidden"
			})
			out, missing := strokeAt200(t, tg)
			if len(missing) > 0 {
				t.Fatalf("no ink at x=%v", missing)
			}
			if !strings.Contains(out.Detail, "brought it to the front") {
				t.Errorf("detail %q", out.Detail)
			}
		})
	}
}
