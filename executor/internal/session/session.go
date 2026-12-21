package session

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"runtime/debug"
	"slices"
	"sync"
	"time"

	"github.com/gorilla/websocket"

	"github.com/shriyanshagnihotri/anydive/executor/internal/frames"
	"github.com/shriyanshagnihotri/anydive/executor/internal/metrics"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/internal/queue"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

const (
	// readLimit caps one inbound message (commands are small; text <= 10000).
	readLimit = 1 << 20
	// writeTimeout bounds one outbound write, so a stuck brain cannot wedge
	// the executor.
	writeTimeout = 10 * time.Second
	// overlayTimeout bounds one overlay call.
	overlayTimeout = 2 * time.Second
	// pingEvery and readTimeout detect a brain that hangs or vanishes
	// without closing: no message or pong for readTimeout ends the session.
	pingEvery   = 10 * time.Second
	readTimeout = 30 * time.Second
	// workerWait bounds how long end waits for a running command to return
	// before releasing input anyway.
	workerWait = 5 * time.Second
	// maxApprovalS caps an approval's timeout_s.
	maxApprovalS = 3600
)

// Causes for cancelling a running command.
var (
	errTakeover   = errors.New("takeover")
	errSuperseded = errors.New("superseded by a newer revision")
	errClosed     = errors.New("session closed")
	errDeadline   = errors.New("deadline passed")
)

// endKind says how a session ends.
type endKind int

const (
	endDisconnect endKind = iota // read error or the brain closed
	endDropped                   // scripted drop: no close frame
	endBrainStop                 // stop from the brain: answer stop ack
	endShutdown                  // executor shutting down: send stop shutdown
	endError                     // internal error: send stop error
	endProtocol                  // fatal protocol error already reported
)

func (k endKind) String() string {
	switch k {
	case endDisconnect:
		return "disconnect"
	case endDropped:
		return "dropped"
	case endBrainStop:
		return "stop"
	case endShutdown:
		return "shutdown"
	case endError:
		return "error"
	case endProtocol:
		return "protocol"
	}
	return "unknown"
}

// running is the command being executed.
type running struct {
	id     string
	cancel context.CancelCauseFunc
}

// session is one brain connection (C-1).
type session struct {
	srv     *Server
	conn    *websocket.Conn
	id      string
	start   time.Time
	log     *slog.Logger
	metrics *metrics.Session
	ctx     context.Context
	cancel  context.CancelFunc
	wake    chan struct{}
	overlay chan targets.OverlayUpdate
	endOnce sync.Once
	done    chan struct{}
	// workerDone closes when the worker returns, so end can wait for a
	// running target call before releasing input.
	workerDone chan struct{}

	wmu      sync.Mutex
	seq      int64
	wclosed  bool
	wstopped bool // stop is being sent: nothing else goes out

	mu          sync.Mutex
	ready       bool
	ending      bool
	brainSeq    int64
	display     proto.Display
	capture     proto.CaptureOptions
	rules       proto.HardRules
	interactive bool
	q           *queue.Queue
	pipe        *frames.Pipeline
	run         *running
	tkDone      chan struct{}
	lastWritten time.Time
	approvals   map[string]bool // approval.request ids being answered
	// marks holds the change log as of the start of recent batches (RFC
	// 0009): changes after it are the batch's own and never make a later
	// command of that batch stale. Cleared on takeover.
	marks batchMarks

	action actionState // worker goroutine only (RFC 0002)
	focus  focusState  // what the focus keeper needs (RFC 0011)
	// follow moves capture to the display of the action window (RFC 0003);
	// true unless ready named a display. capCancel ends the current capture.
	follow    bool
	capOpts   targets.CaptureOptions
	capCancel context.CancelFunc
	pipeDone  <-chan struct{}
}

func newSession(srv *Server, conn *websocket.Conn, id string) *session {
	ctx, cancel := context.WithCancel(context.Background())
	return &session{
		srv: srv, conn: conn, id: id, start: time.Now(),
		log:     srv.log.With("session", id),
		metrics: metrics.New(),
		ctx:     ctx, cancel: cancel,
		wake:       make(chan struct{}, 1),
		overlay:    make(chan targets.OverlayUpdate, 16),
		done:       make(chan struct{}),
		workerDone: make(chan struct{}),
		approvals:  map[string]bool{},
		q:          queue.New(time.Duration(srv.cfg.DefaultDeadlineMs) * time.Millisecond),
	}
}

func (s *session) us(t time.Time) int64 { return max(0, t.Sub(s.start).Microseconds()) }

func (s *session) kick() {
	select {
	case s.wake <- struct{}{}:
	default:
	}
}

// guard recovers a panic in one of the session's goroutines: it logs the
// stack and ends the session, which releases all input.
func (s *session) guard(where string) {
	if r := recover(); r != nil {
		// The panic value may quote command text: log its type only.
		s.log.Error("executor panic", "where", where, "panic_type", fmt.Sprintf("%T", r), "stack", string(debug.Stack()))
		s.end(endError)
	}
}

// serve runs the session on the handler goroutine until the connection ends.
func (s *session) serve() {
	defer s.guard("reader")
	s.conn.SetReadLimit(readLimit)
	alive := func() { _ = s.conn.SetReadDeadline(time.Now().Add(readTimeout)) }
	alive()
	s.conn.SetPongHandler(func(string) error { alive(); return nil })
	s.sendHello()
	go s.worker()
	go s.overlayLoop()
	go s.pinger()
	go s.keepFocus()
	for {
		_, data, err := s.conn.ReadMessage()
		if err != nil {
			break
		}
		alive()
		if !s.receive(data, time.Now()) {
			break
		}
	}
	s.end(endDisconnect)
}

// pinger pings the brain so a vanished peer is noticed (see readTimeout).
func (s *session) pinger() {
	t := time.NewTicker(pingEvery)
	defer t.Stop()
	for {
		select {
		case <-s.ctx.Done():
			return
		case <-t.C:
			// WriteControl may run concurrently with other writes.
			_ = s.conn.WriteControl(websocket.PingMessage, nil, time.Now().Add(writeTimeout))
		}
	}
}

func (s *session) sendHello() {
	caps := s.srv.caps
	hello := proto.HelloBody{
		ProtocolVersions: ProtocolVersions,
		ExecutorVersion:  s.srv.cfg.ExecutorVersion,
		Target:           caps.Target,
		Displays:         caps.Displays,
		Capabilities: proto.Capabilities{
			InspectKinds: nonNil(caps.InspectKinds),
			ImageFormats: frames.Formats(),
			Overlay:      caps.Overlay,
			HumanInput:   caps.HumanInput,
		},
		Commands: s.srv.commands,
		Limits: proto.Limits{FreshnessMs: s.srv.cfg.FreshnessMs, MaxWaitMs: 10000,
			TextChunkChars: textChunk, DefaultDeadlineMs: s.srv.cfg.DefaultDeadlineMs},
	}
	_ = s.send(proto.MessageTypeHello, hello)
}

func nonNil[T any](v []T) []T {
	if v == nil {
		return []T{}
	}
	return v
}

// end tears the session down once: no more results, the running command is
// cancelled and awaited (bounded), all input is released, then the brain is
// told (stop ack, shutdown or error) and the connection closes. The slot is
// freed before the close, so a brain that reconnects at once is not refused
// as busy.
func (s *session) end(kind endKind) {
	s.endOnce.Do(func() {
		s.cancel()
		s.mu.Lock()
		s.ending = true
		if s.run != nil {
			s.run.cancel(errClosed)
		}
		s.mu.Unlock()
		s.awaitWorker()
		s.srv.releaseAll("session end")
		s.clearOverlay()
		s.sendStop(kind)
		s.srv.detach(s)
		s.closeConn(kind == endDropped)
		close(s.done)
		s.log.Info("session closed", "how", kind)
	})
}

// awaitWorker waits for the worker to return, so a target call still in
// flight cannot press a key after the release. A target that ignores
// cancellation is given workerWait; the worker releases again on return.
func (s *session) awaitWorker() {
	t := time.NewTimer(workerWait)
	defer t.Stop()
	select {
	case <-s.workerDone:
	case <-t.C:
		s.log.Error("running command did not return after cancel; releasing anyway")
	}
}

func (s *session) clearOverlay() {
	if !s.srv.caps.Overlay {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), overlayTimeout)
	defer cancel()
	if err := s.srv.tgt.Overlay(ctx, targets.OverlayUpdate{Clear: true}); err != nil {
		s.log.Warn("overlay not cleared", "code", targets.CodeOf(err))
	}
}

// sendStop blocks every other message, then sends stop when the end kind
// has one. No result or frame can follow it.
func (s *session) sendStop(kind endKind) {
	var reason proto.StopReason
	switch kind {
	case endBrainStop:
		reason = proto.StopReasonAck
	case endShutdown:
		reason = proto.StopReasonShutdown
	case endError:
		reason = proto.StopReasonError
	}
	s.wmu.Lock()
	s.wstopped = true
	s.wmu.Unlock()
	if reason != "" {
		_ = s.send(proto.MessageTypeStop, proto.StopBody{Reason: reason})
	}
}

// closeConn closes the connection; dropped skips the close frame.
func (s *session) closeConn(dropped bool) {
	s.wmu.Lock()
	defer s.wmu.Unlock()
	if dropped {
		_ = s.conn.UnderlyingConn().Close()
	} else {
		_ = s.conn.SetWriteDeadline(time.Now().Add(time.Second))
		_ = s.conn.WriteMessage(websocket.CloseMessage,
			websocket.FormatCloseMessage(websocket.CloseNormalClosure, "session ended"))
		_ = s.conn.Close()
	}
	s.wclosed = true
}

// send writes one envelope. seq and ts_us are assigned under the write lock,
// so both grow in write order.
func (s *session) send(t proto.MessageType, body any) error {
	raw, err := json.Marshal(body)
	if err != nil {
		return fmt.Errorf("marshal %s: %w", t, err)
	}
	s.wmu.Lock()
	defer s.wmu.Unlock()
	if s.wclosed || (s.wstopped && t != proto.MessageTypeStop) {
		return errClosed
	}
	s.seq++
	data, err := json.Marshal(proto.Envelope{V: 0, Type: t, Session: s.id, Seq: s.seq,
		TsUs: s.us(time.Now()), Body: raw})
	if err != nil {
		return fmt.Errorf("marshal envelope: %w", err)
	}
	_ = s.conn.SetWriteDeadline(time.Now().Add(writeTimeout))
	if err := s.conn.WriteMessage(websocket.TextMessage, data); err != nil {
		s.wclosed = true
		_ = s.conn.Close() // the reader sees it and ends the session
		return fmt.Errorf("write %s: %w", t, err)
	}
	return nil
}

func (s *session) protoError(code proto.ProtocolErrorCode, detail string, ref int64) {
	body := proto.ErrorBody{Code: code, Detail: detail}
	if ref > 0 {
		body.RefSeq = &ref
	}
	_ = s.send(proto.MessageTypeError, body)
}

type inbound struct {
	V    *int64          `json:"v"`
	Type string          `json:"type"`
	Seq  int64           `json:"seq"`
	Body json.RawMessage `json:"body"`
}

// receive handles one message; false ends the session.
func (s *session) receive(data []byte, now time.Time) bool {
	var in inbound
	if err := json.Unmarshal(data, &in); err != nil || in.Type == "" || len(in.Body) == 0 || string(in.Body) == "null" {
		s.protoError(proto.ProtocolErrorCodeBadMessage, "not a C-1 envelope", 0)
		return true
	}
	if in.V == nil || *in.V != 0 {
		s.protoError(proto.ProtocolErrorCodeVersionUnsupported, "envelope v must be 0", in.Seq)
		s.end(endProtocol)
		return false
	}
	s.mu.Lock()
	expect := s.brainSeq + 1
	s.brainSeq = in.Seq
	ready := s.ready
	s.mu.Unlock()
	if in.Seq != expect {
		s.protoError(proto.ProtocolErrorCodeBadSeq, fmt.Sprintf("seq %d, expected %d", in.Seq, expect), in.Seq)
	}
	t := proto.MessageType(in.Type)
	if !t.Valid() {
		s.protoError(proto.ProtocolErrorCodeUnknownType, fmt.Sprintf("unknown message type %q", in.Type), in.Seq)
		return true
	}
	if !ready && t != proto.MessageTypeReady && t != proto.MessageTypeStop {
		s.protoError(proto.ProtocolErrorCodeNotReady, "send ready first", in.Seq)
		return true
	}
	switch t {
	case proto.MessageTypeReady:
		return s.onReady(in)
	case proto.MessageTypeInstruction:
		var b proto.InstructionBody
		if s.decode(in, &b) {
			s.raise(b.Revision, false, in.Seq)
		}
	case proto.MessageTypeResume:
		var b proto.ResumeBody
		if s.decode(in, &b) {
			s.raise(b.Revision, true, in.Seq)
		}
	case proto.MessageTypeCommand:
		s.onCommand(in, now)
	case proto.MessageTypeApprovalRequest:
		var b proto.ApprovalRequestBody
		if s.decode(in, &b) {
			go s.approve(b)
		}
	case proto.MessageTypeOverlay:
		var b proto.OverlayBody
		if s.decode(in, &b) {
			s.onOverlay(b)
		}
	case proto.MessageTypeStop:
		s.end(endBrainStop)
		return false
	default:
		s.protoError(proto.ProtocolErrorCodeBadMessage, fmt.Sprintf("%s goes from executor to brain", t), in.Seq)
	}
	return true
}

func (s *session) decode(in inbound, v any) bool {
	if err := json.Unmarshal(in.Body, v); err != nil {
		s.protoError(proto.ProtocolErrorCodeBadMessage, err.Error(), in.Seq)
		return false
	}
	return true
}

// onReady checks the version and capture options and starts capture.
func (s *session) onReady(in inbound) bool {
	var b proto.ReadyBody
	if !s.decode(in, &b) {
		return true
	}
	if !slices.Contains(ProtocolVersions, b.Version) {
		s.protoError(proto.ProtocolErrorCodeVersionUnsupported, "version "+b.Version+" is not spoken", in.Seq)
		s.end(endProtocol)
		return false
	}
	c := b.Capture
	if !(c.MaxFps > 0 && c.MaxFps <= 30) || c.MaxWidth < 64 || c.MaxWidth > 7680 || !c.Format.Valid() {
		s.protoError(proto.ProtocolErrorCodeBadMessage, "capture needs max_fps 0..30, max_width 64..7680, a format", in.Seq)
		return true
	}
	disp, ok := s.pickDisplay(c.Display)
	if !ok {
		s.protoError(proto.ProtocolErrorCodeBadMessage, "unknown display "+*c.Display, in.Seq)
		return true
	}
	follow := c.Display == nil
	if follow {
		disp = s.windowDisplay(disp)
	}
	s.mu.Lock()
	if s.ready {
		s.mu.Unlock()
		s.protoError(proto.ProtocolErrorCodeBadMessage, "ready sent twice", in.Seq)
		return true
	}
	s.ready, s.capture, s.rules, s.display = true, c, b.HardRules, disp
	s.follow = follow
	s.interactive = b.Interactive == nil || *b.Interactive
	s.pipe = frames.New(s.srv.frameConfig(disp, c, s.start, s.sendFrame))
	s.mu.Unlock()

	opts := targets.CaptureOptions{Display: disp.ID, MaxFPS: max(c.MaxFps, s.srv.cfg.CaptureFPS)}
	if ex := b.HardRules.ExcludeFromCapture; ex != nil {
		opts.ExcludeApps, opts.ExcludeWindows = ex.Apps, ex.Windows
	}
	cctx, cancel := context.WithCancel(s.ctx)
	raw, err := s.srv.tgt.StartCapture(cctx, opts)
	if err != nil {
		cancel()
		s.log.Error("start capture failed", "code", targets.CodeOf(err))
		s.protoError(proto.ProtocolErrorCodeInternal, "target could not start capture", in.Seq)
		s.end(endError) // a session without frames cannot run anything
		return false
	}
	s.mu.Lock()
	s.capOpts, s.capCancel = opts, cancel
	pipe := s.pipe
	s.mu.Unlock()
	s.pipeDone = s.runPipe(cctx, pipe, raw)
	return true
}

func (s *session) pickDisplay(id *string) (proto.Display, bool) {
	ds := s.srv.caps.Displays
	for _, d := range ds {
		if (id != nil && d.ID == *id) || (id == nil && d.Primary) {
			return d, true
		}
	}
	if id == nil {
		return ds[0], true
	}
	return proto.Display{}, false
}

func (s *session) sendFrame(b proto.FrameBody) error {
	if err := s.send(proto.MessageTypeFrame, b); err != nil {
		return err
	}
	s.metrics.FrameSent(time.Now())
	return nil
}

// raise handles instruction and resume (ADR-0002: must raise the revision).
func (s *session) raise(rev int64, resume bool, ref int64) {
	s.mu.Lock()
	ok := s.q.RaiseRevision(rev, resume)
	s.mu.Unlock()
	if !ok {
		s.protoError(proto.ProtocolErrorCodeBadRevision, fmt.Sprintf("revision %d is not above the current one", rev), ref)
		return
	}
	if resume {
		s.showState(resumingLabel)
	}
	s.kick()
}

func (s *session) onCommand(in inbound, now time.Time) {
	var c proto.Command
	if !s.decode(in, &c) {
		return
	}
	args, err := validateCommand(c)
	if err != nil {
		s.protoError(proto.ProtocolErrorCodeBadMessage, err.Error(), in.Seq)
		return
	}
	s.mu.Lock()
	res, _ := s.q.Add(c, args, now) // the entry is only needed by tests
	ending := s.ending
	s.mu.Unlock()
	switch res {
	case queue.Duplicate:
		if !ending {
			s.writeResult(&proto.ResultBody{ID: c.ID, Status: proto.ResultStatusRejected,
				ErrorCode: codePtr(proto.ResultErrorCodeDuplicateID), Detail: strPtr("id already seen in this session")})
		}
		return
	case queue.Mismatch:
		s.protoError(proto.ProtocolErrorCodeBadMessage, "batch and type must match the announced command", in.Seq)
		return
	}
	if c.State == proto.CommandStateReady {
		s.metrics.Ready(now)
	}
	s.kick()
}

// takeover pauses, cancels the running command, releases all input, then
// tells the brain (C-1 rules 4 and 5). Results held back meanwhile go out
// after the takeover message.
func (s *session) takeover(tk targets.Takeover) {
	s.mu.Lock()
	if s.ending {
		s.mu.Unlock()
		return
	}
	s.q.Pause()
	s.marks.clear() // human input: nothing after this is the batch's own
	s.focus.human(time.Now())
	done := make(chan struct{})
	s.tkDone = done
	if s.run != nil {
		s.run.cancel(errTakeover)
	}
	s.mu.Unlock()
	s.srv.releaseAll("takeover")
	s.showState(pausedLabel)
	at := tk.At
	if at.IsZero() {
		at = time.Now()
	}
	kind := tk.Kind
	if !kind.Valid() {
		kind = proto.TakeoverKindMouse
	}
	_ = s.send(proto.MessageTypeTakeover, proto.TakeoverBody{Kind: kind, AtUs: s.us(at)})
	s.metrics.Takeover()
	s.log.Info("takeover", "kind", kind)
	s.mu.Lock()
	if s.tkDone == done {
		s.tkDone = nil
	}
	s.mu.Unlock()
	close(done)
	s.kick()
}

// approve answers one approval.request exactly once (ADR-0002), unless the
// session ends first.
func (s *session) approve(b proto.ApprovalRequestBody) {
	defer s.guard("approval")
	if !s.claimApproval(b.CommandID) {
		return // already being answered: exactly one reply per id
	}
	reply := func(d proto.ApprovalDecision, by proto.ApprovalBy) {
		_ = s.send(proto.MessageTypeApprovalReply, proto.ApprovalReplyBody{CommandID: b.CommandID, Decision: d, By: by})
	}
	if !s.srv.caps.Overlay {
		reply(proto.ApprovalDecisionDeny, proto.ApprovalByUnavailable)
		return
	}
	card := targets.ApprovalCard{CommandID: b.CommandID, Summary: b.Summary,
		Deadline: time.Now().Add(time.Duration(min(max(0, b.TimeoutS), maxApprovalS)) * time.Second),
		Handoff:  b.Class != nil && *b.Class == targets.HandoffClass}
	ctx, cancel := context.WithDeadline(s.ctx, card.Deadline)
	defer cancel()
	if err := s.srv.tgt.Overlay(ctx, targets.OverlayUpdate{Approval: &card}); err != nil {
		s.log.Warn("approval card not shown", "code", targets.CodeOf(err))
		reply(proto.ApprovalDecisionDeny, proto.ApprovalByUnavailable)
		return
	}
	if a, ok := s.srv.tgt.approver(); ok {
		d, err := s.srv.tgt.Approve(ctx, a, card)
		if s.ctx.Err() != nil {
			return
		}
		if err == nil && d.Valid() {
			reply(d, proto.ApprovalByOverlay)
			return
		}
	} else {
		<-ctx.Done()
		if s.ctx.Err() != nil {
			return
		}
	}
	reply(proto.ApprovalDecisionDeny, proto.ApprovalByTimeout)
}

// claimApproval reports whether id is not being answered yet, and marks it.
func (s *session) claimApproval(id string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.approvals[id] {
		return false
	}
	s.approvals[id] = true
	return true
}

// onOverlay maps stroke points to display points and queues the update.
func (s *session) onOverlay(b proto.OverlayBody) {
	if !s.srv.caps.Overlay {
		return // ignored by targets without an overlay (C-1)
	}
	s.mu.Lock()
	pipe := s.pipe
	s.mu.Unlock()
	var info frames.Info
	ok := false
	if pipe != nil {
		if b.FrameID != nil {
			info, ok = pipe.Lookup(*b.FrameID)
		} else {
			info, ok = pipe.Latest()
		}
	}
	upd := targets.OverlayUpdate{Label: b.Label, Clear: b.Clear != nil && *b.Clear}
	for _, st := range b.Strokes {
		if !ok {
			break // no frame to map from: drop the strokes, keep the label
		}
		pts := make([]proto.Point, len(st.Points))
		for i, p := range st.Points {
			pts[i] = info.Mapper.ToPoint(p)
		}
		upd.Strokes = append(upd.Strokes, proto.Stroke{Points: pts, Kind: st.Kind})
	}
	select {
	case s.overlay <- upd:
	default:
		s.log.Warn("overlay update dropped: target too slow")
	}
}

func (s *session) overlayLoop() {
	defer s.guard("overlay")
	for {
		select {
		case <-s.ctx.Done():
			return
		case upd := <-s.overlay:
			ctx, cancel := context.WithTimeout(s.ctx, overlayTimeout)
			if err := s.srv.tgt.Overlay(ctx, upd); err != nil {
				s.log.Warn("overlay update failed", "code", targets.CodeOf(err))
			}
			cancel()
		}
	}
}

func codePtr(c proto.ResultErrorCode) *proto.ResultErrorCode { return &c }
func strPtr(v string) *string                                { return &v }
