package session

import (
	"context"
	"fmt"
	"log/slog"
	"runtime/debug"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// guarded wraps a target so a panic inside it becomes a target_error
// instead of taking the executor down with keys held.
type guarded struct {
	t   targets.Target
	log *slog.Logger
}

func safe[T any](g *guarded, name string, f func() (T, error)) (v T, err error) {
	defer func() {
		if r := recover(); r != nil {
			// The panic value may quote command text: log its type only.
			g.log.Error("target panicked", "call", name, "panic_type", fmt.Sprintf("%T", r), "stack", string(debug.Stack()))
			err = &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: fmt.Sprintf("target panicked in %s", name)}
		}
	}()
	return f()
}

type none struct{}

func (g *guarded) Describe(ctx context.Context) (targets.Capabilities, error) {
	return safe(g, "Describe", func() (targets.Capabilities, error) { return g.t.Describe(ctx) })
}

func (g *guarded) StartCapture(ctx context.Context, o targets.CaptureOptions) (<-chan targets.Frame, error) {
	return safe(g, "StartCapture", func() (<-chan targets.Frame, error) { return g.t.StartCapture(ctx, o) })
}

func (g *guarded) Do(ctx context.Context, c targets.Command) (targets.Outcome, error) {
	return safe(g, "Do", func() (targets.Outcome, error) { return g.t.Do(ctx, c) })
}

func (g *guarded) Inspect(ctx context.Context, r targets.InspectRequest) (targets.Readback, error) {
	return safe(g, "Inspect", func() (targets.Readback, error) { return g.t.Inspect(ctx, r) })
}

func (g *guarded) Overlay(ctx context.Context, u targets.OverlayUpdate) error {
	_, err := safe(g, "Overlay", func() (none, error) { return none{}, g.t.Overlay(ctx, u) })
	return err
}

func (g *guarded) ReleaseAll(ctx context.Context) error {
	_, err := safe(g, "ReleaseAll", func() (none, error) { return none{}, g.t.ReleaseAll(ctx) })
	return err
}

// approver returns the target's Approver, if it has one.
func (g *guarded) approver() (targets.Approver, bool) {
	a, ok := g.t.(targets.Approver)
	return a, ok
}

func (g *guarded) Approve(ctx context.Context, a targets.Approver, c targets.ApprovalCard) (proto.ApprovalDecision, error) {
	return safe(g, "Approve", func() (proto.ApprovalDecision, error) { return a.Approve(ctx, c) })
}

// Phase tells a PhaseObserver target where command id is; others ignore it.
func (g *guarded) Phase(ctx context.Context, id string, p targets.Phase) error {
	o, ok := g.t.(targets.PhaseObserver)
	if !ok {
		return nil
	}
	_, err := safe(g, "CommandPhase", func() (none, error) { return none{}, o.CommandPhase(ctx, id, p) })
	return err
}

// canActivate reports whether the target can bring an app back to the front.
func (g *guarded) canActivate() bool {
	_, tracks := g.t.(targets.WindowTracker)
	_, ok := g.t.(targets.WindowActivator)
	return ok && tracks
}

// activateWindow asks a WindowActivator target to bring pid to the front.
func (g *guarded) activateWindow(ctx context.Context, pid int64) bool {
	a, ok := g.t.(targets.WindowActivator)
	if !ok {
		return false
	}
	_, err := safe(g, "ActivateWindow", func() (none, error) { return none{}, a.ActivateWindow(ctx, pid) })
	return err == nil
}

// actionWindow asks a WindowTracker target for the action window; ok is false
// when the target has none or the call failed.
func (g *guarded) actionWindow(ctx context.Context) (targets.Window, bool) {
	w, ok := g.t.(targets.WindowTracker)
	if !ok {
		return targets.Window{}, false
	}
	v, err := safe(g, "ActionWindow", func() (targets.Window, error) { return w.ActionWindow(ctx) })
	return v, err == nil && v.App != ""
}
