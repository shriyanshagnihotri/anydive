// Package geom maps coordinates between the three spaces the executor deals
// with (D-7, A-2.6):
//
//   - frame pixels: what the brain sees and sends (the downscaled frame);
//   - native pixels: what the target captures (display width x height);
//   - display points: what the target's input APIs take (native / scale, so a
//     Retina display with scale 2 has half as many points as pixels).
package geom

import (
	"math"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// Rect is a half-open rectangle [X0,X1) x [Y0,Y1) in some integer space.
type Rect struct{ X0, Y0, X1, Y1 int }

// Empty reports whether r has no area.
func (r Rect) Empty() bool { return r.X1 <= r.X0 || r.Y1 <= r.Y0 }

// Union returns the smallest rect holding both; an empty operand is ignored.
func (r Rect) Union(o Rect) Rect {
	switch {
	case r.Empty():
		return o
	case o.Empty():
		return r
	}
	return Rect{min(r.X0, o.X0), min(r.Y0, o.Y0), max(r.X1, o.X1), max(r.Y1, o.Y1)}
}

// Intersect returns the overlap of r and o (possibly empty).
func (r Rect) Intersect(o Rect) Rect {
	return Rect{max(r.X0, o.X0), max(r.Y0, o.Y0), min(r.X1, o.X1), min(r.Y1, o.Y1)}
}

// FromRegion converts a wire region.
func FromRegion(g proto.Region) Rect {
	return Rect{int(g.X), int(g.Y), int(g.X + g.Width), int(g.Y + g.Height)}
}

// Region converts to a wire region; width and height are at least 1.
func (r Rect) Region() proto.Region {
	return proto.Region{X: int64(r.X0), Y: int64(r.Y0), Width: int64(max(1, r.X1-r.X0)),
		Height: int64(max(1, r.Y1-r.Y0))}
}

// Mapper maps between frame pixels, native pixels and display points for
// one frame size of one display.
type Mapper struct {
	FrameW, FrameH   int
	NativeW, NativeH int
	// Scale is native pixels per display point (2 on Retina).
	Scale float64
}

// NewMapper builds a mapper for display d captured into frames of fw x fh.
func NewMapper(d proto.Display, fw, fh int) Mapper {
	s := d.Scale
	if s <= 0 {
		s = 1
	}
	return Mapper{FrameW: fw, FrameH: fh, NativeW: int(d.Width), NativeH: int(d.Height), Scale: s}
}

// FrameSize returns the frame size for a display downscaled to at most
// maxWidth pixels wide, keeping the aspect ratio. It never upscales.
func FrameSize(nativeW, nativeH, maxWidth int) (int, int) {
	if maxWidth <= 0 || nativeW <= maxWidth {
		return nativeW, nativeH
	}
	f := float64(maxWidth) / float64(nativeW)
	return maxWidth, max(1, int(math.Round(float64(nativeH)*f)))
}

// fx and fy are native pixels per frame pixel.
func (m Mapper) fx() float64 { return float64(m.NativeW) / float64(m.FrameW) }
func (m Mapper) fy() float64 { return float64(m.NativeH) / float64(m.FrameH) }

// PointsW and PointsH are the display size in points.
func (m Mapper) PointsW() int { return max(1, int(math.Round(float64(m.NativeW)/m.Scale))) }

// PointsH is the display height in points.
func (m Mapper) PointsH() int { return max(1, int(math.Round(float64(m.NativeH)/m.Scale))) }

// InFrame reports whether a frame pixel lies inside the frame.
func (m Mapper) InFrame(p proto.Point) bool {
	return p.X >= 0 && p.Y >= 0 && p.X < int64(m.FrameW) && p.Y < int64(m.FrameH)
}

// ToPoint maps the centre of frame pixel p to the display point under it,
// clamped to the display.
func (m Mapper) ToPoint(p proto.Point) proto.Point {
	x := math.Floor((float64(p.X) + 0.5) * m.fx() / m.Scale)
	y := math.Floor((float64(p.Y) + 0.5) * m.fy() / m.Scale)
	return proto.Point{X: clamp(int64(x), int64(m.PointsW()-1)), Y: clamp(int64(y), int64(m.PointsH()-1))}
}

// ToPointDistance maps a distance in frame pixels (scroll dx, dy) to points.
func (m Mapper) ToPointDistance(dx, dy int64) (int64, int64) {
	return int64(math.Round(float64(dx) * m.fx() / m.Scale)), int64(math.Round(float64(dy) * m.fy() / m.Scale))
}

// FrameToNative maps a frame-pixel rect to the native pixels it covers
// (rounded outward, clipped to the display).
func (m Mapper) FrameToNative(r Rect) Rect {
	out := Rect{
		X0: int(math.Floor(float64(r.X0) * m.fx())), Y0: int(math.Floor(float64(r.Y0) * m.fy())),
		X1: int(math.Ceil(float64(r.X1) * m.fx())), Y1: int(math.Ceil(float64(r.Y1) * m.fy())),
	}
	return out.Intersect(Rect{0, 0, m.NativeW, m.NativeH})
}

// NativeToFrame maps a native-pixel rect to the frame pixels it touches
// (rounded outward, clipped to the frame).
func (m Mapper) NativeToFrame(r Rect) Rect {
	out := Rect{
		X0: int(math.Floor(float64(r.X0) / m.fx())), Y0: int(math.Floor(float64(r.Y0) / m.fy())),
		X1: int(math.Ceil(float64(r.X1) / m.fx())), Y1: int(math.Ceil(float64(r.Y1) / m.fy())),
	}
	return out.Intersect(Rect{0, 0, m.FrameW, m.FrameH})
}

// RegionToPoints maps a frame-pixel region to display points, rounded outward.
func (m Mapper) RegionToPoints(g proto.Region) proto.Region {
	r := FromRegion(g)
	kx, ky := m.fx()/m.Scale, m.fy()/m.Scale
	out := Rect{
		X0: int(math.Floor(float64(r.X0) * kx)), Y0: int(math.Floor(float64(r.Y0) * ky)),
		X1: int(math.Ceil(float64(r.X1) * kx)), Y1: int(math.Ceil(float64(r.Y1) * ky)),
	}
	return out.Region()
}

// RegionToFrame maps a display-point region (readback bounds) to frame
// pixels, rounded outward. It does not clip: nodes may extend off screen.
func (m Mapper) RegionToFrame(g proto.Region) proto.Region {
	r := FromRegion(g)
	kx, ky := m.Scale/m.fx(), m.Scale/m.fy()
	out := Rect{
		X0: int(math.Floor(float64(r.X0) * kx)), Y0: int(math.Floor(float64(r.Y0) * ky)),
		X1: int(math.Ceil(float64(r.X1) * kx)), Y1: int(math.Ceil(float64(r.Y1) * ky)),
	}
	return out.Region()
}

func clamp(v, hi int64) int64 {
	return max(0, min(v, hi))
}
