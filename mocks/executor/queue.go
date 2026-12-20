package main

import (
	"context"
	"errors"
	"fmt"
	"math"
	"net/url"
	"slices"
	"strings"
	"time"

	"github.com/shriyanshagnihotri/anydive/mocks/executor/internal/proto"
)

// box is the half side of the target region around each point (ADR-0002).
const box = 12

// worker runs the queue head by head (D-8). It is the only sender of
// in-order results.
func (s *session) worker() {
	for {
		s.mu.Lock()
		if s.closed {
			s.mu.Unlock()
			return
		}
		e, wait := s.pick()
		if e == nil {
			s.mu.Unlock()
			s.sleep(wait)
			continue
		}
		res := s.check(e, time.Now())
		if res != nil {
			s.pop(e, res)
			s.mu.Unlock()
			s.result(res)
			continue
		}
		s.mu.Unlock()
		s.execute(e)
	}
}

func (s *session) sleep(d time.Duration) {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-s.wake:
	case <-t.C:
	case <-s.done:
	}
}

// resolvable reports whether e can be decided now without waiting for ready.
func (s *session) resolvable(e *entry, now time.Time) bool {
	switch {
	case e.state() == proto.CommandStateReady:
		return true
	case s.halted[e.cmd.Batch] || s.paused:
		return true
	case e.state() == proto.CommandStateWithdrawn && !s.breaks("no_withdraw"):
		return true
	case !now.Before(e.deadline) && !s.breaks("no_timeout"):
		return true
	case e.state() == proto.CommandStateAnnounced && s.breaks("run_announced"):
		return true
	}
	return false
}

// pick returns the entry to decide next, or nil and how long to wait.
// Normally that is the queue head (C-1 rule 2); ready_order breaks it.
func (s *session) pick() (*entry, time.Duration) {
	if len(s.queue) == 0 {
		return nil, time.Hour
	}
	now := time.Now()
	if s.breaks("ready_order") {
		for _, e := range s.queue {
			if s.resolvable(e, now) {
				return e, 0
			}
		}
	}
	head := s.queue[0]
	if s.resolvable(head, now) {
		return head, 0
	}
	if s.breaks("no_timeout") {
		return nil, time.Hour
	}
	return nil, head.deadline.Sub(now)
}

func (s *session) pop(e *entry, res *proto.ResultBody) {
	s.queue = slices.DeleteFunc(s.queue, func(x *entry) bool { return x == e })
	if res != nil && res.Status != proto.ResultStatusSucceeded && res.Status != proto.ResultStatusSkipped &&
		!s.breaks("no_batch_halt") {
		s.halted[e.cmd.Batch] = true
	}
}

func reject(e *entry, c proto.ResultErrorCode, detail string) *proto.ResultBody {
	st := proto.ResultStatusRejected
	switch c {
	case proto.ResultErrorCodeBatchHalted:
		st = proto.ResultStatusSkipped
	case proto.ResultErrorCodeTimeout:
		st = proto.ResultStatusFailed
	}
	return &proto.ResultBody{ID: e.cmd.ID, Status: st, ErrorCode: code(c), Detail: str(detail)}
}

// check applies the checks of ADR-0002 in order (takeover first: C-1 rule 4
// wins over batch halting); nil means run it.
func (s *session) check(e *entry, now time.Time) *proto.ResultBody {
	c := e.cmd
	switch {
	case s.paused:
		return reject(e, proto.ResultErrorCodeTakeover, "paused by takeover; send resume")
	case s.halted[c.Batch] && !s.breaks("no_batch_halt"):
		return reject(e, proto.ResultErrorCodeBatchHalted, "an earlier command of batch "+c.Batch+" did not succeed")
	case c.State == proto.CommandStateWithdrawn && !s.breaks("no_withdraw"):
		return reject(e, proto.ResultErrorCodeWithdrawn, "withdrawn by the brain")
	case !now.Before(e.deadline) && !s.breaks("no_timeout"):
		return reject(e, proto.ResultErrorCodeTimeout, "deadline passed before the command started")
	case c.State != proto.CommandStateReady:
		return nil // run_announced: run it as if ready
	case c.Revision < s.revision && !s.breaks("no_superseded"):
		return reject(e, proto.ResultErrorCodeSuperseded, fmt.Sprintf("revision %d < current %d", c.Revision, s.revision))
	}
	if !s.breaks("no_unsupported") {
		sc := s.srv.script
		if !sc.supports(c.Type) {
			return reject(e, proto.ResultErrorCodeUnsupported, "target lacks "+string(c.Type))
		}
		if a, ok := e.args.(*proto.InspectArgs); ok && !sc.supportsKind(a.Kind) {
			return reject(e, proto.ResultErrorCodeUnsupported, "target lacks inspect kind "+string(a.Kind))
		}
	}
	if !s.breaks("no_hard_rules") {
		if why := s.forbidden(e); why != "" {
			return reject(e, proto.ResultErrorCodeNotAllowed, why)
		}
	}
	return s.checkFrame(e, now)
}

// forbidden applies the hard rules from ready.
func (s *session) forbidden(e *entry) string {
	a, ok := e.args.(*proto.LaunchArgs)
	if !ok {
		return ""
	}
	if a.App != nil {
		if s.rules.ExcludeFromCapture != nil && slices.Contains(s.rules.ExcludeFromCapture.Apps, *a.App) {
			return "app " + *a.App + " is excluded"
		}
		if s.rules.Allow != nil && !slices.Contains(s.rules.Allow.Apps, *a.App) {
			return "app " + *a.App + " is not on the allow list"
		}
	}
	if a.URL != nil && s.rules.Allow != nil {
		u, err := url.Parse(*a.URL)
		if err != nil || !domainAllowed(u.Hostname(), s.rules.Allow.Domains) {
			return "url " + *a.URL + " is not on the allow list"
		}
	}
	return ""
}

func domainAllowed(host string, domains []string) bool {
	for _, d := range domains {
		if d == host || strings.HasPrefix(d, "*.") && strings.HasSuffix(host, d[1:]) {
			return true
		}
	}
	return false
}

// points returns the frame-pixel points a command targets.
func points(args any) []proto.Point {
	switch a := args.(type) {
	case *proto.MoveArgs:
		return []proto.Point{{X: a.X, Y: a.Y}}
	case *proto.ClickArgs:
		return []proto.Point{{X: a.X, Y: a.Y}}
	case *proto.ScrollArgs:
		return []proto.Point{{X: a.X, Y: a.Y}}
	case *proto.DragArgs:
		return append([]proto.Point{a.From, a.To}, a.Path...)
	}
	return nil
}

// regions is the target region: from and to of a drag, not its path (RFC 0009).
func regions(args any) []proto.Region {
	var out []proto.Region
	pts := points(args)
	if _, ok := args.(*proto.DragArgs); ok {
		pts = pts[:2]
	}
	for _, p := range pts {
		out = append(out, proto.Region{X: p.X - box, Y: p.Y - box, Width: 2 * box, Height: 2 * box})
	}
	if a, ok := args.(*proto.InspectArgs); ok && a.Region != nil {
		out = append(out, *a.Region)
	}
	return out
}

// checkFrame does the freshness and bounds checks (stale_frame, out_of_bounds).
func (s *session) checkFrame(e *entry, now time.Time) *proto.ResultBody {
	if e.cmd.BasedOnFrame == nil || (e.cmd.Type == proto.CommandTypeInspect && !s.breaks("stale_inspect")) {
		return nil // inspect only reads the screen as it is now (RFC 0010)
	}
	fid := *e.cmd.BasedOnFrame
	rec, known := s.frames[fid]
	noStale := s.breaks("no_stale")
	if !noStale && !known {
		return reject(e, proto.ResultErrorCodeStaleFrame, "unknown frame "+fid)
	}
	if !noStale && s.srv.dev.captureAge(now) > s.srv.freshness {
		return reject(e, proto.ResultErrorCodeStaleFrame, "no capture within the freshness window")
	}
	if known && !s.breaks("no_bounds") {
		pts := points(e.args)
		if _, ok := e.args.(*proto.DragArgs); ok && s.breaks("drag_path_unchecked") {
			pts = pts[:2]
		}
		for _, p := range pts {
			if p.X < 0 || p.Y < 0 || p.X >= rec.width || p.Y >= rec.height {
				return reject(e, proto.ResultErrorCodeOutOfBounds,
					fmt.Sprintf("(%d,%d) outside %dx%d frame %s", p.X, p.Y, rec.width, rec.height, fid))
			}
		}
	}
	if noStale || !known {
		return nil
	}
	chs := s.srv.dev.changesSince(rec.changes)
	if mark, ok := s.batchStart[e.cmd.Batch]; ok && !s.breaks("self_stale") {
		chs = chs[:min(len(chs), max(0, mark-rec.changes))] // later ones are the batch's own
	}
	for _, ch := range chs {
		cr := scaleRegion(ch.region, rec.scale)
		for _, r := range regions(e.args) {
			if intersects(cr, r) {
				return reject(e, proto.ResultErrorCodeStaleFrame, "target region changed since "+fid)
			}
		}
	}
	return nil
}

func scaleRegion(r proto.Region, f float64) proto.Region {
	sc := func(v int64) int64 { return int64(math.Round(float64(v) * f)) }
	return proto.Region{X: sc(r.X), Y: sc(r.Y), Width: max(1, sc(r.Width)), Height: max(1, sc(r.Height))}
}

// execute performs e on the fake device and sends its result.
func (s *session) execute(e *entry) {
	sc := s.srv.script
	ctx, cancel := context.WithCancelCause(context.Background())
	defer cancel(nil)
	if !s.breaks("no_timeout") {
		var stop context.CancelFunc
		ctx, stop = context.WithDeadline(ctx, e.deadline)
		defer stop()
	}
	s.mu.Lock()
	s.runningCause, s.runningID = cancel, e.cmd.ID
	if _, ok := s.batchStart[e.cmd.Batch]; !ok {
		if s.batchStart == nil {
			s.batchStart = map[string]int{}
		}
		s.batchStart[e.cmd.Batch], _ = s.srv.dev.changeState()
	}
	s.mu.Unlock()

	start := time.Now()
	delay, fail := s.apply(sc.commandActions(e.cmd.ID, proto.TriggerPhaseStart))
	var payload any
	err := pause(ctx, sc.commandTime+delay)
	if err == nil {
		payload, err = s.perform(ctx, e)
	}
	finish := time.Now()
	s.apply(sc.commandActions(e.cmd.ID, proto.TriggerPhaseFinish))

	res := &proto.ResultBody{ID: e.cmd.ID, Status: proto.ResultStatusSucceeded}
	if fail != nil && err == nil && !s.breaks("swallow_failures") {
		c := proto.ResultErrorCodeTargetError
		if fail.Code != nil {
			c = *fail.Code
		}
		res.Status, res.ErrorCode, res.Detail = proto.ResultStatusFailed, code(c), fail.Detail
	}
	if err != nil {
		res.Status = proto.ResultStatusFailed
		switch cause := context.Cause(ctx); {
		case errors.Is(cause, errTakeover):
			res.ErrorCode = code(proto.ResultErrorCodeTakeover)
		case errors.Is(cause, errSuperseded):
			res.ErrorCode, res.Detail = code(proto.ResultErrorCodeSuperseded), str(err.Error())
		case errors.Is(cause, errClosed):
			return // session gone: no result (ADR-0002)
		default:
			res.ErrorCode = code(proto.ResultErrorCodeTimeout)
		}
	}
	readyAt := e.readyAt
	if readyAt.IsZero() {
		readyAt = start
	}
	started, finished, wait := s.us(start), s.us(finish), max(0, start.Sub(readyAt).Microseconds())
	res.StartedUs, res.FinishedUs, res.QueueWaitUs = &started, &finished, &wait

	s.mu.Lock()
	s.runningCause, s.runningID = nil, ""
	s.pop(e, res)
	closed := s.closed
	s.mu.Unlock()
	if closed {
		return
	}
	if payload != nil && res.Status == proto.ResultStatusSucceeded {
		if s.breaks("readback_after_result") {
			s.result(res)
			s.send(proto.MessageTypeReadback, payload)
			return
		}
		s.send(proto.MessageTypeReadback, payload)
	}
	s.result(res)
}

func pause(ctx context.Context, d time.Duration) error {
	if d <= 0 {
		return ctx.Err()
	}
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-t.C:
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

// perform applies the command's effect. It returns a readback body for inspect.
func (s *session) perform(ctx context.Context, e *entry) (any, error) {
	dev := s.srv.dev
	switch a := e.args.(type) {
	case *proto.HoldArgs:
		dev.hold(a.Key)
	case *proto.ReleaseArgs:
		dev.release(a.Key)
	case *proto.TextArgs:
		return nil, s.typeText(ctx, e, a.Text)
	case *proto.WaitArgs:
		d := time.Duration(a.Ms) * time.Millisecond
		if a.UntilChange != nil && *a.UntilChange {
			_, changed := dev.changeState()
			t := time.NewTimer(d)
			defer t.Stop()
			select {
			case <-t.C:
			case <-changed:
			case <-ctx.Done():
				return nil, ctx.Err()
			}
			return nil, nil
		}
		return nil, pause(ctx, d)
	case *proto.InspectArgs:
		rb := proto.ReadbackBody{ID: e.cmd.ID, Kind: a.Kind, Payload: s.srv.script.readbacks[a.Kind]}
		if !s.breaks("no_readback_url") {
			rb.URL = s.srv.script.url
		}
		return rb, nil
	}
	return nil, nil
}

// typeText types in 32-character chunks; a newer revision interrupts it
// between chunks (C-2).
func (s *session) typeText(ctx context.Context, e *entry, text string) error {
	runes := []rune(text)
	for i := 0; i < len(runes); i += 32 {
		s.mu.Lock()
		newer := s.revision > e.cmd.Revision && !s.breaks("no_superseded")
		s.mu.Unlock()
		if newer {
			s.mu.Lock()
			if s.runningCause != nil {
				s.runningCause(errSuperseded)
			}
			s.mu.Unlock()
			return fmt.Errorf("interrupted after %d of %d characters", i, len(runes))
		}
		if err := pause(ctx, s.srv.script.chunkTime); err != nil {
			return err
		}
	}
	return nil
}
