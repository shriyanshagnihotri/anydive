package session

import (
	"context"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/frames"
	"github.com/shriyanshagnihotri/anydive/executor/internal/geom"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// The action window (RFC 0002): the app and window input lands in. The core
// remembers it after each input command, reports it on the result and
// refuses the next pointer or key command when another app came to the front
// on its own in between, so a click planned for one app never lands in
// another.

const (
	// windowCallTimeout bounds one ActionWindow call.
	windowCallTimeout = 300 * time.Millisecond
	// windowSettle is how long after a command an app switch still counts as
	// its effect (a shortcut or click that brings another app forward).
	windowSettle = 1500 * time.Millisecond
)

// actionState is touched only by the worker goroutine.
type actionState struct {
	window *targets.Window
	doneAt time.Time
}

// errWindowChanged refuses a command because the front app changed.
type errWindowChanged struct{ was, now string }

func (e errWindowChanged) Error() string {
	return "window changed: " + e.now + " is now in front, was " + e.was + "; look again before acting"
}

// guardsWindow reports whether a command type is refused on a focus change.
func guardsWindow(t proto.CommandType) bool {
	switch t {
	case proto.CommandTypeMove, proto.CommandTypeClick, proto.CommandTypeDrag, proto.CommandTypeScroll,
		proto.CommandTypePress, proto.CommandTypeHold, proto.CommandTypeRelease, proto.CommandTypeText:
		return true
	}
	return false
}

// checkWindow returns errWindowChanged when another app came to the front
// after the last command settled. It then adopts that app, so the next
// command, planned on a fresh frame, runs.
func (s *session) checkWindow(ctx context.Context, t proto.CommandType) error {
	prev := s.action.window
	if prev == nil || !guardsWindow(t) {
		return nil
	}
	cctx, cancel := context.WithTimeout(ctx, windowCallTimeout)
	defer cancel()
	now, ok := s.srv.tgt.actionWindow(cctx)
	if !ok || now.PID == prev.PID {
		return nil
	}
	s.action.window = &now
	if now.ActivatedAt.IsZero() || !now.ActivatedAt.After(s.action.doneAt.Add(windowSettle)) {
		return nil // unknown, or an effect of the previous command
	}
	return errWindowChanged{was: label(*prev), now: label(now)}
}

// noteWindow records the action window after a command and returns it for
// the result, in frame pixels of the latest frame.
func (s *session) noteWindow(ctx context.Context, t proto.CommandType, pipe *frames.Pipeline) *proto.ActionWindow {
	if t == proto.CommandTypeWait || t == proto.CommandTypeStop || t == proto.CommandTypeInspect {
		return s.windowBody(s.action.window, pipe)
	}
	cctx, cancel := context.WithTimeout(ctx, windowCallTimeout)
	defer cancel()
	w, ok := s.srv.tgt.actionWindow(cctx)
	s.action.doneAt = time.Now()
	if !ok {
		return nil
	}
	s.action.window = &w
	s.followWindow(w)
	s.mu.Lock()
	pipe, current := s.pipe, s.display.ID
	s.mu.Unlock()
	if w.Display != "" && w.Display != current {
		w.Bounds = nil // on a display the frames do not show
	}
	return s.windowBody(&w, pipe)
}

func (s *session) windowBody(w *targets.Window, pipe *frames.Pipeline) *proto.ActionWindow {
	if w == nil {
		return nil
	}
	out := &proto.ActionWindow{App: clip(w.App, 199)}
	if w.Title != "" {
		out.Title = strPtr(clip(w.Title, 299))
	}
	if w.Bounds != nil && pipe != nil {
		out.Bounds = pointsToFrame(*w.Bounds, pipe.Mapper())
	}
	return out
}

// pointsToFrame maps a display-point rectangle to frame pixels, clipped.
func pointsToFrame(r proto.Region, m geom.Mapper) *proto.Region {
	if m.FrameW == 0 || m.Scale == 0 {
		return nil
	}
	native := geom.Rect{
		X0: int(float64(r.X) * m.Scale), Y0: int(float64(r.Y) * m.Scale),
		X1: int(float64(r.X+r.Width) * m.Scale), Y1: int(float64(r.Y+r.Height) * m.Scale),
	}
	f := m.NativeToFrame(native)
	if f.Empty() {
		return nil
	}
	return &proto.Region{X: int64(f.X0), Y: int64(f.Y0), Width: int64(f.X1 - f.X0), Height: int64(f.Y1 - f.Y0)}
}

// label names a window for people: "TextEdit — note.txt".
func label(w targets.Window) string {
	if w.Title == "" || w.Title == w.App {
		return w.App
	}
	return w.App + " — " + w.Title
}
