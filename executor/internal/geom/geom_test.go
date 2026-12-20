package geom

import (
	"testing"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

func disp(w, h int64, s float64) proto.Display {
	return proto.Display{ID: "d", Width: w, Height: h, Scale: s, Primary: true}
}

func TestFrameSize(t *testing.T) {
	cases := []struct{ nw, nh, mw, fw, fh int }{
		{1280, 800, 1280, 1280, 800},
		{1280, 800, 640, 640, 400},
		{2560, 1600, 1280, 1280, 800},
		{5120, 2880, 1280, 1280, 720},
		{3024, 1964, 1280, 1280, 831},
		{800, 600, 1280, 800, 600}, // never upscales
	}
	for _, c := range cases {
		fw, fh := FrameSize(c.nw, c.nh, c.mw)
		if fw != c.fw || fh != c.fh {
			t.Errorf("FrameSize(%d,%d,%d) = %d,%d want %d,%d", c.nw, c.nh, c.mw, fw, fh, c.fw, c.fh)
		}
	}
}

func TestToPoint(t *testing.T) {
	cases := []struct {
		name   string
		d      proto.Display
		fw, fh int
		in     proto.Point
		want   proto.Point
	}{
		{"identity", disp(1280, 800, 1), 1280, 800, proto.Point{X: 640, Y: 212}, proto.Point{X: 640, Y: 212}},
		{"retina 2x, frame = points", disp(2560, 1600, 2), 1280, 800, proto.Point{X: 640, Y: 212}, proto.Point{X: 640, Y: 212}},
		{"retina, frame half of points", disp(5120, 2880, 2), 1280, 720, proto.Point{X: 100, Y: 50}, proto.Point{X: 201, Y: 101}},
		{"downscaled 1x", disp(2560, 1440, 1), 1280, 720, proto.Point{X: 0, Y: 0}, proto.Point{X: 1, Y: 1}},
		{"retina, frame larger than points", disp(1280, 800, 2), 1280, 800, proto.Point{X: 639, Y: 399}, proto.Point{X: 319, Y: 199}},
		{"last pixel clamps", disp(2560, 1600, 2), 1280, 800, proto.Point{X: 1279, Y: 799}, proto.Point{X: 1279, Y: 799}},
	}
	for _, c := range cases {
		m := NewMapper(c.d, c.fw, c.fh)
		if got := m.ToPoint(c.in); got != c.want {
			t.Errorf("%s: ToPoint(%v) = %v want %v", c.name, c.in, got, c.want)
		}
	}
}

func TestRoundTripRegions(t *testing.T) {
	m := NewMapper(disp(5120, 2880, 2), 1280, 720)
	pts := m.RegionToPoints(proto.Region{X: 10, Y: 20, Width: 30, Height: 40})
	if pts != (proto.Region{X: 20, Y: 40, Width: 60, Height: 80}) {
		t.Errorf("RegionToPoints = %+v", pts)
	}
	back := m.RegionToFrame(pts)
	if back != (proto.Region{X: 10, Y: 20, Width: 30, Height: 40}) {
		t.Errorf("RegionToFrame = %+v", back)
	}
	n := m.FrameToNative(Rect{10, 10, 11, 11})
	if n != (Rect{40, 40, 44, 44}) {
		t.Errorf("FrameToNative = %+v", n)
	}
	if f := m.NativeToFrame(Rect{41, 41, 42, 42}); f != (Rect{10, 10, 11, 11}) {
		t.Errorf("NativeToFrame = %+v", f)
	}
	if f := m.NativeToFrame(Rect{5000, 2800, 6000, 3000}); f.X1 != 1280 || f.Y1 != 720 {
		t.Errorf("NativeToFrame not clipped: %+v", f)
	}
	if dx, dy := m.ToPointDistance(10, -5); dx != 20 || dy != -10 {
		t.Errorf("ToPointDistance = %d,%d", dx, dy)
	}
}

func TestRectOps(t *testing.T) {
	a, b := Rect{0, 0, 10, 10}, Rect{5, 5, 20, 20}
	if a.Union(b) != (Rect{0, 0, 20, 20}) || a.Intersect(b) != (Rect{5, 5, 10, 10}) {
		t.Error("union/intersect")
	}
	if !(Rect{}).Empty() || (Rect{}).Union(a) != a || a.Union(Rect{}) != a {
		t.Error("empty handling")
	}
	if !a.Intersect(Rect{20, 20, 30, 30}).Empty() {
		t.Error("disjoint intersect not empty")
	}
	if g := (Rect{3, 4, 3, 4}).Region(); g.Width != 1 || g.Height != 1 {
		t.Errorf("Region min size: %+v", g)
	}
	m := NewMapper(disp(100, 100, 0), 100, 100)
	if !m.InFrame(proto.Point{X: 99, Y: 0}) || m.InFrame(proto.Point{X: 100, Y: 0}) || m.InFrame(proto.Point{X: -1, Y: 0}) {
		t.Error("InFrame")
	}
}
