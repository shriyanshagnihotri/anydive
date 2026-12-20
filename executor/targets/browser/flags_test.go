package browser

import (
	"context"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

// launchArgs starts New with a stand-in for Chromium that records its
// arguments and exits, and returns those arguments.
func launchArgs(t *testing.T, headless bool) []string {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("stand-in browser is a shell script")
	}
	dir := t.TempDir()
	out := filepath.Join(dir, "args")
	script := filepath.Join(dir, "chrome")
	body := "#!/bin/sh\nfor a in \"$@\"; do printf '%s\\n' \"$a\"; done > '" + out + "'\nexit 1\n"
	if err := os.WriteFile(script, []byte(body), 0o755); err != nil {
		t.Fatal(err)
	}
	o, err := ParseOptions(map[string]string{OptChrome: script})
	if err != nil {
		t.Fatal(err)
	}
	o.Headless = headless
	// chromedp refuses a visible window without a display; the stand-in needs none.
	if !headless && runtime.GOOS == "linux" && os.Getenv("DISPLAY") == "" && os.Getenv("WAYLAND_DISPLAY") == "" {
		t.Setenv("DISPLAY", ":99")
	}
	_, lerr := New(context.Background(), o)
	if lerr == nil {
		t.Fatal("stand-in browser started")
	}
	b, err := os.ReadFile(out)
	if err != nil {
		t.Fatalf("stand-in browser not run: %v (launch: %v)", err, lerr)
	}
	return strings.Split(strings.TrimSpace(string(b)), "\n")
}

// A headed window behind other windows must keep painting and running
// timers, so the anti-throttling flags are on the command line in both modes.
func TestLaunchKeepsBackgroundWindowsAwake(t *testing.T) {
	for _, headless := range []bool{true, false} {
		args := launchArgs(t, headless)
		has := map[string]bool{}
		var features string
		for _, a := range args {
			has[a] = true
			if v, ok := strings.CutPrefix(a, "--disable-features="); ok {
				features = v
			}
		}
		for _, f := range []string{
			"--disable-backgrounding-occluded-windows",
			"--disable-renderer-backgrounding",
			"--disable-background-timer-throttling",
		} {
			if !has[f] {
				t.Errorf("headless=%v: missing %s in %q", headless, f, args)
			}
		}
		if !strings.Contains(","+features+",", ",CalculateNativeWinOcclusion,") {
			t.Errorf("headless=%v: --disable-features=%q lacks CalculateNativeWinOcclusion", headless, features)
		}
		if has["--headless"] == !headless {
			t.Errorf("headless=%v: args %q", headless, args)
		}
	}
}
