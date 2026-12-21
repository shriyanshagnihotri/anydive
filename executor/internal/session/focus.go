package session

import (
	"context"
	"sync"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// Keeping the action window in front (RFC 0011). A notification, a popup or
// a background app can come to the front in the middle of a run with nobody
// asking for it. When no command and no human input explains the switch, the
// core brings the action window back instead of letting the planner find
// another app on its next frame. Human input always wins: after a takeover
// the core never pulls focus back, it adopts whatever app the person chose.

const (
	// keepEvery is how often the keeper looks at the front app between
	// commands.
	keepEvery = 250 * time.Millisecond
	// restoreWait bounds how long the core waits for the app to come back.
	restoreWait = time.Second
	// restorePoll is how often it looks while waiting.
	restorePoll = 50 * time.Millisecond
)

// focusState is what the keeper needs to tell a stray switch from a wanted
// one. Shared by the worker, the keeper and takeover, so it has its own lock.
type focusState struct {
	mu      sync.Mutex
	pid     int64     // the action window's app; zero before the first input
	app     string    // its name, for logs and details
	doneAt  time.Time // when the last command finished
	busy    bool      // a command is running: its own switches are wanted
	humanAt time.Time // the latest human input
}

func (f *focusState) start() {
	f.mu.Lock()
	f.busy = true
	f.mu.Unlock()
}

// finish records the action window after a command; w is nil when unknown.
func (f *focusState) finish(w *targets.Window, at time.Time) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.busy = false
	f.doneAt = at
	if w != nil {
		f.pid, f.app = w.PID, w.App
	}
}

// adopt makes w the window to keep, as when the brain is told about a switch.
func (f *focusState) adopt(w targets.Window) {
	f.mu.Lock()
	f.pid, f.app = w.PID, w.App
	f.mu.Unlock()
}

func (f *focusState) human(at time.Time) {
	f.mu.Lock()
	f.humanAt = at
	f.mu.Unlock()
}

// stray reports whether now came to the front on its own, and the app to
// bring back. During a command only the worker may ask (running true).
func (f *focusState) stray(now targets.Window, running bool) (pid int64, app string, ok bool) {
	f.mu.Lock()
	defer f.mu.Unlock()
	switch {
	case f.pid == 0 || now.PID == f.pid || now.ActivatedAt.IsZero():
		return 0, "", false
	case f.busy && !running:
		return 0, "", false // the command running may have caused it
	case !now.ActivatedAt.After(f.doneAt.Add(windowSettle)):
		return 0, "", false // an effect of the last command
	case !f.humanAt.IsZero() && f.humanAt.After(f.doneAt):
		return 0, "", false // a person has used the computer since: theirs to choose
	}
	return f.pid, f.app, true
}

// keepFocus runs for the session when the target can activate apps.
func (s *session) keepFocus() {
	defer s.guard("focus")
	if !s.srv.tgt.canActivate() {
		return
	}
	t := time.NewTicker(keepEvery)
	defer t.Stop()
	for {
		select {
		case <-s.ctx.Done():
			return
		case <-t.C:
		}
		s.mu.Lock()
		paused := !s.ready || s.ending || s.tkDone != nil
		s.mu.Unlock()
		if paused {
			continue
		}
		cctx, cancel := context.WithTimeout(s.ctx, windowCallTimeout)
		now, ok := s.srv.tgt.actionWindow(cctx)
		cancel()
		if !ok {
			continue
		}
		if pid, app, stray := s.focus.stray(now, false); stray {
			s.restoreFocus(s.ctx, now, pid, app)
		}
	}
}

// restoreFocus brings pid back to the front and reports whether it is there.
func (s *session) restoreFocus(ctx context.Context, from targets.Window, pid int64, app string) bool {
	ctx, cancel := context.WithTimeout(ctx, restoreWait+windowCallTimeout)
	defer cancel()
	if !s.srv.tgt.activateWindow(ctx, pid) {
		s.log.Warn("could not bring the action window back", "app", app, "front", from.App)
		return false
	}
	deadline := time.Now().Add(restoreWait)
	for {
		if w, ok := s.srv.tgt.actionWindow(ctx); ok && w.PID == pid {
			s.log.Info("brought the action window back", "app", app, "was_in_front", from.App)
			s.metrics.FocusRestored()
			return true
		}
		if time.Now().After(deadline) {
			s.log.Warn("the action window did not come back", "app", app, "front", from.App)
			return false
		}
		select {
		case <-ctx.Done():
			return false
		case <-time.After(restorePoll):
		}
	}
}
