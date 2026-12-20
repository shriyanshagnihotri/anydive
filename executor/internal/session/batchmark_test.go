package session

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// hot is a region the tests change; clicks at (610,190) land in it.
var hot = proto.Region{X: 600, Y: 180, Width: 40, Height: 40}

func changeOn(id string, extra ...proto.Action) proto.Trigger {
	do := append([]proto.Action{{Op: proto.ActionOpChange, Region: &hot}}, extra...)
	return proto.Trigger{On: proto.TriggerOn{Command: &id}, Do: do}
}

func wantStatus(t *testing.T, r proto.ResultBody, id string, st proto.ResultStatus, code proto.ResultErrorCode) {
	t.Helper()
	if r.ID != id || r.Status != st || (code != "" && (r.ErrorCode == nil || *r.ErrorCode != code)) ||
		(code == "" && r.ErrorCode != nil) {
		t.Fatalf("%s: got %+v (code %v, detail %v)", id, r, deref(r.ErrorCode), deref(r.Detail))
	}
}

// A batch's own earlier commands change the screen where a later command of
// the same batch aims; that later command still runs (RFC 0010). Another
// batch planned on the same old frame is stale there.
func TestBatchOwnChangesDoNotMakeItStale(t *testing.T) {
	fs := fastScreen()
	// The delay keeps c1 running until the change has been captured.
	fs.Triggers = []proto.Trigger{changeOn("c1", proto.Action{Op: proto.ActionOpDelay, Ms: i64(400)})}
	h := newHarness(t, fs, Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	f0 := b.latestFrame()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 100, Y: 100}, f0)
	b.command("c2", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 610, Y: 190}, f0)
	b.command("c3", "b1", proto.CommandTypeDrag, proto.DragArgs{From: proto.Point{X: 605, Y: 185}, To: proto.Point{X: 630, Y: 210}}, f0)
	b.command("c4", "b2", proto.CommandTypeClick, proto.ClickArgs{X: 610, Y: 190}, f0)
	wantStatus(t, b.result(5*time.Second), "c1", proto.ResultStatusSucceeded, "")
	wantStatus(t, b.result(5*time.Second), "c2", proto.ResultStatusSucceeded, "")
	wantStatus(t, b.result(5*time.Second), "c3", proto.ResultStatusSucceeded, "")
	wantStatus(t, b.result(5*time.Second), "c4", proto.ResultStatusRejected, proto.ResultErrorCodeStaleFrame)
}

// A change captured after based_on_frame but before the batch's first
// command started is not the batch's own: still stale.
func TestChangeBeforeBatchStartStillStale(t *testing.T) {
	fs := fastScreen()
	fs.Triggers = []proto.Trigger{changeOn("c1")}
	h := newHarness(t, fs, Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	f0 := b.latestFrame()
	b.command("c1", "b1", proto.CommandTypeWait, map[string]any{"ms": 10}, "")
	wantStatus(t, b.result(5*time.Second), "c1", proto.ResultStatusSucceeded, "")
	eventually(t, 5*time.Second, "frame showing the change", func() bool { return b.latestFrame() != f0 })
	b.command("c2", "b2", proto.CommandTypePress, proto.PressArgs{Keys: []string{"a"}}, "")
	b.command("c3", "b2", proto.CommandTypeClick, proto.ClickArgs{X: 610, Y: 190}, f0)
	b.command("c4", "b2", proto.CommandTypeClick, proto.ClickArgs{X: 100, Y: 100}, f0)
	wantStatus(t, b.result(5*time.Second), "c2", proto.ResultStatusSucceeded, "")
	r := b.result(5 * time.Second)
	wantStatus(t, r, "c3", proto.ResultStatusRejected, proto.ResultErrorCodeStaleFrame)
	if r.Detail == nil || !strings.Contains(*r.Detail, "before batch b2 started") {
		t.Fatalf("detail %v", deref(r.Detail))
	}
	wantStatus(t, b.result(5*time.Second), "c4", proto.ResultStatusSkipped, proto.ResultErrorCodeBatchHalted)
}

// Takeover ends the batch's claim on later changes: a change during a
// takeover between two commands of a batch makes the rest of it stale after
// resume, though nothing of the batch failed.
func TestTakeoverClearsBatchMark(t *testing.T) {
	fs := fastScreen()
	tk := proto.TakeoverKindMouse
	fs.Triggers = []proto.Trigger{{On: proto.TriggerOn{AfterMs: i64(800)},
		Do: []proto.Action{{Op: proto.ActionOpTakeover, Kind: &tk}, {Op: proto.ActionOpChange, Region: &hot}}}}
	h := newHarness(t, fs, Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	f0 := b.latestFrame()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 100, Y: 100}, f0)
	wantStatus(t, b.result(5*time.Second), "c1", proto.ResultStatusSucceeded, "")
	b.next(proto.MessageTypeTakeover, 5*time.Second)
	eventually(t, 5*time.Second, "frame showing the change", func() bool {
		f := b.frame(b.latestFrame())
		return f.ChangedRegion != nil && f.ChangedRegion.X <= 610 && f.ChangedRegion.X+f.ChangedRegion.Width > 610
	})
	b.send(proto.MessageTypeResume, proto.ResumeBody{Revision: 2})
	raw, _ := json.Marshal(proto.ClickArgs{X: 610, Y: 190})
	b.send(proto.MessageTypeCommand, map[string]any{"id": "c2", "batch": "b1", "revision": 2, "state": "ready",
		"type": proto.CommandTypeClick, "args": json.RawMessage(raw), "based_on_frame": f0})
	wantStatus(t, b.result(5*time.Second), "c2", proto.ResultStatusRejected, proto.ResultErrorCodeStaleFrame)
}

// A read-only inspect is never stale: not right after the brain's own Cmd-S
// changed the screen (macOS G-1, textedit-hello-save), not in a later batch,
// and not on a frame the executor no longer knows (RFC 0010).
func TestInspectIsNeverStale(t *testing.T) {
	fs := fastScreen()
	whole := proto.Region{X: 0, Y: 0, Width: 1280, Height: 800}
	id := "c1"
	fs.Triggers = []proto.Trigger{{On: proto.TriggerOn{Command: &id}, Do: []proto.Action{
		{Op: proto.ActionOpChange, Region: &whole}, {Op: proto.ActionOpDelay, Ms: i64(300)}}}}
	h := newHarness(t, fs, Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	f0 := b.latestFrame()
	b.command("c1", "b1", proto.CommandTypePress, proto.PressArgs{Keys: []string{"cmd", "s"}}, "")
	b.command("c2", "b1", proto.CommandTypeInspect, proto.InspectArgs{Kind: proto.InspectKindText, Region: &hot}, f0)
	wantStatus(t, b.result(5*time.Second), "c1", proto.ResultStatusSucceeded, "")
	b.next(proto.MessageTypeReadback, 5*time.Second)
	wantStatus(t, b.result(5*time.Second), "c2", proto.ResultStatusSucceeded, "")
	b.command("c3", "b2", proto.CommandTypeInspect, proto.InspectArgs{Kind: proto.InspectKindText, Region: &hot}, f0)
	b.next(proto.MessageTypeReadback, 5*time.Second)
	wantStatus(t, b.result(5*time.Second), "c3", proto.ResultStatusSucceeded, "")
	b.command("c4", "b3", proto.CommandTypeInspect, proto.InspectArgs{Kind: proto.InspectKindText, Region: &hot}, "f-999999")
	b.next(proto.MessageTypeReadback, 5*time.Second)
	wantStatus(t, b.result(5*time.Second), "c4", proto.ResultStatusSucceeded, "")
	// A click in the same spot from that old frame is still stale.
	b.command("c5", "b4", proto.CommandTypeClick, proto.ClickArgs{X: 610, Y: 190}, f0)
	wantStatus(t, b.result(5*time.Second), "c5", proto.ResultStatusRejected, proto.ResultErrorCodeStaleFrame)
}
