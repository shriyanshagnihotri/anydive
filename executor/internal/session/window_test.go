package session

import (
	"context"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/geom"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
	"github.com/shriyanshagnihotri/anydive/executor/targets/fake"
)

// windowFake is the fake target with a scripted front window.
type windowFake struct {
	*fake.Target
	mu sync.Mutex
	w  targets.Window
}

func (f *windowFake) ActionWindow(context.Context) (targets.Window, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.w, nil
}

func (f *windowFake) set(w targets.Window) {
	f.mu.Lock()
	f.w = w
	f.mu.Unlock()
}

func newWindowHarness(t *testing.T) (*harness, *windowFake) {
	var wf *windowFake
	h := newHarness(t, fastScreen(), Config{}, func(ft *fake.Target) targets.Target {
		wf = &windowFake{Target: ft, w: targets.Window{App: "TextEdit", PID: 10, Title: "note.txt",
			Bounds: &proto.Region{X: 10, Y: 20, Width: 300, Height: 200}}}
		return wf
	})
	return h, wf
}

func TestResultReportsActionWindow(t *testing.T) {
	h, _ := newWindowHarness(t)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	r := b.result(5 * time.Second)
	if r.Status != proto.ResultStatusSucceeded || r.Window == nil || r.Window.App != "TextEdit" ||
		r.Window.Title == nil || *r.Window.Title != "note.txt" || r.Window.Bounds == nil {
		t.Fatalf("result %+v window %+v", r, r.Window)
	}
}

func TestClickRefusedWhenAnotherAppCameForward(t *testing.T) {
	h, wf := newWindowHarness(t)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.result(5 * time.Second)
	// Mail activates itself well after the click settled.
	wf.set(targets.Window{App: "Mail", PID: 20, Title: "Inbox", ActivatedAt: time.Now().Add(windowSettle + time.Second)})
	b.command("c2", "b2", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	r := b.result(5 * time.Second)
	if r.Status != proto.ResultStatusRejected || r.ErrorCode == nil || *r.ErrorCode != proto.ResultErrorCodeStaleFrame ||
		r.Detail == nil || !strings.Contains(*r.Detail, "Mail — Inbox is now in front, was TextEdit — note.txt") {
		t.Fatalf("result %+v", r)
	}
	// Adopted: the next command runs.
	b.command("c3", "b3", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded || r.Window.App != "Mail" {
		t.Fatalf("after adopting: %+v", r)
	}
}

func TestAppSwitchCausedByCommandIsNotRefused(t *testing.T) {
	h, wf := newWindowHarness(t)
	b := h.connect(nil)
	defer b.close()
	b.command("p1", "b1", proto.CommandTypePress, proto.PressArgs{Keys: []string{"cmd", "tab"}}, "")
	b.result(5 * time.Second)
	// The switch the shortcut caused lands just after its result.
	wf.set(targets.Window{App: "Mail", PID: 20, ActivatedAt: time.Now()})
	b.command("t1", "b2", proto.CommandTypeText, proto.TextArgs{Text: "hi"}, "")
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("result %+v", r)
	}
}

func TestPointsToFrameClipsAndScales(t *testing.T) {
	m := geom.Mapper{FrameW: 1000, FrameH: 500, NativeW: 2000, NativeH: 1000, Scale: 2}
	got := pointsToFrame(proto.Region{X: 100, Y: 50, Width: 2000, Height: 100}, m)
	if got == nil || got.X != 100 || got.Y != 50 || got.Width != 900 || got.Height != 100 {
		t.Fatalf("got %+v", got)
	}
	if pointsToFrame(proto.Region{X: 5000, Y: 0, Width: 10, Height: 10}, m) != nil {
		t.Fatal("off-display window must have no bounds")
	}
}

// clickRaises makes the fake's front app change while a click runs, as a
// click on another app's window does.
type clickRaises struct {
	*windowFake
	raise *targets.Window
}

func (f *clickRaises) Do(ctx context.Context, c targets.Command) (targets.Outcome, error) {
	if c.Type == proto.CommandTypeClick && f.raise != nil {
		f.set(*f.raise)
	}
	return f.windowFake.Do(ctx, c)
}

func newClickRaisesHarness(t *testing.T) (*harness, *clickRaises) {
	var cr *clickRaises
	h := newHarness(t, fastScreen(), Config{}, func(ft *fake.Target) targets.Target {
		cr = &clickRaises{windowFake: &windowFake{Target: ft, w: targets.Window{App: "TextEdit", PID: 10, Title: "note.txt"}}}
		return cr
	})
	return h, cr
}

// G-1 live run 2026-12-21: a click meant for a TextEdit document hit a chat
// window beside it; the text planned with it was typed into the chat.
func TestTextAfterAClickThatRaisedAnotherAppIsRefused(t *testing.T) {
	h, cr := newClickRaisesHarness(t)
	b := h.connect(nil)
	defer b.close()
	b.command("c0", "b0", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.result(5 * time.Second)
	cr.raise = &targets.Window{App: "Chat", PID: 30, Title: "Assistant", ActivatedAt: time.Now()}
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("click %+v", r)
	}
	b.command("t1", "b1", proto.CommandTypeText, proto.TextArgs{Text: "Weekly plan"}, "")
	r := b.result(5 * time.Second)
	if r.Status != proto.ResultStatusRejected || r.ErrorCode == nil || *r.ErrorCode != proto.ResultErrorCodeStaleFrame ||
		r.Detail == nil || !strings.Contains(*r.Detail, "the click brought Chat — Assistant to the front, was TextEdit — note.txt") {
		t.Fatalf("text %+v", r)
	}
	// The next batch, planned after looking again, types where the planner now aims.
	cr.raise = nil
	b.command("t2", "b2", proto.CommandTypeText, proto.TextArgs{Text: "x"}, "")
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("next batch %+v", r)
	}
}

func TestTextAfterAClickInTheSameAppRuns(t *testing.T) {
	h, _ := newClickRaisesHarness(t)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.result(5 * time.Second)
	b.command("c2", "b2", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.result(5 * time.Second)
	b.command("t1", "b2", proto.CommandTypeText, proto.TextArgs{Text: "hi"}, "")
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("text %+v", r)
	}
}
