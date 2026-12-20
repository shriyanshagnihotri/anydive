package targets

import (
	"math"
	"sort"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// DefaultDragMs is a drag's duration when duration_ms is absent.
const DefaultDragMs = 300

// MinDragSteps is the fewest pointer moves a drag sends between press and
// release. Canvas apps ignore a press and release with no moves between.
const MinDragSteps = 8

// DragDwellMoves extra moves end every drag, one per dragStepEvery after
// duration_ms, settling onto to before the release.
const DragDwellMoves = 3

// dwell is how far past to, in points, each dwell move is.
var dwell = [DragDwellMoves]float64{0.5, 0.25, 0}

// dragStepEvery is the default spacing of moves in time (about one per
// display frame).
const dragStepEvery = 16

// DragSample is one pointer move of a drag: where, and when after the press.
type DragSample struct {
	X, Y float64
	At   time.Duration
}

// DragPlan returns the pointer moves of a drag (RFC 0009) between press at
// a.From and release at a.To, in the units of a's points. The moves follow
// from, path..., to; they come at even times over duration_ms, spaced along
// the path by distance and shaped by easing, and every waypoint is visited.
// The move at the full duration is at a.To; DragDwellMoves more settle
// onto it (the last exactly at a.To). A target sends them in
// order, waiting until each At, with the button held.
func DragPlan(a *proto.DragArgs) []DragSample {
	ms := int64(DefaultDragMs)
	if a.DurationMs != nil {
		ms = max(*a.DurationMs, 0)
	}
	total := time.Duration(ms) * time.Millisecond
	n := max(MinDragSteps, int(ms/dragStepEvery))
	if a.Steps != nil {
		n = int(max(*a.Steps, 2))
	}
	ease, inv := func(t float64) float64 { return t }, func(y float64) float64 { return y }
	if a.Easing != nil && *a.Easing == proto.DragEasingEaseInOut {
		ease = func(t float64) float64 { return t * t * (3 - 2*t) }
		inv = func(y float64) float64 { return invert(ease, y) }
	}

	verts := make([]proto.Point, 0, len(a.Path)+2)
	verts = append(verts, a.From)
	verts = append(verts, a.Path...)
	verts = append(verts, a.To)
	cum := make([]float64, len(verts)) // arc length at each vertex
	for i := 1; i < len(verts); i++ {
		cum[i] = cum[i-1] + math.Hypot(float64(verts[i].X-verts[i-1].X), float64(verts[i].Y-verts[i-1].Y))
	}
	length := cum[len(cum)-1]

	type mark struct {
		s, t float64 // arc length and time fraction
		v    int     // vertex index, or -1 for an interpolated point
	}
	marks := make([]mark, 0, n+len(verts))
	for i := 1; i <= n; i++ {
		t := float64(i) / float64(n)
		marks = append(marks, mark{s: ease(t) * length, t: t, v: -1})
	}
	for v := 1; v < len(verts)-1; v++ {
		var t float64
		switch {
		case length > 0:
			t = inv(cum[v] / length)
		default:
			t = float64(v) / float64(len(verts)-1)
		}
		marks = append(marks, mark{s: cum[v], t: t, v: v})
	}
	// Order by time; at equal time, by arc length so a vertex is never
	// passed and then revisited.
	sort.SliceStable(marks, func(i, j int) bool {
		if marks[i].t != marks[j].t {
			return marks[i].t < marks[j].t
		}
		return marks[i].s < marks[j].s
	})
	out := make([]DragSample, 0, len(marks))
	seg := 0
	for _, m := range marks {
		var x, y float64
		if m.v >= 0 {
			x, y = float64(verts[m.v].X), float64(verts[m.v].Y)
			seg = max(seg, m.v-1)
		} else {
			for seg < len(verts)-2 && cum[seg+1] < m.s {
				seg++
			}
			x, y = along(verts[seg], verts[seg+1], cum[seg], cum[seg+1], m.s)
		}
		out = append(out, DragSample{X: x, Y: y, At: time.Duration(m.t * float64(total)).Round(time.Microsecond)})
	}
	tx, ty := float64(a.To.X), float64(a.To.Y)
	out[len(out)-1] = DragSample{X: tx, Y: ty, At: total}
	// End like a hand does, settling onto to: two moves just past it along
	// the last direction (half and a quarter pixel), then to itself. Apps
	// that smooth strokes drop or trail the last point; without this the
	// stroke ends visibly short of to.
	ux, uy := endDirection(verts)
	for i, f := range dwell {
		out = append(out, DragSample{X: tx + ux*f, Y: ty + uy*f,
			At: total + time.Duration((i+1)*dragStepEvery)*time.Millisecond})
	}
	return out
}

// endDirection is the unit direction of the last segment of non-zero length,
// or zero.
func endDirection(verts []proto.Point) (float64, float64) {
	for i := len(verts) - 1; i > 0; i-- {
		dx, dy := float64(verts[i].X-verts[i-1].X), float64(verts[i].Y-verts[i-1].Y)
		if d := math.Hypot(dx, dy); d > 0 {
			return dx / d, dy / d
		}
	}
	return 0, 0
}

// along interpolates between a (at arc length sa) and b (at sb) at s.
func along(a, b proto.Point, sa, sb, s float64) (float64, float64) {
	f := 1.0
	if sb > sa {
		f = math.Min(1, math.Max(0, (s-sa)/(sb-sa)))
	}
	return float64(a.X) + float64(b.X-a.X)*f, float64(a.Y) + float64(b.Y-a.Y)*f
}

// invert finds t in [0,1] with ease(t) = y for an increasing ease.
func invert(ease func(float64) float64, y float64) float64 {
	lo, hi := 0.0, 1.0
	for range 40 {
		mid := (lo + hi) / 2
		if ease(mid) < y {
			lo = mid
		} else {
			hi = mid
		}
	}
	return (lo + hi) / 2
}
