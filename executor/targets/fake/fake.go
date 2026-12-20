// Package fake is the scripted fake target (C-4, A-2.8). It reads a
// FakeScreen script (proto/schemas/testing/fake_screen.schema.json, ADR-0005),
// paints a synthetic grey screen, holds keys on a fake keyboard that outlives
// sessions, and fires scripted triggers: screen changes, takeovers, dropped
// connections, stalled capture, slow and failing commands. The conformance kit
// drives the real executor through it:
//
//	anydive-executor --target fake --fake-script screen.json --addr 127.0.0.1:7878
//
// Script coordinates are display pixels; Do and Inspect work in display
// points (pixels divided by the display scale), as the core sends them.
package fake

import (
	"context"
	"fmt"
	"image"
	"image/color"
	"image/draw"
	"slices"
	"sort"
	"sync"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// Name is the registered target name.
const Name = "fake"

func init() {
	targets.Register(Name, func(_ context.Context, opts map[string]string) (targets.Target, error) {
		return New(opts["script"])
	})
}

// background is the grey of the untouched fake screen.
const background = 200

// Target is the scripted fake target. Create it with New or NewFromScript.
type Target struct {
	sc    *script
	human chan targets.Takeover
	drop  chan struct{}

	mu       sync.Mutex
	held     map[string]bool
	screen   *image.RGBA // immutable snapshot; replaced on every change
	changes  int
	stalled  bool
	fired    []bool
	changed  chan struct{} // closed and replaced on every change or capture resume
	overlays []targets.OverlayUpdate
	closed   bool
}

var (
	_ targets.Target            = (*Target)(nil)
	_ targets.Approver          = (*Target)(nil)
	_ targets.PhaseObserver     = (*Target)(nil)
	_ targets.ConnectionDropper = (*Target)(nil)
)

// New builds a fake target from a FakeScreen JSON file; "" gives the default
// screen (1280x800, scale 1, every command and inspect kind).
func New(path string) (*Target, error) {
	sc, err := loadScript(path)
	if err != nil {
		return nil, err
	}
	return newTarget(sc), nil
}

// NewFromScript builds a fake target from a decoded FakeScreen.
func NewFromScript(fs proto.FakeScreen) (*Target, error) {
	sc, err := newScript(fs)
	if err != nil {
		return nil, err
	}
	return newTarget(sc), nil
}

func newTarget(sc *script) *Target {
	img := image.NewRGBA(image.Rect(0, 0, int(sc.display.Width), int(sc.display.Height)))
	draw.Draw(img, img.Bounds(), &image.Uniform{C: color.Gray{Y: background}}, image.Point{}, draw.Src)
	return &Target{
		sc:      sc,
		human:   make(chan targets.Takeover, 16),
		drop:    make(chan struct{}, 1),
		held:    map[string]bool{},
		screen:  img,
		fired:   make([]bool, len(sc.triggers)),
		changed: make(chan struct{}),
	}
}

// Describe reports the scripted display, commands and inspect kinds.
func (t *Target) Describe(context.Context) (targets.Capabilities, error) {
	return targets.Capabilities{
		Target:       Name,
		Displays:     []proto.Display{t.sc.display},
		Commands:     slices.Clone(t.sc.commands),
		InspectKinds: slices.Clone(t.sc.inspectKinds),
		Overlay:      t.sc.overlay,
		HumanInput:   t.sc.humanInput,
	}, nil
}

// StartCapture delivers the fake screen at opts.MaxFPS, and at once after
// every scripted change, until ctx ends. Nothing is delivered while capture
// is stalled. Timed (after_ms) triggers count from this call.
func (t *Target) StartCapture(ctx context.Context, opts targets.CaptureOptions) (<-chan targets.Frame, error) {
	fps := opts.MaxFPS
	if fps <= 0 {
		fps = 10
	}
	interval := time.Duration(float64(time.Second) / fps)
	out := make(chan targets.Frame, 4)
	go t.captureLoop(ctx, interval, out)
	for i, tr := range t.sc.triggers {
		if tr.On.AfterMs != nil && tr.On.Command == nil {
			go t.timedTrigger(ctx, i, time.Duration(*tr.On.AfterMs)*time.Millisecond)
		}
	}
	return out, nil
}

func (t *Target) captureLoop(ctx context.Context, interval time.Duration, out chan<- targets.Frame) {
	defer close(out)
	tick := time.NewTicker(interval)
	defer tick.Stop()
	for {
		t.mu.Lock()
		img, stalled, changed := t.screen, t.stalled, t.changed
		t.mu.Unlock()
		if !stalled {
			f := targets.Frame{Display: t.sc.display.ID, CapturedAt: time.Now(), Image: img}
			select {
			case out <- f:
			case <-ctx.Done():
				return
			}
		}
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		case <-changed:
		}
	}
}

func (t *Target) timedTrigger(ctx context.Context, i int, after time.Duration) {
	timer := time.NewTimer(after)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return
	case <-timer.C:
	}
	t.mu.Lock()
	if t.fired[i] {
		t.mu.Unlock()
		return
	}
	t.fired[i] = true
	actions := t.sc.triggers[i].Do
	t.mu.Unlock()
	_, _ = t.apply(actions)
}

// Do performs one command on the fake keyboard and mouse. It takes the
// scripted command time (text: the chunk time) and is safe to cancel: a
// cancelled command has no effect.
func (t *Target) Do(ctx context.Context, cmd targets.Command) (targets.Outcome, error) {
	if !slices.Contains(t.sc.commands, cmd.Type) {
		return targets.Outcome{}, &targets.Error{Code: proto.ResultErrorCodeUnsupported,
			Detail: "fake screen lacks " + string(cmd.Type)}
	}
	d := t.sc.commandTime
	if a, ok := cmd.Args.(*proto.TextArgs); ok {
		chunks := (len([]rune(a.Text)) + 31) / 32
		d = time.Duration(max(1, chunks)) * t.sc.chunkTime
	}
	if err := sleep(ctx, d); err != nil {
		return targets.Outcome{}, err
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	switch a := cmd.Args.(type) {
	case *proto.HoldArgs:
		t.held[a.Key] = true
	case *proto.ReleaseArgs:
		delete(t.held, a.Key)
	}
	return targets.Outcome{HeldKeys: t.heldLocked()}, nil
}

// Inspect answers with the scripted readback for the kind, bounds converted
// from display pixels to display points.
func (t *Target) Inspect(ctx context.Context, req targets.InspectRequest) (targets.Readback, error) {
	if !slices.Contains(t.sc.inspectKinds, req.Kind) {
		return targets.Readback{}, &targets.Error{Code: proto.ResultErrorCodeUnsupported,
			Detail: "fake screen lacks inspect kind " + string(req.Kind)}
	}
	if err := sleep(ctx, t.sc.commandTime); err != nil {
		return targets.Readback{}, err
	}
	raw := t.sc.readbacks[req.Kind]
	rb := proto.ReadbackBody{Kind: req.Kind, Payload: raw}
	payload, err := rb.DecodePayload()
	if err != nil {
		return targets.Readback{}, &targets.Error{Code: proto.ResultErrorCodeTargetError,
			Detail: "scripted readback: " + err.Error()}
	}
	s := t.sc.display.Scale
	switch p := payload.(type) {
	case *proto.TreePayload:
		for i := range p.Nodes {
			scaleNode(&p.Nodes[i], s)
		}
	case *proto.StillPayload:
		p.Region = scaleRegion(p.Region, s)
	}
	return targets.Readback{Kind: req.Kind, Payload: payload, URL: t.sc.url}, nil
}

func scaleNode(n *proto.UINode, s float64) {
	if n.Bounds != nil {
		r := scaleRegion(*n.Bounds, s)
		n.Bounds = &r
	}
	for i := range n.Children {
		scaleNode(&n.Children[i], s)
	}
}

func scaleRegion(r proto.Region, s float64) proto.Region {
	if s == 1 {
		return r
	}
	f := func(v int64) int64 { return int64(float64(v) / s) }
	return proto.Region{X: f(r.X), Y: f(r.Y), Width: max(1, f(r.Width)), Height: max(1, f(r.Height))}
}

// HumanInput delivers scripted takeovers.
func (t *Target) HumanInput() <-chan targets.Takeover { return t.human }

// Overlay records the update. Without an overlay it reports unsupported.
func (t *Target) Overlay(_ context.Context, upd targets.OverlayUpdate) error {
	if !t.sc.overlay {
		return &targets.Error{Code: proto.ResultErrorCodeUnsupported, Detail: "fake screen has no overlay"}
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	t.overlays = append(t.overlays, upd)
	return nil
}

// Approve answers as the script says: allow or deny after approval_delay_ms,
// or never (timeout) so the core's deadline decides.
func (t *Target) Approve(ctx context.Context, _ targets.ApprovalCard) (proto.ApprovalDecision, error) {
	if t.sc.approval == proto.ApprovalBehaviorTimeout {
		<-ctx.Done()
		return proto.ApprovalDecisionDeny, ctx.Err()
	}
	if err := sleep(ctx, t.sc.approvalWait); err != nil {
		return proto.ApprovalDecisionDeny, err
	}
	if t.sc.approval == proto.ApprovalBehaviorAllow {
		return proto.ApprovalDecisionAllow, nil
	}
	return proto.ApprovalDecisionDeny, nil
}

// ReleaseAll lifts every held key. It never fails.
func (t *Target) ReleaseAll(context.Context) error {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.held = map[string]bool{}
	return nil
}

// Close marks the target closed. It is safe to call more than once.
func (t *Target) Close() error {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.closed = true
	return nil
}

// DropConnection signals each scripted disconnect.
func (t *Target) DropConnection() <-chan struct{} { return t.drop }

// CommandPhase fires the unfired triggers for command id at phase. Scripted
// delays happen here (cancellable by ctx); a scripted failure is returned at
// PhaseStart as a *targets.Error.
func (t *Target) CommandPhase(ctx context.Context, id string, phase targets.Phase) error {
	t.mu.Lock()
	var actions []proto.Action
	for i, tr := range t.sc.triggers {
		if t.fired[i] || tr.On.Command == nil || *tr.On.Command != id {
			continue
		}
		p := proto.TriggerPhaseStart
		if tr.On.Phase != nil {
			p = *tr.On.Phase
		}
		if string(p) == string(phase) {
			t.fired[i] = true
			actions = append(actions, tr.Do...)
		}
	}
	t.mu.Unlock()
	delay, fail := t.apply(actions)
	if err := sleep(ctx, delay); err != nil {
		return err
	}
	if fail != nil && phase == targets.PhaseStart {
		code := proto.ResultErrorCodeTargetError
		if fail.Code != nil {
			code = *fail.Code
		}
		detail := "scripted failure"
		if fail.Detail != nil {
			detail = *fail.Detail
		}
		return &targets.Error{Code: code, Detail: detail}
	}
	return nil
}

// apply performs scripted actions and returns the total delay and the last
// fail action for the triggering command.
func (t *Target) apply(actions []proto.Action) (time.Duration, *proto.Action) {
	var delay time.Duration
	var fail *proto.Action
	for i := range actions {
		a := actions[i]
		switch a.Op {
		case proto.ActionOpChange:
			if a.Region != nil {
				t.paint(*a.Region)
			}
		case proto.ActionOpTakeover:
			kind := proto.TakeoverKindMouse
			if a.Kind != nil {
				kind = *a.Kind
			}
			select {
			case t.human <- targets.Takeover{Kind: kind, At: time.Now()}:
			default:
			}
		case proto.ActionOpDisconnect:
			select {
			case t.drop <- struct{}{}:
			default:
			}
		case proto.ActionOpStallCapture:
			t.setStalled(true)
		case proto.ActionOpResumeCapture:
			t.setStalled(false)
		case proto.ActionOpDelay:
			if a.Ms != nil {
				delay += time.Duration(*a.Ms) * time.Millisecond
			}
		case proto.ActionOpFail:
			fail = &a
		}
	}
	return delay, fail
}

// paint changes a region (display pixels) to a new shade on a copy of the
// screen, so delivered frames are never modified. Synthetic pixels only (R-8).
func (t *Target) paint(r proto.Region) {
	t.mu.Lock()
	defer t.mu.Unlock()
	next := image.NewRGBA(t.screen.Rect)
	copy(next.Pix, t.screen.Pix)
	t.changes++
	shade := uint8(40 + (37*t.changes)%150)
	rect := image.Rect(int(r.X), int(r.Y), int(r.X+r.Width), int(r.Y+r.Height)).Intersect(next.Rect)
	draw.Draw(next, rect, &image.Uniform{C: color.Gray{Y: shade}}, image.Point{}, draw.Src)
	t.screen = next
	t.signalLocked()
}

func (t *Target) setStalled(v bool) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.stalled = v
	t.signalLocked()
}

func (t *Target) signalLocked() {
	close(t.changed)
	t.changed = make(chan struct{})
}

func (t *Target) heldLocked() []string {
	keys := make([]string, 0, len(t.held))
	for k := range t.held {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

// Held returns the keys held on the fake keyboard, sorted. For tests.
func (t *Target) Held() []string {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.heldLocked()
}

// Overlays returns the overlay updates received so far. For tests.
func (t *Target) Overlays() []targets.OverlayUpdate {
	t.mu.Lock()
	defer t.mu.Unlock()
	return slices.Clone(t.overlays)
}

func sleep(ctx context.Context, d time.Duration) error {
	if d <= 0 {
		return ctx.Err()
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-timer.C:
		return nil
	case <-ctx.Done():
		return fmt.Errorf("fake: interrupted: %w", context.Cause(ctx))
	}
}
