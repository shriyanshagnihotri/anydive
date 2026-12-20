package browser

import (
	"bytes"
	"context"
	"image"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"

	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/emulation"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// emulateRatio sets the page's device pixel ratio, keeping the viewport.
func emulateRatio(t *testing.T, tg *Target, ratio float64) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if _, err := cdp.Call(ctx, tg.tab, emulation.SetDeviceMetricsOverride, emulation.SetDeviceMetricsOverrideParams{
		Width: int64(tg.opts.Width), Height: int64(tg.opts.Height), DeviceScaleFactor: ratio,
	}); err != nil {
		t.Fatal(err)
	}
}

// clicksLandWhileCapturing clicks a grid of points while frames are captured
// as fast as the target allows, and checks each click reaches the page at the
// point asked for. A screenshot and a pointer event that overlap must not
// shift the pointer event.
func clicksLandWhileCapturing(t *testing.T, tg *Target, base string) {
	t.Helper()
	u := base + "/canvas.html"
	do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{URL: &u})
	eventually(t, "canvas page", func() bool {
		var ready bool
		evalMain(t, tg, "Array.isArray(window.__log)", &ready)
		return ready
	})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	frames, err := tg.StartCapture(ctx, targets.CaptureOptions{MaxFPS: maxFPS})
	if err != nil {
		t.Fatal(err)
	}
	go func() {
		for range frames {
		}
	}()
	var want []proto.Point
	for y := int64(100); y <= 700; y += 300 {
		for x := int64(100); x <= 1100; x += 500 {
			want = append(want, proto.Point{X: x, Y: y})
			do(t, tg, proto.CommandTypeClick, &proto.ClickArgs{X: x, Y: y})
			do(t, tg, proto.CommandTypeDrag, &proto.DragArgs{From: proto.Point{X: x, Y: y},
				To: proto.Point{X: x + 40, Y: y + 20}, DurationMs: ptr(int64(60))})
		}
	}
	var log []pointerEvent
	evalMain(t, tg, "__log", &log)
	var downs []pointerEvent
	for _, e := range log {
		if e.T == "pointerdown" {
			downs = append(downs, e)
		}
		if e.X < 0 || e.Y < 0 || e.X > 1180 || e.Y > 760 {
			t.Errorf("pointer event outside every point sent: %+v", e)
		}
	}
	if len(downs) != 2*len(want) {
		t.Fatalf("%d presses for %d clicks and drags: %+v", len(downs), 2*len(want), downs)
	}
	for i, p := range want {
		for j, d := range downs[2*i : 2*i+2] {
			if d.X != float64(p.X) || d.Y != float64(p.Y) {
				t.Errorf("press %d (%s) for %+v landed at %v,%v", 2*i+j, []string{"click", "drag"}[j], p, d.X, d.Y)
			}
		}
	}
}

// Headless with the page emulated at ratio 2 while the browser's own ratio
// is 1: a screenshot switches ratios, and pointer events must still land in
// CSS pixels.
func TestClicksLandWhenRatiosDiffer(t *testing.T) {
	tg, base := startTarget(t)
	emulateRatio(t, tg, 2)
	clicksLandWhileCapturing(t, tg, base)
}

// chromeAtRatio2 is a stand-in Chromium that starts the real one with a
// device pixel ratio of 2, as on a Retina screen, on any machine.
func chromeAtRatio2(t *testing.T) string {
	t.Helper()
	real := os.Getenv("ANYDIVE_BROWSER_TESTS_CHROME")
	for _, c := range []string{
		"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
		"/Applications/Chromium.app/Contents/MacOS/Chromium",
		"google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "headless-shell",
	} {
		if real != "" {
			break
		}
		if p, err := exec.LookPath(c); err == nil {
			real = p
		}
	}
	if real == "" {
		t.Skip("no Chromium found")
	}
	script := filepath.Join(t.TempDir(), "chrome")
	body := "#!/bin/sh\nexec '" + real + "' --force-device-scale-factor=2 \"$@\"\n"
	if err := os.WriteFile(script, []byte(body), 0o755); err != nil {
		t.Fatal(err)
	}
	return script
}

// atRatio2 checks a target whose window has device pixel ratio 2: the page
// keeps that ratio (never switching while frames are captured), the display
// is described in native pixels with scale 2, a frame is that size, and a
// stroke drawn at CSS points shows at twice those pixels in the frame.
func atRatio2(t *testing.T, tg *Target, base string) {
	t.Helper()
	caps, err := tg.Describe(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	d := caps.Displays[0]
	if d.Width != 2560 || d.Height != 1600 || d.Scale != 2 {
		t.Errorf("display %+v, want 2560x1600 at scale 2", d)
	}
	clicksLandWhileCapturing(t, tg, base)
	var ratios []float64
	evalMain(t, tg, "__ratios", &ratios)
	if len(ratios) != 1 || ratios[0] != 2 {
		t.Errorf("page device pixel ratios seen while capturing: %v, want only 2", ratios)
	}
	shot, err := tg.screenshot(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	img, _, err := image.Decode(bytes.NewReader(shot))
	if err != nil {
		t.Fatal(err)
	}
	if b := img.Bounds(); b.Dx() != 2560 || b.Dy() != 1600 {
		t.Errorf("frame %v, want 2560x1600", b)
	}
	// The drag from (100,100) to (140,120) drew a stroke; its middle, at
	// point (120,110), is at pixel (240,220).
	dark := func(x, y int) bool {
		for dy := -3; dy <= 3; dy++ {
			for dx := -3; dx <= 3; dx++ {
				if r, _, _, _ := img.At(x+dx, y+dy).RGBA(); r < 0x8000 {
					return true
				}
			}
		}
		return false
	}
	if !dark(240, 220) || dark(120, 110) {
		t.Errorf("stroke at pixel (240,220) %v, at (120,110) %v; want only at (240,220)", dark(240, 220), dark(120, 110))
	}
}

// A browser whose own device pixel ratio is 2 (headless, forced) is emulated
// at 2, so frames and input agree on any machine.
func TestRatio2FramesAndInputAgree(t *testing.T) {
	tg, base := startTargetWith(t, map[string]string{OptChrome: chromeAtRatio2(t)})
	atRatio2(t, tg, base)
}

// The same in a headed window at ratio 2: a Retina screen, or a forced ratio
// elsewhere.
func TestHeadedRatio2FramesAndInputAgree(t *testing.T) {
	if os.Getenv("ANYDIVE_HEADED_TESTS") != "1" {
		t.Skip("set ANYDIVE_BROWSER_TESTS=1 ANYDIVE_HEADED_TESTS=1 to run headed checks")
	}
	tg, base := startTargetWith(t, map[string]string{OptHeadless: "false", OptChrome: chromeAtRatio2(t)})
	atRatio2(t, tg, base)
}

// Headed, with the page emulated at a ratio other than the window's own (as
// after moving the window to another screen): clicks and drags still land
// where they are sent while frames are captured.
func TestHeadedClicksLandWhenRatiosDiffer(t *testing.T) {
	if os.Getenv("ANYDIVE_HEADED_TESTS") != "1" {
		t.Skip("set ANYDIVE_BROWSER_TESTS=1 ANYDIVE_HEADED_TESTS=1 to run headed checks")
	}
	tg, base := startTargetWith(t, map[string]string{OptHeadless: "false"})
	other := 2.0
	if tg.ratio != 1 {
		other = 1
	}
	emulateRatio(t, tg, other)
	clicksLandWhileCapturing(t, tg, base)
}
