//go:build darwin

package macos

import (
	"image/png"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

// cardShim is the helper binary from ANYDIVE_SHIM or a local build, else
// the test is skipped.
func cardShim(t *testing.T) string {
	t.Helper()
	for _, c := range []string{os.Getenv("ANYDIVE_SHIM"), "../../../bin/anydive-shim",
		"../../../shims/macos/.build/debug/anydive-shim"} {
		if info, err := os.Stat(c); c != "" && err == nil && !info.IsDir() {
			return c
		}
	}
	t.Skip("no anydive-shim build (make build, or set ANYDIVE_SHIM)")
	return ""
}

// TestCardsRenderOffscreen drives the card harness (ADR-0013, UX 4): the
// helper draws an approval and a hand-off card offscreen. Nothing is shown.
func TestCardsRenderOffscreen(t *testing.T) {
	shim := cardShim(t)
	dir := t.TempDir()
	for name, card := range map[string]string{
		"approval": `{"command_id":"c7","summary":"Send the email","timeout_ms":30000}`,
		"handoff":  `{"command_id":"handoff-1","summary":"Sign in, then press ⌥⏎ to continue.","timeout_ms":600000,"kind":"handoff"}`,
	} {
		in := filepath.Join(dir, name+".json")
		out := filepath.Join(dir, name+".png")
		if err := os.WriteFile(in, []byte(card), 0o600); err != nil {
			t.Fatal(err)
		}
		if b, err := exec.Command(shim, "--card", in, "--render", out).CombinedOutput(); err != nil {
			t.Fatalf("%s: %v: %s (is %s older than --card? run make build)", name, err, b, shim)
		}
		f, err := os.Open(out)
		if err != nil {
			t.Fatal(err)
		}
		img, err := png.Decode(f)
		f.Close()
		if err != nil {
			t.Fatal(err)
		}
		b := img.Bounds()
		scale := b.Dx() / 460
		if scale < 1 || b.Dy() != 168*scale {
			t.Fatalf("%s: card image %v", name, b)
		}
		// The margin right of the text is the brand deep blue and opaque.
		r, g, bl, a := img.At(b.Dx()-10*scale, b.Dy()/2).RGBA()
		if a < 0xf000 || bl <= r || bl <= g {
			t.Errorf("%s: centre pixel %x %x %x %x is not deep blue", name, r, g, bl, a)
		}
	}
}
