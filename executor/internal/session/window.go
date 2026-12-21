package session

import (
	"context"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/frames"
	"github.com/shriyanshagnihotri/anydive/executor/internal/geom"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/internal/queue"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// The action window (RFC 0002): the app and window input lands in. The core
// remembers it after each input command, reports it on the result and, when
// another app came to the front on its own in between, either brings the
// action window back (RFC 0011, focus.go) or refuses the next pointer or key
// command, so a click planned for one app never lands in another.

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
	// clicked: the last pointer press brought another app to the front
	// (RFC 0011 amendment). Keys and text of the same batch planned before
	// that are refused: they were meant for the app the planner saw.
	clicked *clickSwitch
}

// clickSwitch is an app switch caused by a click or drag.
type clickSwitch struct {
	batch    string
	was, now string
	at       time.Time
}

// errWindowChanged refuses a command because the front app changed.
type errWindowChanged struct {
	was, now string
	// restored: the core brought was back, but the command was planned on a
	// frame that showed now.
	restored bool
	// clicked: a click of the same batch brought now forward.
	clicked bool
}

func (e errWindowChanged) Error() string {
	if e.clicked {
		return "window changed: the click brought " + e.now + " to the front, was " + e.was +
			"; look again before typing"
	}
	if e.restored {
		return "window changed: " + e.now + " came to the front on its own and was moved back behind " +
			e.was + "; look again before acting"
	}
	return "window changed: " + e.now + " is now in front, was " + e.was + "; look again before acting"
}

// typesKeys reports whether a command sends key presses or text.
func typesKeys(t proto.CommandType) bool {
	return t == proto.CommandTypePress || t == proto.CommandTypeHold || t == proto.CommandTypeText
}

// clicksPointer reports whether a command presses a pointer button.
func clicksPointer(t proto.CommandType) bool {
	return t == proto.CommandTypeClick || t == proto.CommandTypeDrag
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

// checkWindow runs before a pointer or key command. When another app came to
// the front on its own, it brings the action window back if it can: the
// command then runs, unless it was planned on a frame that already showed the
// other app. Otherwise it returns errWindowChanged and adopts the new app, so
// the next command, planned on a fresh frame, runs.
func (s *session) checkWindow(ctx context.Context, e *queue.Entry, pipe *frames.Pipeline) error {
	if err := s.checkClickSwitch(e, pipe); err != nil {
		return err
	}
	prev := s.action.window
	if prev == nil || !guardsWindow(e.Cmd.Type) {
		return nil
	}
	cctx, cancel := context.WithTimeout(ctx, windowCallTimeout)
	defer cancel()
	now, ok := s.srv.tgt.actionWindow(cctx)
	if !ok || now.PID == prev.PID {
		return nil
	}
	if pid, app, stray := s.focus.stray(now, true); stray && s.srv.tgt.canActivate() &&
		s.restoreFocus(ctx, now, pid, app) {
		if plannedBefore(e, pipe, now.ActivatedAt) {
			return nil
		}
		return errWindowChanged{was: label(*prev), now: label(now), restored: true}
	}
	s.action.window = &now
	s.focus.adopt(now)
	if now.ActivatedAt.IsZero() || !now.ActivatedAt.After(s.action.doneAt.Add(windowSettle)) {
		return nil // unknown, or an effect of the previous command
	}
	return errWindowChanged{was: label(*prev), now: label(now)}
}

// checkClickSwitch refuses keys or text when a click earlier in the same
// batch brought another app to the front and the command was planned before
// that: the planner meant them for the app it saw, and they would land in the
// one the click raised (a chat box, a terminal). Refused once; the planner
// looks again and plans a new batch.
func (s *session) checkClickSwitch(e *queue.Entry, pipe *frames.Pipeline) error {
	c := s.action.clicked
	if c == nil || !typesKeys(e.Cmd.Type) {
		return nil
	}
	if e.Cmd.Batch != c.batch {
		s.action.clicked = nil
		return nil
	}
	if !plannedBefore(e, pipe, c.at) {
		return nil
	}
	s.action.clicked = nil
	return errWindowChanged{was: c.was, now: c.now, clicked: true}
}

// plannedBefore reports whether e was planned on what the screen showed
// before at: commands without a frame act on the focus, which is back.
func plannedBefore(e *queue.Entry, pipe *frames.Pipeline, at time.Time) bool {
	if e.Cmd.BasedOnFrame == nil {
		return true
	}
	if pipe == nil {
		return false
	}
	info, ok := pipe.Lookup(*e.Cmd.BasedOnFrame)
	return ok && info.CapturedAt.Before(at)
}

// noteWindow records the action window after a command and returns it for
// the result, in frame pixels of the latest frame.
func (s *session) noteWindow(ctx context.Context, t proto.CommandType, batch string, pipe *frames.Pipeline) *proto.ActionWindow {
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
	if prev := s.action.window; clicksPointer(t) && prev != nil && prev.PID != w.PID {
		s.action.clicked = &clickSwitch{batch: batch, was: label(*prev), now: label(w), at: s.action.doneAt}
	}
	s.action.window = &w
	s.focus.adopt(w)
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
