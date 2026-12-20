package targets

import (
	"math"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

func i64p(v int64) *int64 { return &v }

// body drops the dwell moves at the end of a plan.
func body(t *testing.T, plan []DragSample) []DragSample {
	t.Helper()
	if len(plan) < DragDwellMoves+1 {
		t.Fatalf("plan too short: %+v", plan)
	}
	return plan[:len(plan)-DragDwellMoves]
}

func TestDragPlanStraightHasIntermediateMoves(t *testing.T) {
	plan := body(t, DragPlan(&proto.DragArgs{From: proto.Point{X: 0, Y: 0}, To: proto.Point{X: 100, Y: 0}, DurationMs: i64p(0)}))
	if len(plan) != MinDragSteps {
		t.Fatalf("got %d moves, want %d", len(plan), MinDragSteps)
	}
	for i, s := range plan {
		want := 100 * float64(i+1) / float64(MinDragSteps)
		if math.Abs(s.X-want) > 1e-9 || s.Y != 0 || s.At != 0 {
			t.Fatalf("move %d = %+v, want x %v at 0", i, s, want)
		}
	}
}

func TestDragPlanEndsSettlingOntoTo(t *testing.T) {
	plan := DragPlan(&proto.DragArgs{From: proto.Point{X: 0, Y: 0}, To: proto.Point{X: 100, Y: 0}, DurationMs: i64p(100)})
	tail := plan[len(plan)-DragDwellMoves-1:]
	want := []DragSample{{X: 100, Y: 0, At: 100 * time.Millisecond}, {X: 100.5, Y: 0, At: 116 * time.Millisecond},
		{X: 100.25, Y: 0, At: 132 * time.Millisecond}, {X: 100, Y: 0, At: 148 * time.Millisecond}}
	for i := range want {
		if tail[i] != want[i] {
			t.Fatalf("tail %+v, want %+v", tail, want)
		}
	}
	// Zero length: no direction, the dwell stays on to.
	still := DragPlan(&proto.DragArgs{From: proto.Point{X: 5, Y: 5}, To: proto.Point{X: 5, Y: 5}})
	for _, s := range still {
		if s.X != 5 || s.Y != 5 {
			t.Fatalf("%+v", s)
		}
	}
}

func TestDragPlanDefaultsFollowDuration(t *testing.T) {
	plan := body(t, DragPlan(&proto.DragArgs{From: proto.Point{X: 0, Y: 0}, To: proto.Point{X: 10, Y: 10}}))
	if len(plan) != DefaultDragMs/16 {
		t.Fatalf("got %d moves", len(plan))
	}
	if plan[len(plan)-1].At != DefaultDragMs*time.Millisecond {
		t.Fatalf("last at %v", plan[len(plan)-1].At)
	}
}

func TestDragPlanVisitsEveryWaypointInOrder(t *testing.T) {
	path := []proto.Point{{X: 50, Y: 0}, {X: 50, Y: 50}, {X: 0, Y: 50}}
	a := &proto.DragArgs{From: proto.Point{X: 0, Y: 0}, To: proto.Point{X: 0, Y: 0}, Path: path,
		DurationMs: i64p(400), Steps: i64p(4)}
	full := DragPlan(a)
	plan := body(t, full)
	next := 0
	var prev time.Duration
	for _, s := range full {
		if s.At < prev {
			t.Fatalf("time goes back: %+v", full)
		}
		prev = s.At
	}
	for _, s := range plan {
		if next < len(path) && s.X == float64(path[next].X) && s.Y == float64(path[next].Y) {
			next++
		}
		// Every move lies on the square's outline.
		onEdge := s.X == 0 || s.X == 50 || s.Y == 0 || s.Y == 50
		if !onEdge {
			t.Fatalf("move off the path: %+v", s)
		}
	}
	if next != len(path) {
		t.Fatalf("visited %d of %d waypoints: %+v", next, len(path), plan)
	}
	if len(plan) != 4+len(path) {
		t.Fatalf("got %d moves", len(plan))
	}
	if last := plan[len(plan)-1]; last.X != 0 || last.Y != 0 || last.At != 400*time.Millisecond {
		t.Fatalf("last %+v", last)
	}
	if end := full[len(full)-1]; end.X != 0 || end.Y != 0 {
		t.Fatalf("plan ends at %+v", end)
	}
	// Distance-spaced: the waypoint at half the length comes at half the time.
	for _, s := range plan {
		if s.X == 50 && s.Y == 50 && s.At != 200*time.Millisecond {
			t.Fatalf("midpoint at %v", s.At)
		}
	}
}

func TestDragPlanEaseInOutIsSlowAtTheEnds(t *testing.T) {
	e := proto.DragEasingEaseInOut
	plan := DragPlan(&proto.DragArgs{From: proto.Point{X: 0, Y: 0}, To: proto.Point{X: 100, Y: 0},
		DurationMs: i64p(100), Steps: i64p(10), Easing: &e})
	first, mid := plan[0].X, plan[5].X-plan[4].X
	if first >= mid {
		t.Fatalf("first step %v not shorter than middle step %v", first, mid)
	}
	if plan[4].X != 50 {
		t.Fatalf("half time at x %v", plan[4].X)
	}
}

func TestDragPlanZeroLength(t *testing.T) {
	plan := body(t, DragPlan(&proto.DragArgs{From: proto.Point{X: 5, Y: 5}, To: proto.Point{X: 5, Y: 5},
		Path: []proto.Point{{X: 5, Y: 5}}, Steps: i64p(3)}))
	if len(plan) != 4 {
		t.Fatalf("got %d", len(plan))
	}
	for _, s := range plan {
		if s.X != 5 || s.Y != 5 {
			t.Fatalf("%+v", s)
		}
	}
}
