package session

import (
	"context"
	"encoding/json"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
	"github.com/shriyanshagnihotri/anydive/executor/targets/fake"
)

// twoDisplays is the window fake with a second display of the same size
// and a record of the displays capture started on.
type twoDisplays struct {
	*windowFake
	mu       sync.Mutex
	captured []string
}

func (f *twoDisplays) Describe(ctx context.Context) (targets.Capabilities, error) {
	caps, err := f.windowFake.Describe(ctx)
	if err != nil || len(caps.Displays) == 0 {
		return caps, err
	}
	second := caps.Displays[0]
	second.ID, second.Primary = "second", false
	caps.Displays = append(caps.Displays, second)
	return caps, nil
}

func (f *twoDisplays) StartCapture(ctx context.Context, o targets.CaptureOptions) (<-chan targets.Frame, error) {
	f.mu.Lock()
	f.captured = append(f.captured, o.Display)
	f.mu.Unlock()
	raw, err := f.windowFake.StartCapture(ctx, o)
	if err != nil || o.Display == "" {
		return raw, err
	}
	out := make(chan targets.Frame)
	go func() { // the fake has one display; tag its frames as the one asked for
		defer close(out)
		for fr := range raw {
			fr.Display = o.Display
			select {
			case out <- fr:
			case <-ctx.Done():
				return
			}
		}
	}()
	return out, nil
}

func (f *twoDisplays) starts() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return slices.Clone(f.captured)
}

func newTwoDisplayHarness(t *testing.T, startOn string) (*harness, *twoDisplays) {
	var td *twoDisplays
	h := newHarness(t, fastScreen(), Config{}, func(ft *fake.Target) targets.Target {
		td = &twoDisplays{windowFake: &windowFake{Target: ft, w: targets.Window{
			App: "TextEdit", PID: 10, Display: startOn, Bounds: &proto.Region{X: 10, Y: 20, Width: 300, Height: 200}}}}
		return td
	})
	return h, td
}

func TestCaptureStartsOnTheActionWindowsDisplay(t *testing.T) {
	h, td := newTwoDisplayHarness(t, "second")
	b := h.connect(nil)
	defer b.close()
	if got := td.starts(); len(got) != 1 || got[0] != "second" {
		t.Fatalf("capture started on %v", got)
	}
}

func TestCaptureFollowsTheWindowToAnotherDisplay(t *testing.T) {
	h, td := newTwoDisplayHarness(t, "")
	b := h.connect(nil)
	defer b.close()
	primary := td.starts()[0]
	old := b.latestFrame()
	// The click moves the window to the second display.
	td.set(targets.Window{App: "TextEdit", PID: 10, Display: "second", Bounds: &proto.Region{X: 5, Y: 5, Width: 100, Height: 100}})
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, old)
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("click: %+v", r)
	}
	eventually(t, 5*time.Second, "capture on the second display", func() bool {
		s := td.starts()
		return len(s) == 2 && s[0] == primary && s[1] == "second"
	})
	eventually(t, 5*time.Second, "a frame of the new display", func() bool { return b.latestFrame() != old })
	b.mu.Lock()
	ids := slices.Clone(b.frames)
	b.mu.Unlock()
	seen := map[string]bool{}
	for _, id := range ids {
		if seen[id] {
			t.Fatalf("frame id %s sent twice across the move: %v", id, ids)
		}
		seen[id] = true
	}
	// A command planned on the old display's frame is stale.
	b.command("c2", "b2", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, old)
	r := b.result(5 * time.Second)
	if r.Status != proto.ResultStatusRejected || *r.ErrorCode != proto.ResultErrorCodeStaleFrame ||
		!strings.Contains(*r.Detail, "unknown frame") {
		t.Fatalf("old frame: %+v", r)
	}
	b.command("c3", "b3", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("new frame: %+v", r)
	}
}

func TestNamedDisplayIsNotFollowed(t *testing.T) {
	h, td := newTwoDisplayHarness(t, "second")
	b := connectOn(h, "main")
	defer b.close()
	if got := td.starts(); len(got) != 1 || got[0] != "main" {
		t.Fatalf("capture started on %v; ready named main", got)
	}
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("click: %+v", r)
	}
	time.Sleep(200 * time.Millisecond)
	if got := td.starts(); len(got) != 1 {
		t.Fatalf("capture moved to %v although ready named main", got)
	}
}

// connectOn is connect with ready naming a display.
func connectOn(h *harness, display string) *brain {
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
	b.send(proto.MessageTypeReady, proto.ReadyBody{Version: "0.1",
		Capture: proto.CaptureOptions{MaxFps: 10, MaxWidth: 1280, Format: proto.ImageFormatPng, Display: &display}})
	b.send(proto.MessageTypeInstruction, map[string]any{"revision": 1, "source": "text"})
	b.waitFrame(5 * time.Second)
	return b
}
