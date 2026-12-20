package session

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/geom"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

func dragCmd(t *testing.T, args string) proto.Command {
	t.Helper()
	f := "f-000001"
	return proto.Command{ID: "c1", Batch: "b1", Revision: 1, State: proto.CommandStateReady,
		Type: proto.CommandTypeDrag, BasedOnFrame: &f, Args: json.RawMessage(args)}
}

func TestValidateDragPath(t *testing.T) {
	ok := `{"from":{"x":1,"y":1},"to":{"x":9,"y":9},"path":[{"x":5,"y":2}],"steps":20,"easing":"ease_in_out"}`
	if _, err := validateCommand(dragCmd(t, ok)); err != nil {
		t.Fatalf("valid path drag refused: %v", err)
	}
	long := make([]proto.Point, 501)
	raw, _ := json.Marshal(proto.DragArgs{To: proto.Point{X: 1, Y: 1}, Path: long})
	for name, args := range map[string]string{
		"empty path": `{"from":{"x":1,"y":1},"to":{"x":9,"y":9},"path":[]}`,
		"long path":  string(raw),
		"steps 1":    `{"from":{"x":1,"y":1},"to":{"x":9,"y":9},"steps":1}`,
		"steps 2001": `{"from":{"x":1,"y":1},"to":{"x":9,"y":9},"steps":2001}`,
		"bad easing": `{"from":{"x":1,"y":1},"to":{"x":9,"y":9},"easing":"bounce"}`,
	} {
		if _, err := validateCommand(dragCmd(t, args)); err == nil {
			t.Errorf("%s accepted", name)
		}
	}
}

func TestMapArgsMapsDragPath(t *testing.T) {
	m := geom.NewMapper(proto.Display{ID: "d", Width: 2560, Height: 1600, Scale: 2}, 1280, 800)
	a := &proto.DragArgs{From: proto.Point{X: 10, Y: 10}, To: proto.Point{X: 20, Y: 20},
		Path: []proto.Point{{X: 100, Y: 200}, {X: 300, Y: 400}}}
	got, err := mapArgs(a, m)
	if err != nil {
		t.Fatal(err)
	}
	d := got.(*proto.DragArgs)
	for i, p := range a.Path {
		if want := m.ToPoint(p); d.Path[i] != want {
			t.Errorf("path[%d] = %+v, want %+v", i, d.Path[i], want)
		}
	}
	if a.Path[0].X != 100 {
		t.Error("mapArgs changed its input")
	}
}

func TestDragPathBoundsButNotFreshness(t *testing.T) {
	a := &proto.DragArgs{From: proto.Point{X: 10, Y: 10}, To: proto.Point{X: 20, Y: 20},
		Path: []proto.Point{{X: 500, Y: 500}}}
	if n := len(points(a)); n != 3 {
		t.Fatalf("points %d", n)
	}
	if n := len(regions(a)); n != 2 {
		t.Fatalf("regions %d", n)
	}
}

// A path point outside the frame is out_of_bounds, like from and to.
func TestDragPathOutOfBounds(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeDrag, proto.DragArgs{From: proto.Point{X: 10, Y: 10},
		To: proto.Point{X: 20, Y: 20}, Path: []proto.Point{{X: 5000, Y: 10}}}, b.latestFrame())
	r := b.result(5 * time.Second)
	if r.Status != proto.ResultStatusRejected || r.ErrorCode == nil || *r.ErrorCode != proto.ResultErrorCodeOutOfBounds ||
		r.Detail == nil || !strings.Contains(*r.Detail, "5000") {
		t.Fatalf("result %+v", r)
	}
	b.command("c2", "b2", proto.CommandTypeDrag, proto.DragArgs{From: proto.Point{X: 10, Y: 10},
		To: proto.Point{X: 20, Y: 20}, Path: []proto.Point{{X: 100, Y: 10}, {X: 100, Y: 100}}}, b.latestFrame())
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("result %+v", r)
	}
}
