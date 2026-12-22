package macos

import (
	"context"
	"encoding/json"
	"errors"
	"image"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/test-zeus-ai/anydive/executor/internal/proto"
	"github.com/test-zeus-ai/anydive/executor/targets"
)

func newFake(t *testing.T, env ...string) *Target {
	t.Helper()
	exe, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	tg, err := New(ctx, helperConfig{Path: exe, Env: append([]string{"ANYDIVE_FAKE_SHIM=1"}, env...)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { tg.Close() })
	return tg
}

func ctxT(t *testing.T) context.Context {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	t.Cleanup(cancel)
	return ctx
}

func TestDescribeReportsPixelsAndPoints(t *testing.T) {
	tg := newFake(t)
	caps, err := tg.Describe(ctxT(t))
	if err != nil {
		t.Fatal(err)
	}
	want := proto.Display{ID: "1", Width: 2880, Height: 1800, Scale: 2, Primary: true}
	if caps.Target != Name || len(caps.Displays) != 1 || caps.Displays[0] != want {
		t.Fatalf("caps = %+v", caps)
	}
	for _, c := range []proto.CommandType{proto.CommandTypeClick, proto.CommandTypeInspect, proto.CommandTypeWait, proto.CommandTypeStop} {
		if !slices.Contains(caps.Commands, c) {
			t.Errorf("commands lack %s", c)
		}
	}
	if !caps.Overlay || !caps.HumanInput {
		t.Error("overlay and human input should be reported")
	}
	g := tg.Geometry()
	if len(g) != 1 || g[0].WidthPoints != 1440 || g[0].WidthPixels != 2880 {
		t.Errorf("geometry = %+v", g)
	}
}

func TestDoTracksHeldKeysAndChunksText(t *testing.T) {
	tg := newFake(t)
	out, err := tg.Do(ctxT(t), targets.Command{ID: "c1", Type: proto.CommandTypeHold, Args: &proto.HoldArgs{Key: "shift"}})
	if err != nil || !slices.Equal(out.HeldKeys, []string{"shift"}) {
		t.Fatalf("hold: %+v %v", out, err)
	}
	long := strings.Repeat("ab", 40) // 80 characters, three chunks
	out, err = tg.Do(ctxT(t), targets.Command{ID: "c2", Type: proto.CommandTypeText, Args: &proto.TextArgs{Text: long}})
	if err != nil || out.Detail != "text:"+long[64:] {
		t.Fatalf("text: %+v %v", out, err)
	}
	if got := chunkText("héllo wörld", 4); !slices.Equal(got, []string{"héll", "o wö", "rld"}) {
		t.Errorf("chunkText = %q", got)
	}
}

func TestDoCancelAbortsHelperInput(t *testing.T) {
	tg := newFake(t)
	ctx, cancel := context.WithTimeout(context.Background(), 100*time.Millisecond)
	defer cancel()
	start := time.Now()
	_, err := tg.Do(ctx, targets.Command{ID: "m", Type: proto.CommandTypeMove, Args: &proto.MoveArgs{X: 1, Y: 1, DurationMs: ptr[int64](5000)}})
	if !errors.Is(err, context.DeadlineExceeded) || time.Since(start) > time.Second {
		t.Fatalf("err = %v after %v", err, time.Since(start))
	}
	// The helper is still usable afterwards.
	if _, err := tg.Do(ctxT(t), targets.Command{ID: "c", Type: proto.CommandTypeClick, Args: &proto.ClickArgs{X: 1, Y: 1}}); err != nil {
		t.Fatal(err)
	}
}

func TestCaptureDecodesAndRepeatsWhileIdle(t *testing.T) {
	tg := newFake(t)
	frames, err := tg.StartCapture(ctxT(t), targets.CaptureOptions{MaxFPS: 20})
	if err != nil {
		t.Fatal(err)
	}
	var got []targets.Frame
	timeout := time.After(2 * time.Second)
	for len(got) < 3 {
		select {
		case f := <-frames:
			got = append(got, f)
		case <-timeout:
			t.Fatalf("got %d frames", len(got))
		}
	}
	if got[0].Image.Bounds() != image.Rect(0, 0, 4, 2) || got[0].Display != "1" {
		t.Fatalf("frame = %+v", got[0])
	}
	if got[2].Image != got[0].Image || !got[2].CapturedAt.After(got[0].CapturedAt) {
		t.Error("idle frames should repeat the last image with a new time")
	}
}

func TestCapturePermissionMissing(t *testing.T) {
	tg := newFake(t)
	_, err := tg.StartCapture(ctxT(t), targets.CaptureOptions{MaxFPS: 4, ExcludeApps: []string{"deny"}})
	if targets.CodeOf(err) != proto.ResultErrorCodePermissionMissing {
		t.Fatalf("err = %v", err)
	}
}

func TestInspectDecodesTree(t *testing.T) {
	tg := newFake(t)
	rb, err := tg.Inspect(ctxT(t), targets.InspectRequest{ID: "i", Kind: proto.InspectKindAccessibility, Region: &proto.Region{X: 1, Y: 2, Width: 3, Height: 4}})
	if err != nil {
		t.Fatal(err)
	}
	tree, ok := rb.Payload.(*proto.TreePayload)
	if !ok || !rb.Truncated || tree.Nodes[0].Role != "AXWindow" || tree.Nodes[0].Children[0].Value != nil {
		t.Fatalf("readback = %+v", rb)
	}
}

func TestHumanInputAndStopKey(t *testing.T) {
	tg := newFake(t)
	if _, err := tg.Do(ctxT(t), targets.Command{ID: "k", Type: proto.CommandTypeHold, Args: &proto.HoldArgs{Key: "alt"}}); err != nil {
		t.Fatal(err)
	}
	if _, err := tg.Do(ctxT(t), targets.Command{ID: "h", Type: proto.CommandTypePress, Args: &proto.PressArgs{Keys: []string{"human"}}}); err != nil {
		t.Fatal(err)
	}
	var kinds []proto.TakeoverKind
	for len(kinds) < 2 {
		select {
		case tk := <-tg.HumanInput():
			kinds = append(kinds, tk.Kind)
		case <-time.After(2 * time.Second):
			t.Fatalf("kinds = %v", kinds)
		}
	}
	if !slices.Equal(kinds, []proto.TakeoverKind{proto.TakeoverKindMouse, proto.TakeoverKindStopKey}) {
		t.Errorf("kinds = %v", kinds)
	}
	out, err := tg.Do(ctxT(t), targets.Command{ID: "s", Type: proto.CommandTypeStop})
	if err != nil || len(out.HeldKeys) != 0 {
		t.Errorf("held after takeover = %v %v", out.HeldKeys, err)
	}
}

func TestApproveReturnsOverlayDecision(t *testing.T) {
	tg := newFake(t)
	card := targets.ApprovalCard{CommandID: "a1", Summary: "Send?", Deadline: time.Now().Add(time.Second)}
	if err := tg.Overlay(ctxT(t), targets.OverlayUpdate{Approval: &card}); err != nil {
		t.Fatal(err)
	}
	d, err := tg.Approve(ctxT(t), card)
	if err != nil || d != proto.ApprovalDecisionAllow {
		t.Fatalf("decision %v %v", d, err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	if d, err := tg.Approve(ctx, targets.ApprovalCard{CommandID: "never"}); d != proto.ApprovalDecisionDeny || err == nil {
		t.Fatalf("timeout: %v %v", d, err)
	}
}

func TestRestartAfterCrashReleasesHeldKeys(t *testing.T) {
	tg := newFake(t)
	if _, err := tg.Do(ctxT(t), targets.Command{ID: "h", Type: proto.CommandTypeHold, Args: &proto.HoldArgs{Key: "cmd"}}); err != nil {
		t.Fatal(err)
	}
	old := tg.proc
	_, err := tg.Do(ctxT(t), targets.Command{ID: "x", Type: proto.CommandTypePress, Args: &proto.PressArgs{Keys: []string{"crash"}}})
	if targets.CodeOf(err) != proto.ResultErrorCodeTargetError {
		t.Fatalf("crash err = %v", err)
	}
	// The next call starts a new helper, which first releases what the old one held.
	deadline := time.Now().Add(3 * time.Second)
	for {
		out, err := tg.Do(ctxT(t), targets.Command{ID: "c", Type: proto.CommandTypeClick, Args: &proto.ClickArgs{X: 1, Y: 1}})
		if err == nil {
			if len(out.HeldKeys) != 0 {
				t.Fatalf("held after restart = %v", out.HeldKeys)
			}
			break
		}
		if time.Now().After(deadline) {
			t.Fatal(err)
		}
		time.Sleep(50 * time.Millisecond)
	}
	tg.mu.Lock()
	restarted := tg.proc != old && len(tg.held) == 0
	tg.mu.Unlock()
	if !restarted {
		t.Error("helper was not replaced or keys not cleared")
	}
	if err := tg.ReleaseAll(ctxT(t)); err != nil {
		t.Fatal(err)
	}
}

func TestFindShimPrefersExplicitPath(t *testing.T) {
	if p, err := findShim("/x/anydive-shim"); err != nil || p != "/x/anydive-shim" {
		t.Fatalf("%q %v", p, err)
	}
	t.Setenv("ANYDIVE_SHIM", "/env/shim")
	if p, _ := findShim(""); p != "/env/shim" {
		t.Fatalf("env path = %q", p)
	}
}

func ptr[T any](v T) *T { return &v }

func TestOverlayForMapsAction(t *testing.T) {
	p := overlayFor("3", targets.OverlayUpdate{Action: &targets.OverlayAction{
		Kind: targets.ActionClick, Points: []proto.Point{{X: 12, Y: 34}}, Button: proto.MouseButtonLeft, Count: 2, Caption: "Double-click",
	}})
	raw, err := json.Marshal(p)
	if err != nil {
		t.Fatal(err)
	}
	want := `{"display":"3","action":{"kind":"click","points":[{"x":12,"y":34}],"button":"left","count":2,"caption":"Double-click"}}`
	if string(raw) != want {
		t.Fatalf("got  %s\nwant %s", raw, want)
	}
}

func TestLocalBoundsPicksTheDisplayHoldingMostOfTheWindow(t *testing.T) {
	tg := &Target{}
	// The owner's layout: @2x primary at the origin, @1x secondary to its left.
	tg.desc.Displays = []DisplayGeometry{
		{ID: "3", X: 0, Y: 0, WidthPoints: 2048, HeightPoints: 1152, Scale: 2, Primary: true},
		{ID: "5", X: -2048, Y: 0, WidthPoints: 2048, HeightPoints: 1152, Scale: 1},
	}
	id, got := tg.localBounds(pointBox{X: -100, Y: 50, Width: 600, Height: 400})
	if id != "3" || got == nil || got.X != 0 || got.Y != 50 || got.Width != 500 || got.Height != 400 {
		t.Fatalf("mostly primary: %s %+v", id, got)
	}
	id, got = tg.localBounds(pointBox{X: -900, Y: 50, Width: 600, Height: 400})
	if id != "5" || got == nil || got.X != 1148 || got.Width != 600 {
		t.Fatalf("secondary: %s %+v", id, got)
	}
	if id, got := tg.localBounds(pointBox{X: 5000, Y: 50, Width: 600, Height: 400}); id != "" || got != nil {
		t.Fatal("a window on no display has no bounds")
	}
}

func TestActionWindowFromHelper(t *testing.T) {
	tg := newFake(t)
	w, err := tg.ActionWindow(ctxT(t))
	if err != nil {
		t.Fatal(err)
	}
	if w.App != "TextEdit" || w.PID != 42 || w.Title != "note.txt" || w.Bounds == nil || w.Bounds.Width != 600 {
		t.Fatalf("window %+v bounds %+v", w, w.Bounds)
	}
	if ago := time.Since(w.ActivatedAt); ago < 2*time.Second || ago > 5*time.Second {
		t.Fatalf("activated %v ago", ago)
	}
	var _ targets.WindowTracker = tg
}

func TestActivateWindowAsksTheHelper(t *testing.T) {
	tg := newFake(t)
	if err := tg.ActivateWindow(ctxT(t), 42); err != nil {
		t.Fatal(err)
	}
	if err := tg.ActivateWindow(ctxT(t), 0); err == nil {
		t.Fatal("the helper's refusal must come back as an error")
	}
	var _ targets.WindowActivator = tg
}

func TestOverlayForMarksHandoffCards(t *testing.T) {
	deadline := time.Now().Add(time.Minute)
	for _, tc := range []struct {
		handoff bool
		want    string
	}{{false, ""}, {true, "handoff"}} {
		p := overlayFor("3", targets.OverlayUpdate{Approval: &targets.ApprovalCard{CommandID: "h1", Summary: "Sign in", Deadline: deadline, Handoff: tc.handoff}})
		raw, err := json.Marshal(p)
		if err != nil {
			t.Fatal(err)
		}
		if p.Approval.Kind != tc.want || (tc.want == "") == strings.Contains(string(raw), `"kind"`) {
			t.Errorf("handoff %v: %s", tc.handoff, raw)
		}
	}
}
