package session

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"slices"
	"strings"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/frames"
	"github.com/shriyanshagnihotri/anydive/executor/internal/geom"
	"github.com/shriyanshagnihotri/anydive/executor/internal/metrics"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/internal/queue"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

const (
	// textChunk is the largest text chunk sent to the target (C-2).
	textChunk = 32
	// box is half the side of the target region around each point (ADR-0002).
	box = 12
	// defaultMaxNodes applies to inspect without max_nodes.
	defaultMaxNodes = 200
)

// worker decides and runs commands one at a time in queue order (D-8). It is
// the only sender of in-order results.
func (s *session) worker() {
	defer s.guard("worker")
	defer close(s.workerDone) // runs before guard, so end never waits on itself
	for {
		picked := time.Now()
		e, v, wait, stop := s.next(picked)
		switch {
		case stop:
			return
		case e == nil:
			if !s.sleep(wait) {
				return
			}
		case v != nil:
			s.answer(e, v)
		default:
			s.execute(e, picked) // unlocks s.mu
		}
	}
}

// next pops the head under s.mu. When it returns a command to run, s.mu stays
// locked for execute, so a takeover cannot slip between the pop and the
// cancel hook. A panic in the checks unlocks first.
func (s *session) next(now time.Time) (e *queue.Entry, v *queue.Verdict, wait time.Duration, stop bool) {
	s.mu.Lock()
	keep := false
	defer func() {
		if !keep {
			s.mu.Unlock()
		}
	}()
	if s.ending {
		return nil, nil, 0, true
	}
	e, v, wait = s.q.Next(now, s.check)
	keep = e != nil && v == nil
	return e, v, wait, false
}

// sleep waits for a kick, the head's deadline, or the end; false at the end.
func (s *session) sleep(d time.Duration) bool {
	if d < 0 {
		d = time.Hour
	}
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-s.wake:
	case <-t.C:
	case <-s.ctx.Done():
		return false
	}
	return true
}

// answer sends a result decided without running the command.
func (s *session) answer(e *queue.Entry, v *queue.Verdict) {
	s.waitTakeover()
	res := &proto.ResultBody{ID: e.Cmd.ID, Status: v.Status, ErrorCode: codePtr(v.Code), Detail: strPtr(v.Detail)}
	s.writeResult(res)
	s.metrics.Result(metrics.Result{Type: string(e.Cmd.Type), Status: string(v.Status), Code: string(v.Code), At: time.Now()})
}

// waitTakeover holds results back until a takeover in progress has released
// all input and told the brain.
func (s *session) waitTakeover() {
	s.mu.Lock()
	tk := s.tkDone
	s.mu.Unlock()
	if tk != nil {
		select {
		case <-tk:
		case <-s.ctx.Done():
		}
	}
}

// writeResult stamps held keys and sends; nothing goes out once ending.
func (s *session) writeResult(r *proto.ResultBody) {
	s.mu.Lock()
	ending := s.ending
	s.mu.Unlock()
	if ending {
		return
	}
	r.HeldModifiers = s.srv.heldKeys()
	_ = s.send(proto.MessageTypeResult, r)
	s.mu.Lock()
	s.lastWritten = time.Now()
	s.mu.Unlock()
}

// check is checks 5 to 9 of ADR-0002, run under s.mu by the queue.
func (s *session) check(e *queue.Entry) *queue.Verdict {
	c := e.Cmd
	if !slices.Contains(s.srv.commands, c.Type) {
		return queue.Reject(proto.ResultErrorCodeUnsupported, "target lacks "+string(c.Type))
	}
	if a, ok := e.Args.(*proto.InspectArgs); ok && !slices.Contains(s.srv.caps.InspectKinds, a.Kind) {
		return queue.Reject(proto.ResultErrorCodeUnsupported, "target lacks inspect kind "+string(a.Kind))
	}
	if why := forbidden(e.Args, s.rules); why != "" {
		return queue.Reject(proto.ResultErrorCodeNotAllowed, why)
	}
	if c.BasedOnFrame == nil || c.Type == proto.CommandTypeInspect {
		// inspect only reads, and reads the screen as it is now; its region
		// maps through its frame, else the latest one (RFC 0010). It is never
		// stale, so a check right after the brain's own action is answered.
		return nil
	}
	fid := *c.BasedOnFrame
	info, known := s.pipe.Lookup(fid)
	if !known {
		return queue.Reject(proto.ResultErrorCodeStaleFrame, "unknown frame "+fid)
	}
	fresh := time.Duration(s.srv.cfg.FreshnessMs) * time.Millisecond
	if time.Since(s.pipe.LastCapture()) > fresh {
		return queue.Reject(proto.ResultErrorCodeStaleFrame, "no capture within the freshness window")
	}
	m := info.Mapper
	for _, p := range points(e.Args) {
		if !m.InFrame(p) {
			return queue.Reject(proto.ResultErrorCodeOutOfBounds,
				fmt.Sprintf("(%d,%d) outside %dx%d frame %s", p.X, p.Y, m.FrameW, m.FrameH, fid))
		}
	}
	mark, inBatch := s.marks.get(c.Batch, s.pipe)
	for _, r := range regions(e.Args) {
		nr := m.FrameToNative(r)
		if !inBatch && s.pipe.ChangedSince(info.Seq, nr) {
			return queue.Reject(proto.ResultErrorCodeStaleFrame, "target region changed since "+fid)
		}
		if inBatch && s.pipe.ChangedBefore(mark, info.Seq, nr) {
			return queue.Reject(proto.ResultErrorCodeStaleFrame,
				"target region changed since "+fid+" before batch "+c.Batch+" started")
		}
	}
	return nil
}

// forbidden applies the hard rules from ready to launch (C-8).
func forbidden(args any, rules proto.HardRules) string {
	a, ok := args.(*proto.LaunchArgs)
	if !ok {
		return ""
	}
	if a.App != nil {
		if ex := rules.ExcludeFromCapture; ex != nil && containsFold(ex.Apps, *a.App) {
			return "app " + *a.App + " is excluded"
		}
		if rules.Allow != nil && !containsFold(rules.Allow.Apps, *a.App) {
			return "app " + *a.App + " is not on the allow list"
		}
	}
	if a.URL != nil && rules.Allow != nil {
		u, err := url.Parse(*a.URL)
		if err != nil || !domainAllowed(u.Hostname(), rules.Allow.Domains) {
			return "url is not on the allow list"
		}
	}
	return ""
}

func containsFold(list []string, v string) bool {
	return slices.ContainsFunc(list, func(x string) bool { return strings.EqualFold(x, v) })
}

func domainAllowed(host string, domains []string) bool {
	host = strings.ToLower(host)
	if host == "" {
		return false
	}
	for _, d := range domains {
		d = strings.ToLower(d)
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

// regions is the target region of a command in frame pixels: a 24x24 box
// around each point, and an inspect's region (ADR-0002). A drag's path
// waypoints are checked for bounds only, not for freshness: the region of a
// drag is where it presses and releases (RFC 0009).
func regions(args any) []geom.Rect {
	var out []geom.Rect
	pts := points(args)
	if _, ok := args.(*proto.DragArgs); ok {
		pts = pts[:2]
	}
	for _, p := range pts {
		x, y := int(p.X), int(p.Y)
		out = append(out, geom.Rect{X0: x - box, Y0: y - box, X1: x + box, Y1: y + box})
	}
	if a, ok := args.(*proto.InspectArgs); ok && a.Region != nil {
		out = append(out, geom.FromRegion(*a.Region))
	}
	return out
}

// launchShownWait bounds how long a launch result waits for a frame
// captured after the launch. A busy machine was seen to need 2.7 s.
const launchShownWait = 5 * time.Second

// errText reports a text command cut short between chunks.
type errText struct{ done, total int }

func (e errText) Error() string {
	return fmt.Sprintf("interrupted after %d of %d characters", e.done, e.total)
}

// execute runs e. Called with s.mu held; it unlocks.
func (s *session) execute(e *queue.Entry, picked time.Time) {
	ctx, cancel := context.WithCancelCause(s.ctx)
	ctx, stop := context.WithDeadlineCause(ctx, e.Deadline, errDeadline)
	defer stop()
	defer cancel(nil)
	s.run = &running{id: e.Cmd.ID, cancel: cancel}
	since := later(e.ReceivedAt, s.lastWritten)
	pipe := s.pipe
	s.marks.start(e.Cmd.Batch, pipe)
	s.mu.Unlock()

	start := time.Now()
	s.focus.start()
	err := s.srv.tgt.Phase(ctx, e.Cmd.ID, targets.PhaseStart)
	var rb *proto.ReadbackBody
	var targetTime time.Duration
	if err == nil {
		t0 := time.Now()
		rb, err = s.perform(ctx, e, pipe)
		targetTime = time.Since(t0)
	}
	finished := time.Now()
	if ferr := s.srv.tgt.Phase(ctx, e.Cmd.ID, targets.PhaseFinish); ferr != nil && ctx.Err() == nil {
		s.log.Warn("finish phase failed", "id", e.Cmd.ID, "code", targets.CodeOf(ferr))
	}
	if err == nil && e.Cmd.Type == proto.CommandTypeLaunch {
		// A launch changes the whole screen, often after the session
		// started on a page left by an earlier session. Its result goes out
		// only once the brain has a frame showing the screen as it was after
		// the launch finished: a frame captured then, or the last sent frame
		// when a capture from then equalled it (that frame's captured_at_us
		// may then be a little before finished_us). So the brain never plans
		// on the old page.
		if !pipe.WaitShown(ctx, finished, launchShownWait) {
			s.log.Warn("no frame after launch", "id", e.Cmd.ID, "waited", launchShownWait)
		}
	}
	afterPhase := time.Now()

	res := &proto.ResultBody{ID: e.Cmd.ID, Status: proto.ResultStatusSucceeded}
	if err != nil {
		var closed bool
		res.Status, res.ErrorCode, res.Detail, closed = s.classify(ctx, err)
		if closed {
			if isInput(e.Cmd.Type) {
				// end may have released before this call returned.
				s.srv.releaseAll("input returned after session end")
			}
			s.finishRun(e, res.Status)
			return // the session is gone: no result (ADR-0002)
		}
		broken := res.ErrorCode != nil && *res.ErrorCode == proto.ResultErrorCodeTargetError
		if isInput(e.Cmd.Type) && (ctx.Err() != nil || broken) {
			// A cancelled or failed input may have left a button or key
			// down; held_modifiers then reports the released state.
			s.srv.releaseAll("interrupted " + string(e.Cmd.Type))
		}
	}
	res.Window = s.noteWindow(s.ctx, e.Cmd.Type, e.Cmd.Batch, pipe)
	s.focus.finish(nil, time.Now())
	readyAt := e.ReadyAt
	if readyAt.IsZero() {
		readyAt = start
	}
	st, fin, wait := s.us(start), s.us(finished), max(0, start.Sub(readyAt).Microseconds())
	res.StartedUs, res.FinishedUs, res.QueueWaitUs = &st, &fin, &wait
	if !s.finishRun(e, res.Status) {
		return
	}
	s.waitTakeover()
	if rb != nil && res.Status == proto.ResultStatusSucceeded {
		_ = s.send(proto.MessageTypeReadback, rb)
	}
	s.writeResult(res)
	written := time.Now()
	coreTime := start.Sub(since) + written.Sub(afterPhase)
	if targetTime > 0 && e.Cmd.Type != proto.CommandTypeWait {
		coreTime += finished.Sub(start) - targetTime // mapping and chunking around the target
	}
	s.metrics.Result(metrics.Result{Type: string(e.Cmd.Type), Status: string(res.Status), Code: codeStr(res.ErrorCode),
		Ran: true, Exec: finished.Sub(start), QueueWait: time.Duration(wait) * time.Microsecond,
		Overhead: max(0, coreTime), At: written})
}

// finishRun clears the running command and records its status; false when
// the session is ending.
func (s *session) finishRun(e *queue.Entry, st proto.ResultStatus) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.run = nil
	s.q.Finish(e, st)
	return !s.ending
}

// classify turns an execution error into a result status and code.
func (s *session) classify(ctx context.Context, err error) (proto.ResultStatus, *proto.ResultErrorCode, *string, bool) {
	failed := proto.ResultStatusFailed
	if ctx.Err() != nil {
		switch cause := context.Cause(ctx); {
		case errors.Is(cause, errClosed), s.ctx.Err() != nil:
			return failed, nil, nil, true
		case errors.Is(cause, errTakeover):
			return failed, codePtr(proto.ResultErrorCodeTakeover), strPtr("a human took control"), false
		default:
			return failed, codePtr(proto.ResultErrorCodeTimeout), strPtr("deadline_ms passed while running"), false
		}
	}
	var wc errWindowChanged
	if errors.As(err, &wc) {
		return proto.ResultStatusRejected, codePtr(proto.ResultErrorCodeStaleFrame), strPtr(clip(wc.Error(), 1999)), false
	}
	var et errText
	if errors.As(err, &et) {
		return failed, codePtr(proto.ResultErrorCodeSuperseded), strPtr(et.Error()), false
	}
	code := targets.CodeOf(err)
	detail := strPtr(truncate(err.Error(), 2000))
	switch code {
	case proto.ResultErrorCodeUnsupported:
		return proto.ResultStatusRejected, codePtr(code), detail, false
	case proto.ResultErrorCodePermissionMissing, proto.ResultErrorCodeTargetError:
		return failed, codePtr(code), detail, false
	}
	return failed, codePtr(proto.ResultErrorCodeTargetError), detail, false
}

func truncate(v string, n int) string {
	if len(v) <= n {
		return v
	}
	return v[:n]
}

func codeStr(c *proto.ResultErrorCode) string {
	if c == nil {
		return ""
	}
	return string(*c)
}

// isInput reports command types that press keys or buttons.
func isInput(t proto.CommandType) bool {
	switch t {
	case proto.CommandTypeWait, proto.CommandTypeStop, proto.CommandTypeInspect, proto.CommandTypeLaunch:
		return false
	}
	return true
}

// perform does the command: the core handles wait, stop and text chunking;
// everything else goes to the target with coordinates mapped (D-7).
func (s *session) perform(ctx context.Context, e *queue.Entry, pipe *frames.Pipeline) (*proto.ReadbackBody, error) {
	if err := s.checkWindow(ctx, e, pipe); err != nil {
		return nil, err
	}
	switch a := e.Args.(type) {
	case *proto.WaitArgs:
		return nil, s.wait(ctx, a, pipe)
	case *proto.StopArgs:
		s.log.Info("planner stop", "id", e.Cmd.ID, "outcome", a.Outcome)
		return nil, nil
	case *proto.TextArgs:
		return nil, s.typeText(ctx, e, a.Text)
	case *proto.InspectArgs:
		return s.inspect(ctx, e, a, pipe)
	}
	m := s.mapperFor(e, pipe)
	args, err := mapArgs(e.Args, m)
	if err != nil {
		return nil, err
	}
	s.showAction(args)
	out, err := s.srv.tgt.Do(ctx, s.targetCommand(e, args))
	if err != nil {
		return nil, err
	}
	s.recordHeld(out, e.Args)
	return nil, nil
}

func (s *session) targetCommand(e *queue.Entry, args any) targets.Command {
	s.mu.Lock()
	defer s.mu.Unlock()
	return targets.Command{ID: e.Cmd.ID, Type: e.Cmd.Type, Display: s.display.ID, Args: args, Interactive: s.interactive}
}

func (s *session) recordHeld(out targets.Outcome, args any) {
	if out.HeldKeys != nil {
		s.srv.setHeld(out.HeldKeys)
	} else {
		s.srv.track(args)
	}
}

// mapperFor is the mapping of the command's frame, else of the latest frame.
func (s *session) mapperFor(e *queue.Entry, pipe *frames.Pipeline) geom.Mapper {
	if e.Cmd.BasedOnFrame != nil {
		if info, ok := pipe.Lookup(*e.Cmd.BasedOnFrame); ok {
			return info.Mapper
		}
	}
	return pipe.Mapper()
}

// mapArgs copies args with every frame-pixel coordinate in display points.
func mapArgs(args any, m geom.Mapper) (any, error) {
	switch a := args.(type) {
	case *proto.MoveArgs:
		c := *a
		p := m.ToPoint(proto.Point{X: a.X, Y: a.Y})
		c.X, c.Y = p.X, p.Y
		return &c, nil
	case *proto.ClickArgs:
		c := *a
		p := m.ToPoint(proto.Point{X: a.X, Y: a.Y})
		c.X, c.Y = p.X, p.Y
		return &c, nil
	case *proto.DragArgs:
		c := *a
		c.From, c.To = m.ToPoint(a.From), m.ToPoint(a.To)
		if a.Path != nil {
			c.Path = make([]proto.Point, len(a.Path))
			for i, p := range a.Path {
				c.Path[i] = m.ToPoint(p)
			}
		}
		return &c, nil
	case *proto.ScrollArgs:
		c := *a
		p := m.ToPoint(proto.Point{X: a.X, Y: a.Y})
		c.X, c.Y = p.X, p.Y
		c.Dx, c.Dy = m.ToPointDistance(a.Dx, a.Dy)
		return &c, nil
	case *proto.PressArgs, *proto.HoldArgs, *proto.ReleaseArgs, *proto.LaunchArgs:
		return args, nil
	}
	return nil, &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: fmt.Sprintf("no mapping for %T", args)}
}

// wait sleeps, ending early on a screen change when asked (C-2).
func (s *session) wait(ctx context.Context, a *proto.WaitArgs, pipe *frames.Pipeline) error {
	var changed <-chan struct{}
	if a.UntilChange != nil && *a.UntilChange {
		changed = pipe.Changes()
	}
	t := time.NewTimer(time.Duration(a.Ms) * time.Millisecond)
	defer t.Stop()
	select {
	case <-t.C:
	case <-changed:
	case <-ctx.Done():
		return context.Cause(ctx)
	}
	return nil
}

// typeText sends text in chunks of at most 32 characters; a newer revision
// interrupts it between chunks (C-2).
func (s *session) typeText(ctx context.Context, e *queue.Entry, text string) error {
	s.showAction(&proto.TextArgs{Text: text})
	runes := []rune(text)
	for i := 0; i < len(runes); i += textChunk {
		s.mu.Lock()
		newer := s.q.Revision() > e.Cmd.Revision
		s.mu.Unlock()
		if newer {
			return errText{done: i, total: len(runes)}
		}
		chunk := &proto.TextArgs{Text: string(runes[i:min(i+textChunk, len(runes))])}
		out, err := s.srv.tgt.Do(ctx, s.targetCommand(e, chunk))
		if err != nil {
			return err
		}
		s.recordHeld(out, chunk)
	}
	return nil
}

// inspect asks the target and maps the answer back to frame pixels.
func (s *session) inspect(ctx context.Context, e *queue.Entry, a *proto.InspectArgs, pipe *frames.Pipeline) (*proto.ReadbackBody, error) {
	m := s.mapperFor(e, pipe)
	maxNodes := defaultMaxNodes
	if a.MaxNodes != nil {
		maxNodes = int(*a.MaxNodes)
	}
	req := targets.InspectRequest{ID: e.Cmd.ID, Kind: a.Kind, Query: a.Query, MaxNodes: maxNodes}
	s.mu.Lock()
	req.Display = s.display.ID
	s.mu.Unlock()
	if a.Region != nil {
		r := m.RegionToPoints(*a.Region)
		req.Region = &r
	}
	rb, err := s.srv.tgt.Inspect(ctx, req)
	if err != nil {
		return nil, err
	}
	payload, truncated, err := mapPayload(a.Kind, rb.Payload, m, maxNodes)
	if err != nil {
		return nil, err
	}
	raw, err := marshalPayload(payload)
	if err != nil {
		return nil, err
	}
	body := &proto.ReadbackBody{ID: e.Cmd.ID, Kind: a.Kind, Payload: raw, Truncated: truncated || rb.Truncated}
	if rb.URL != "" {
		u := rb.URL
		body.URL = &u
	}
	return body, nil
}

func later(a, b time.Time) time.Time {
	if b.After(a) {
		return b
	}
	return a
}
