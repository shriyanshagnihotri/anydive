//go:build darwin

package macos

import (
	"image/png"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

// builtShim is the helper binary from ANYDIVE_SHIM or a local build, else
// the test is skipped. Used by harness tests that need no permission.
func builtShim(t *testing.T) string {
	t.Helper()
	candidates := []string{os.Getenv("ANYDIVE_SHIM"), "../../../bin/anydive-shim",
		"../../../shims/macos/.build/debug/anydive-shim", "../../../shims/macos/.build/release/anydive-shim"}
	for _, c := range candidates {
		if c == "" {
			continue
		}
		if info, err := os.Stat(c); err == nil && !info.IsDir() {
			return c
		}
	}
	t.Skip("no anydive-shim build (make build, or set ANYDIVE_SHIM)")
	return ""
}

// TestMarksRenderOffscreen drives the pointing and labelling harness
// (ADR-0013, UX 3): the helper renders marks into a PNG of a synthetic,
// transparent display. Nothing is shown and no screen is read.
func TestMarksRenderOffscreen(t *testing.T) {
	shim := builtShim(t)
	dir := t.TempDir()
	in := filepath.Join(dir, "marks.json")
	out := filepath.Join(dir, "marks.png")
	marks := `{"marks":[{"kind":"ring","region":{"x":200,"y":150,"width":160,"height":40},"text":"Save"},
{"kind":"arrow","region":{"x":200,"y":150,"width":160,"height":40}},
{"kind":"strokes","strokes":[{"points":[{"x":500,"y":500},{"x":700,"y":500}]}]}]}`
	if err := os.WriteFile(in, []byte(marks), 0o600); err != nil {
		t.Fatal(err)
	}
	if b, err := exec.Command(shim, "--render-marks", in, "--out", out, "--size", "1280x800").CombinedOutput(); err != nil {
		t.Fatalf("render: %v: %s", err, b)
	}
	f, err := os.Open(out)
	if err != nil {
		t.Fatalf("%v: is %s older than --render-marks? run make build", err, shim)
	}
	defer f.Close()
	img, err := png.Decode(f)
	if err != nil {
		t.Fatal(err)
	}
	scale := img.Bounds().Dx() / 1280 // 2 on Retina
	if scale < 1 || img.Bounds().Dy() != 800*scale {
		t.Fatalf("image %v for a 1280x800 display", img.Bounds())
	}
	alpha := func(x, y int) uint32 { _, _, _, a := img.At(x*scale, y*scale).RGBA(); return a }
	// The ring is an ellipse around the region padded by 8: its left edge is at x 192, y 170.
	if alpha(192, 170) == 0 {
		t.Error("no ring at the region's left edge")
	}
	if alpha(600, 500) == 0 {
		t.Error("no stroke where the stroke runs")
	}
	if alpha(280, 170) != 0 || alpha(1000, 100) != 0 {
		t.Error("marks drew where nothing was asked for")
	}
	// The label pill sits above the ring, centred on it.
	if alpha(280, 125) == 0 {
		t.Error("no label above the ring")
	}
}
