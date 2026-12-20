package session

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

func TestActionCaptions(t *testing.T) {
	right := proto.MouseButtonRight
	two := int64(2)
	app := "TextEdit"
	link := "https://example.com/reset?token=abc123"
	cases := []struct {
		name string
		args any
		kind targets.OverlayActionKind
		want string
	}{
		{"click", &proto.ClickArgs{X: 1, Y: 2}, targets.ActionClick, "Click"},
		{"right", &proto.ClickArgs{Button: &right}, targets.ActionClick, "Right-click"},
		{"double", &proto.ClickArgs{Count: &two}, targets.ActionClick, "Double-click"},
		{"cmd click", &proto.ClickArgs{Modifiers: []proto.Modifier{proto.ModifierCmd}}, targets.ActionClick, "⌘-Click"},
		{"press", &proto.PressArgs{Keys: []string{"cmd", "s"}}, targets.ActionKey, "Pressing ⌘S"},
		{"enter", &proto.PressArgs{Keys: []string{"Enter"}}, targets.ActionKey, "Pressing ↩"},
		{"hold", &proto.HoldArgs{Key: "shift"}, targets.ActionKey, "Holding ⇧"},
		{"scroll", &proto.ScrollArgs{Dy: 3}, targets.ActionScroll, "Scrolling ↓"},
		{"scroll up", &proto.ScrollArgs{Dy: -3}, targets.ActionScroll, "Scrolling ↑"},
		{"drag", &proto.DragArgs{To: proto.Point{X: 5, Y: 5}}, targets.ActionDrag, "Dragging"},
		{"app", &proto.LaunchArgs{App: &app}, targets.ActionKey, "Opening TextEdit"},
		{"url host only", &proto.LaunchArgs{URL: &link}, targets.ActionKey, "Opening example.com"},
		{"text", &proto.TextArgs{Text: "hunter2 secret!!"}, targets.ActionKey, "Typing (16 chars)"},
		{"one char", &proto.TextArgs{Text: "é"}, targets.ActionKey, "Typing (1 char)"},
	}
	for _, c := range cases {
		a := actionFor(c.args)
		if a == nil || a.Kind != c.kind || a.Caption != c.want {
			t.Errorf("%s: got %+v, want %s %q", c.name, a, c.kind, c.want)
		}
	}
	if a := actionFor(&proto.MoveArgs{X: 7, Y: 9}); a == nil || a.Kind != targets.ActionMove ||
		len(a.Points) != 1 || a.Points[0].X != 7 || a.Caption != "" {
		t.Errorf("move: %+v", a)
	}
	if actionFor(&proto.WaitArgs{}) != nil {
		t.Error("wait must draw nothing")
	}
}

func TestOverlayShowsActionsWithoutTypedText(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.result(5 * time.Second)
	b.command("t1", "b1", proto.CommandTypeText, proto.TextArgs{Text: "do-not-show-me"}, "")
	b.result(5 * time.Second)
	var kinds []targets.OverlayActionKind
	eventually(t, 5*time.Second, "overlay actions", func() bool {
		kinds = kinds[:0]
		for _, u := range h.fake.Overlays() {
			if u.Action != nil {
				kinds = append(kinds, u.Action.Kind)
			}
		}
		return len(kinds) >= 2
	})
	for _, u := range h.fake.Overlays() {
		if u.Action != nil && strings.Contains(u.Action.Caption, "do-not-show-me") {
			t.Fatalf("typed text leaked into the overlay: %q", u.Action.Caption)
		}
	}
	if kinds[0] != targets.ActionClick || kinds[1] != targets.ActionKey {
		t.Fatalf("kinds %v", kinds)
	}
}

func TestHeadlessSessionDrawsNoActions(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	b := connectHeadless(h)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.result(5 * time.Second)
	for _, u := range h.fake.Overlays() {
		if u.Action != nil {
			t.Fatalf("headless run drew %+v", u.Action)
		}
	}
}

// connectHeadless is connect with ready.interactive = false.
func connectHeadless(h *harness) *brain {
	h.t.Helper()
	c, _, err := dial(h.t, h.url(), nil)
	if err != nil {
		h.t.Fatal(err)
	}
	b := &brain{t: h.t, conn: c, in: make(chan proto.Envelope, 1024)}
	go b.readLoop()
	env := b.next(proto.MessageTypeHello, 5*time.Second)
	b.session = env.Session
	if err := json.Unmarshal(env.Body, &b.hello); err != nil {
		h.t.Fatal(err)
	}
	no := false
	b.send(proto.MessageTypeReady, proto.ReadyBody{Version: "0.1", Interactive: &no,
		Capture: proto.CaptureOptions{MaxFps: 10, MaxWidth: 1280, Format: proto.ImageFormatPng}})
	b.send(proto.MessageTypeInstruction, map[string]any{"revision": 1, "source": "text"})
	b.waitFrame(5 * time.Second)
	return b
}

func TestTakeoverShowsPausedThenResuming(t *testing.T) {
	fs := fastScreen()
	id := "c1"
	// The delay keeps c1 running until the takeover reaches the session, so
	// the takeover message precedes c1's result whatever the scheduling.
	fs.Triggers = []proto.Trigger{{On: proto.TriggerOn{Command: &id},
		Do: []proto.Action{{Op: proto.ActionOpTakeover}, {Op: proto.ActionOpDelay, Ms: i64(2000)}}}}
	h := newHarness(t, fs, Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	b.next(proto.MessageTypeTakeover, 5*time.Second)
	b.send(proto.MessageTypeResume, proto.ResumeBody{Revision: 2})
	var labels []string
	eventually(t, 5*time.Second, "paused and resuming labels", func() bool {
		labels = labels[:0]
		for _, u := range h.fake.Overlays() {
			if u.Label != nil {
				labels = append(labels, *u.Label)
			}
		}
		return len(labels) >= 2
	})
	if labels[0] != pausedLabel || labels[1] != resumingLabel {
		t.Fatalf("labels %q", labels)
	}
}
