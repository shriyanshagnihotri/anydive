package session

import (
	"context"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/frames"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/internal/queue"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
	"github.com/shriyanshagnihotri/anydive/executor/targets/fake"
)

// activatingFake can also bring an app back to the front.
type activatingFake struct {
	*windowFake
	apps map[int64]targets.Window
	asks chan int64
}

func (f *activatingFake) ActivateWindow(_ context.Context, pid int64) error {
	w := f.apps[pid]
	w.ActivatedAt = time.Now()
	f.set(w)
	select {
	case f.asks <- pid:
	default:
	}
	return nil
}

func newActivatingHarness(t *testing.T) (*harness, *activatingFake) {
	var af *activatingFake
	h := newHarness(t, fastScreen(), Config{}, func(ft *fake.Target) targets.Target {
		edit := targets.Window{App: "TextEdit", PID: 10, Title: "note.txt",
			Bounds: &proto.Region{X: 10, Y: 20, Width: 300, Height: 200}}
		af = &activatingFake{
			windowFake: &windowFake{Target: ft, w: edit},
			apps:       map[int64]targets.Window{10: edit},
			asks:       make(chan int64, 8),
		}
		return af
	})
	return h, af
}

// stray is a popup app that comes forward on its own, well after the last
// command settled.
func stray() targets.Window {
	return targets.Window{App: "Chat", PID: 30, Title: "Keep computer awake?",
		ActivatedAt: time.Now().Add(windowSettle + time.Second)}
}

func TestKeeperBringsTheActionWindowBackBetweenCommands(t *testing.T) {
	h, af := newActivatingHarness(t)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.result(5 * time.Second)
	af.set(stray())
	select {
	case pid := <-af.asks:
		if pid != 10 {
			t.Fatalf("activated pid %d, want TextEdit's 10", pid)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("the keeper never brought TextEdit back")
	}
}

func TestCommandRunsInTheActionWindowAfterAStraySwitch(t *testing.T) {
	h, af := newActivatingHarness(t)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.result(5 * time.Second)
	frame := b.latestFrame() // planned before the popup came forward
	af.set(stray())
	b.command("c2", "b2", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, frame)
	r := b.result(5 * time.Second)
	if r.Status != proto.ResultStatusSucceeded || r.Window == nil || r.Window.App != "TextEdit" {
		t.Fatalf("result %+v window %+v", r, r.Window)
	}
}

func TestStraySwitchRules(t *testing.T) {
	done := time.Now()
	after := done.Add(windowSettle + time.Second)
	cases := []struct {
		name    string
		state   focusState
		now     targets.Window
		running bool
		want    bool
	}{
		{"popup after the command settled", focusState{pid: 10, doneAt: done}, targets.Window{PID: 30, ActivatedAt: after}, false, true},
		{"same app", focusState{pid: 10, doneAt: done}, targets.Window{PID: 10, ActivatedAt: after}, false, false},
		{"no action window yet", focusState{doneAt: done}, targets.Window{PID: 30, ActivatedAt: after}, false, false},
		{"activation time unknown", focusState{pid: 10, doneAt: done}, targets.Window{PID: 30}, false, false},
		{"effect of the last command", focusState{pid: 10, doneAt: done}, targets.Window{PID: 30, ActivatedAt: done.Add(time.Second)}, false, false},
		{"a command is running", focusState{pid: 10, doneAt: done, busy: true}, targets.Window{PID: 30, ActivatedAt: after}, false, false},
		{"the worker asks during its command", focusState{pid: 10, doneAt: done, busy: true}, targets.Window{PID: 30, ActivatedAt: after}, true, true},
		{"a person used the computer since", focusState{pid: 10, doneAt: done, humanAt: done.Add(time.Second)}, targets.Window{PID: 30, ActivatedAt: after}, false, false},
		{"human input before the command", focusState{pid: 10, doneAt: done, humanAt: done.Add(-time.Second)}, targets.Window{PID: 30, ActivatedAt: after}, false, true},
	}
	for i := range cases {
		c := &cases[i]
		t.Run(c.name, func(t *testing.T) {
			if _, _, got := c.state.stray(c.now, c.running); got != c.want {
				t.Fatalf("stray = %v, want %v", got, c.want)
			}
		})
	}
}

func TestPlannedBefore(t *testing.T) {
	at := time.Now()
	if !plannedBefore(&queue.Entry{Cmd: proto.Command{}}, nil, at) {
		t.Fatal("a command without a frame acts on the focus, which is back")
	}
	id := "f-000001"
	if plannedBefore(&queue.Entry{Cmd: proto.Command{BasedOnFrame: &id}}, (*frames.Pipeline)(nil), at) {
		t.Fatal("an unknown frame must not count as planned before")
	}
}
