package fake

import (
	"context"
	"encoding/json"
	"errors"
	"image"
	"os"
	"path/filepath"
	"slices"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

func ptr[T any](v T) *T { return &v }

func mustScript(t *testing.T, fs proto.FakeScreen) *Target {
	t.Helper()
	tg, err := NewFromScript(fs)
	if err != nil {
		t.Fatal(err)
	}
	return tg
}

func TestRegisteredAndDefaults(t *testing.T) {
	f, ok := targets.Lookup(Name)
	if !ok {
		t.Fatal("fake not registered")
	}
	tg, err := f(context.Background(), map[string]string{})
	if err != nil {
		t.Fatal(err)
	}
	caps, _ := tg.Describe(context.Background())
	if caps.Target != Name || len(caps.Displays) != 1 || caps.Displays[0].Width != 1280 {
		t.Errorf("caps = %+v", caps)
	}
	if len(caps.Commands) != 12 || len(caps.InspectKinds) != 4 || !caps.Overlay || !caps.HumanInput {
		t.Errorf("caps = %+v", caps)
	}
}

func TestLoadScriptFile(t *testing.T) {
	p := filepath.Join(t.TempDir(), "s.json")
	if err := os.WriteFile(p, []byte(`{"display":{"id":"d2","width":2560,"height":1600,"scale":2,"primary":true},"overlay":false}`), 0o600); err != nil {
		t.Fatal(err)
	}
	tg, err := New(p)
	if err != nil {
		t.Fatal(err)
	}
	caps, _ := tg.Describe(context.Background())
	if caps.Displays[0].ID != "d2" || caps.Overlay {
		t.Errorf("caps = %+v", caps)
	}
	if _, err := New(filepath.Join(t.TempDir(), "missing.json")); err == nil {
		t.Error("missing script accepted")
	}
	bad := filepath.Join(t.TempDir(), "bad.json")
	_ = os.WriteFile(bad, []byte(`{"triggers":[{"on":{},"do":[]}]}`), 0o600)
	if _, err := New(bad); err == nil {
		t.Error("trigger without on accepted")
	}
}

func TestHoldReleaseAndReleaseAll(t *testing.T) {
	tg := mustScript(t, proto.FakeScreen{CommandMs: ptr[int64](0)})
	ctx := context.Background()
	out, err := tg.Do(ctx, targets.Command{Type: proto.CommandTypeHold, Args: &proto.HoldArgs{Key: "shift"}})
	if err != nil || !slices.Equal(out.HeldKeys, []string{"shift"}) {
		t.Fatalf("hold: %v %v", out, err)
	}
	_, _ = tg.Do(ctx, targets.Command{Type: proto.CommandTypeHold, Args: &proto.HoldArgs{Key: "alt"}})
	out, _ = tg.Do(ctx, targets.Command{Type: proto.CommandTypeRelease, Args: &proto.ReleaseArgs{Key: "shift"}})
	if !slices.Equal(out.HeldKeys, []string{"alt"}) {
		t.Errorf("after release: %v", out.HeldKeys)
	}
	if err := tg.ReleaseAll(ctx); err != nil || len(tg.Held()) != 0 {
		t.Errorf("ReleaseAll: %v %v", tg.Held(), err)
	}
}

func TestCancelledDoHasNoEffect(t *testing.T) {
	tg := mustScript(t, proto.FakeScreen{CommandMs: ptr[int64](1000)})
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Millisecond)
	defer cancel()
	_, err := tg.Do(ctx, targets.Command{Type: proto.CommandTypeHold, Args: &proto.HoldArgs{Key: "a"}})
	if err == nil || len(tg.Held()) != 0 {
		t.Errorf("cancelled hold: err %v held %v", err, tg.Held())
	}
}

func TestUnsupported(t *testing.T) {
	tg := mustScript(t, proto.FakeScreen{Commands: []proto.CommandType{proto.CommandTypeClick},
		InspectKinds: []proto.InspectKind{proto.InspectKindText}})
	_, err := tg.Do(context.Background(), targets.Command{Type: proto.CommandTypeDrag})
	if targets.CodeOf(err) != proto.ResultErrorCodeUnsupported {
		t.Errorf("drag: %v", err)
	}
	_, err = tg.Inspect(context.Background(), targets.InspectRequest{Kind: proto.InspectKindDom})
	if targets.CodeOf(err) != proto.ResultErrorCodeUnsupported {
		t.Errorf("dom: %v", err)
	}
}

func TestInspectScalesToPoints(t *testing.T) {
	tg := mustScript(t, proto.FakeScreen{
		Display:   &proto.Display{ID: "r", Width: 2560, Height: 1600, Scale: 2, Primary: true},
		CommandMs: ptr[int64](0),
		Readbacks: map[string]json.RawMessage{"text": json.RawMessage(`{"text":"hi"}`)},
	})
	rb, err := tg.Inspect(context.Background(), targets.InspectRequest{Kind: proto.InspectKindAccessibility})
	if err != nil {
		t.Fatal(err)
	}
	tree := rb.Payload.(*proto.TreePayload)
	if b := tree.Nodes[0].Bounds; b.Width != 1280 || b.Height != 800 {
		t.Errorf("bounds in points = %+v", b)
	}
	rb, _ = tg.Inspect(context.Background(), targets.InspectRequest{Kind: proto.InspectKindText})
	if rb.Payload.(*proto.TextPayload).Text != "hi" {
		t.Errorf("text = %+v", rb.Payload)
	}
}

func TestInspectURL(t *testing.T) {
	ctx := context.Background()
	rb, err := mustScript(t, proto.FakeScreen{CommandMs: ptr[int64](0)}).Inspect(ctx, targets.InspectRequest{Kind: proto.InspectKindText})
	if err != nil || rb.URL != "" {
		t.Fatalf("no url scripted: url %q, err %v", rb.URL, err)
	}
	tg := mustScript(t, proto.FakeScreen{CommandMs: ptr[int64](0), URL: ptr("http://fake.test/a#b")})
	for _, k := range AllInspectKinds() {
		rb, err := tg.Inspect(ctx, targets.InspectRequest{Kind: k})
		if err != nil || rb.URL != "http://fake.test/a#b" {
			t.Errorf("%s: url %q, err %v", k, rb.URL, err)
		}
	}
}

func TestCaptureChangesAndStall(t *testing.T) {
	tg := mustScript(t, proto.FakeScreen{Triggers: []proto.Trigger{
		{On: proto.TriggerOn{Command: ptr("c1")}, Do: []proto.Action{
			{Op: proto.ActionOpChange, Region: &proto.Region{X: 10, Y: 10, Width: 20, Height: 20}}}},
		{On: proto.TriggerOn{Command: ptr("c2")}, Do: []proto.Action{{Op: proto.ActionOpStallCapture}}},
	}})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	frames, err := tg.StartCapture(ctx, targets.CaptureOptions{MaxFPS: 50})
	if err != nil {
		t.Fatal(err)
	}
	first := <-frames
	if gray(first.Image, 15, 15) != background {
		t.Fatalf("first frame pixel = %d", gray(first.Image, 15, 15))
	}
	if err := tg.CommandPhase(ctx, "c1", targets.PhaseStart); err != nil {
		t.Fatal(err)
	}
	var changed targets.Frame
	for changed = range frames {
		if gray(changed.Image, 15, 15) != background {
			break
		}
	}
	if gray(first.Image, 15, 15) != background {
		t.Error("delivered frame was modified after delivery")
	}
	_ = tg.CommandPhase(ctx, "c2", targets.PhaseStart)
	// Drain what was in flight, then nothing may arrive.
	time.Sleep(50 * time.Millisecond)
	for len(frames) > 0 {
		<-frames
	}
	select {
	case <-frames:
		select {
		case <-frames:
			t.Error("frames delivered while capture is stalled")
		case <-time.After(100 * time.Millisecond):
		}
	case <-time.After(100 * time.Millisecond):
	}
}

func gray(img image.Image, x, y int) uint8 {
	r, _, _, _ := img.At(x, y).RGBA()
	return uint8(r >> 8)
}

func TestTriggersFireOnceAndFail(t *testing.T) {
	tg := mustScript(t, proto.FakeScreen{Triggers: []proto.Trigger{
		{On: proto.TriggerOn{Command: ptr("c1")}, Do: []proto.Action{
			{Op: proto.ActionOpFail, Code: ptr(proto.ResultErrorCodePermissionMissing), Detail: ptr("denied")},
			{Op: proto.ActionOpTakeover, Kind: ptr(proto.TakeoverKindKeyboard)},
			{Op: proto.ActionOpDisconnect}}},
		{On: proto.TriggerOn{Command: ptr("c2"), Phase: ptr(proto.TriggerPhaseFinish)}, Do: []proto.Action{
			{Op: proto.ActionOpDelay, Ms: ptr[int64](500)}}},
	}})
	ctx := context.Background()
	err := tg.CommandPhase(ctx, "c1", targets.PhaseStart)
	var te *targets.Error
	if !errors.As(err, &te) || te.Code != proto.ResultErrorCodePermissionMissing || te.Detail != "denied" {
		t.Errorf("fail trigger: %v", err)
	}
	if err := tg.CommandPhase(ctx, "c1", targets.PhaseStart); err != nil {
		t.Errorf("trigger fired twice: %v", err)
	}
	select {
	case tk := <-tg.HumanInput():
		if tk.Kind != proto.TakeoverKindKeyboard {
			t.Errorf("takeover kind %v", tk.Kind)
		}
	default:
		t.Error("no takeover")
	}
	select {
	case <-tg.DropConnection():
	default:
		t.Error("no disconnect")
	}
	if err := tg.CommandPhase(ctx, "c2", targets.PhaseStart); err != nil {
		t.Errorf("start phase fired a finish trigger: %v", err)
	}
	cctx, cancel := context.WithTimeout(ctx, 20*time.Millisecond)
	defer cancel()
	if err := tg.CommandPhase(cctx, "c2", targets.PhaseFinish); err == nil {
		t.Error("delay not cancellable")
	}
}

func TestTimedTrigger(t *testing.T) {
	tg := mustScript(t, proto.FakeScreen{Triggers: []proto.Trigger{
		{On: proto.TriggerOn{AfterMs: ptr[int64](20)}, Do: []proto.Action{{Op: proto.ActionOpTakeover}}},
	}})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	if _, err := tg.StartCapture(ctx, targets.CaptureOptions{MaxFPS: 5}); err != nil {
		t.Fatal(err)
	}
	select {
	case tk := <-tg.HumanInput():
		if tk.Kind != proto.TakeoverKindMouse {
			t.Errorf("kind %v", tk.Kind)
		}
	case <-time.After(time.Second):
		t.Error("timed trigger did not fire")
	}
}

func TestApproveAndOverlay(t *testing.T) {
	allow := mustScript(t, proto.FakeScreen{Approval: ptr(proto.ApprovalBehaviorAllow), ApprovalDelayMs: ptr[int64](1)})
	if d, err := allow.Approve(context.Background(), targets.ApprovalCard{}); d != proto.ApprovalDecisionAllow || err != nil {
		t.Errorf("allow: %v %v", d, err)
	}
	deny := mustScript(t, proto.FakeScreen{Approval: ptr(proto.ApprovalBehaviorDeny), ApprovalDelayMs: ptr[int64](1)})
	if d, _ := deny.Approve(context.Background(), targets.ApprovalCard{}); d != proto.ApprovalDecisionDeny {
		t.Errorf("deny: %v", d)
	}
	timeout := mustScript(t, proto.FakeScreen{})
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Millisecond)
	defer cancel()
	if d, err := timeout.Approve(ctx, targets.ApprovalCard{}); d != proto.ApprovalDecisionDeny || err == nil {
		t.Errorf("timeout: %v %v", d, err)
	}
	label := "hi"
	if err := timeout.Overlay(context.Background(), targets.OverlayUpdate{Label: &label}); err != nil || len(timeout.Overlays()) != 1 {
		t.Errorf("overlay: %v", err)
	}
	none := mustScript(t, proto.FakeScreen{Overlay: ptr(false)})
	if err := none.Overlay(context.Background(), targets.OverlayUpdate{}); err == nil {
		t.Error("overlay without overlay accepted")
	}
	if err := none.Close(); err != nil {
		t.Error(err)
	}
}
