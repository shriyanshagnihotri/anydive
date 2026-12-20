package session

import (
	"context"

	"github.com/shriyanshagnihotri/anydive/executor/internal/frames"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// The action display (RFC 0003): unless the brain named a display in ready,
// the session captures the display that holds the action window and moves
// capture when the window moves to another display. Frames carry their
// display; frame ids keep counting across a move, and commands based on a
// frame of the previous display are refused as stale_frame (unknown frame).

// windowDisplay is the display of the current action window, else def.
func (s *session) windowDisplay(def proto.Display) proto.Display {
	ctx, cancel := context.WithTimeout(s.ctx, windowCallTimeout)
	defer cancel()
	w, ok := s.srv.tgt.actionWindow(ctx)
	if !ok {
		return def
	}
	if d, found := s.displayByID(w.Display); found {
		return d
	}
	return def
}

func (s *session) displayByID(id string) (proto.Display, bool) {
	if id == "" {
		return proto.Display{}, false
	}
	for _, d := range s.srv.caps.Displays {
		if d.ID == id {
			return d, true
		}
	}
	return proto.Display{}, false
}

// runPipe feeds raw captures to pipe until ctx ends. The returned channel
// closes when the pipeline has stopped sending.
func (s *session) runPipe(ctx context.Context, pipe *frames.Pipeline, raw <-chan targets.Frame) <-chan struct{} {
	done := make(chan struct{})
	go func() {
		defer close(done)
		defer s.guard("frames")
		if err := pipe.Run(ctx, raw); err != nil {
			s.log.Warn("frame pipeline stopped", "err", err)
		}
	}()
	return done
}

// followWindow moves capture to the display holding w when the session
// follows the action window and w is on another known display. Worker
// goroutine only, between commands.
func (s *session) followWindow(w targets.Window) {
	s.mu.Lock()
	follow, current := s.follow, s.display.ID
	s.mu.Unlock()
	if !follow || w.Display == "" || w.Display == current {
		return
	}
	d, ok := s.displayByID(w.Display)
	if !ok {
		return
	}
	s.switchDisplay(d)
}

// switchDisplay starts capture on d, stops the old capture and waits for
// its pipeline to stop, then numbers the new pipeline's frames after the
// last one sent, so no frame id repeats. On failure the session keeps its
// display.
func (s *session) switchDisplay(d proto.Display) {
	s.mu.Lock()
	opts, old, oldPipe, oldDone, c := s.capOpts, s.capCancel, s.pipe, s.pipeDone, s.capture
	s.mu.Unlock()
	if oldPipe == nil {
		return
	}
	opts.Display = d.ID
	cctx, cancel := context.WithCancel(s.ctx)
	raw, err := s.srv.tgt.StartCapture(cctx, opts)
	if err != nil {
		cancel()
		s.log.Warn("could not move capture to the action window's display", "display", d.ID, "code", targets.CodeOf(err))
		return
	}
	if old != nil {
		old()
	}
	if oldDone != nil {
		<-oldDone
	}
	cfg := s.srv.frameConfig(d, c, s.start, s.sendFrame)
	cfg.FirstFrame = oldPipe.Stats().Sent
	pipe := frames.New(cfg)
	done := s.runPipe(cctx, pipe, raw)
	s.mu.Lock()
	s.display, s.pipe, s.capOpts, s.capCancel, s.pipeDone = d, pipe, opts, cancel, done
	s.mu.Unlock()
	s.log.Info("capture moved to the action window's display", "display", d.ID)
}
