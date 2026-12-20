package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"sync"
	"time"

	"github.com/gorilla/websocket"

	"github.com/shriyanshagnihotri/anydive/mocks/executor/internal/proto"
)

var supportedVersions = []string{"0.1"}

// Causes for cancelling a running command.
var (
	errTakeover   = errors.New("takeover")
	errSuperseded = errors.New("superseded")
	errClosed     = errors.New("session closed")
)

// entry is one queued command id (C-1 rules 1 and 2: first-seen order).
type entry struct {
	cmd       proto.Command
	args      any
	firstSeen time.Time
	readyAt   time.Time
	deadline  time.Time
}

func (e *entry) state() proto.CommandState { return e.cmd.State }

// frameRec remembers a sent frame for freshness checks.
type frameRec struct {
	changes int // device changes included when captured
	width   int64
	height  int64
	scale   float64 // frame pixels per display pixel
}

// session is one brain connection.
type session struct {
	srv   *server
	conn  *websocket.Conn
	id    string
	start time.Time

	wmu sync.Mutex
	seq int64

	mu       sync.Mutex
	ready    bool
	closed   bool
	capture  proto.CaptureOptions
	rules    proto.HardRules
	revision int64
	paused   bool
	brainSeq int64
	queue    []*entry
	byID     map[string]*entry
	halted   map[string]bool
	// batchStart is the device change count when each batch's first command
	// started (RFC 0010); later changes are the batch's own.
	batchStart   map[string]int
	runningCause context.CancelCauseFunc
	runningID    string
	frames       map[string]frameRec
	frameOrder   []string
	wake         chan struct{}
	done         chan struct{}
}

func newSession(srv *server, conn *websocket.Conn, id string) *session {
	return &session{srv: srv, conn: conn, id: id, start: time.Now(), byID: map[string]*entry{},
		halted: map[string]bool{}, frames: map[string]frameRec{}, wake: make(chan struct{}, 1),
		done: make(chan struct{})}
}

func (s *session) us(t time.Time) int64 { return t.Sub(s.start).Microseconds() }

func (s *session) breaks(rule string) bool { return s.srv.breaks[rule] }

func envelope(t proto.MessageType, session string, seq, ts int64, body any) proto.Envelope {
	raw, err := json.Marshal(body)
	if err != nil {
		panic(err) // generated types always marshal
	}
	return proto.Envelope{V: 0, Type: t, Session: session, Seq: seq, TsUs: ts, Body: raw}
}

// send writes one message; it returns false once the connection is gone.
func (s *session) send(t proto.MessageType, body any) bool {
	s.wmu.Lock()
	defer s.wmu.Unlock()
	s.seq++
	if s.breaks("bad_seq") && s.seq == 3 {
		s.seq++
	}
	env := envelope(t, s.id, s.seq, s.us(time.Now()), body)
	return s.conn.WriteJSON(env) == nil
}

func (s *session) protoError(code proto.ProtocolErrorCode, detail string, ref int64) {
	body := proto.ErrorBody{Code: code, Detail: detail}
	if ref > 0 {
		body.RefSeq = &ref
	}
	s.send(proto.MessageTypeError, body)
}

func (s *session) kick() {
	select {
	case s.wake <- struct{}{}:
	default:
	}
}

// serve runs the session until the connection ends.
func (s *session) serve() {
	sc := s.srv.script
	if !s.breaks("no_hello") {
		hello := proto.HelloBody{
			ProtocolVersions: supportedVersions,
			ExecutorVersion:  "mock-" + proto.SchemaVersion,
			Target:           "mock",
			Displays:         []proto.Display{sc.display},
			Capabilities: proto.Capabilities{InspectKinds: sc.inspectKinds,
				ImageFormats: []proto.ImageFormat{proto.ImageFormatPng, proto.ImageFormatJpeg},
				Overlay:      sc.overlay, HumanInput: sc.humanInput},
			Commands: sc.commands,
			Limits: proto.Limits{FreshnessMs: s.srv.freshness.Milliseconds(), MaxWaitMs: 10000,
				TextChunkChars: 32, DefaultDeadlineMs: 30000},
		}
		s.send(proto.MessageTypeHello, hello)
	}
	go s.worker()
	for {
		_, data, err := s.conn.ReadMessage()
		if err != nil {
			break
		}
		if !s.receive(data) {
			break
		}
	}
	s.end()
}

// end releases input and stops the worker (C-1 rule 5).
func (s *session) end() {
	s.mu.Lock()
	if s.closed {
		s.mu.Unlock()
		return
	}
	s.closed = true
	if s.runningCause != nil {
		s.runningCause(errClosed)
	}
	s.mu.Unlock()
	if !s.breaks("no_release") {
		s.srv.dev.releaseAll()
	}
	close(s.done)
	s.kick()
	_ = s.conn.Close()
}

type inbound struct {
	V    *int64          `json:"v"`
	Type string          `json:"type"`
	Seq  int64           `json:"seq"`
	Body json.RawMessage `json:"body"`
}

// receive handles one message; false ends the session.
func (s *session) receive(data []byte) bool {
	var in inbound
	if err := json.Unmarshal(data, &in); err != nil || in.Type == "" || len(in.Body) == 0 {
		s.protoError(proto.ProtocolErrorCodeBadMessage, "not a C-1 envelope", 0)
		return true
	}
	if in.V == nil || *in.V != 0 {
		s.protoError(proto.ProtocolErrorCodeVersionUnsupported, "envelope v must be 0", in.Seq)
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
		if s.breaks("drop_unknown") {
			return false
		}
		s.protoError(proto.ProtocolErrorCodeUnknownType, fmt.Sprintf("unknown message type %q", in.Type), in.Seq)
		return true
	}
	if !ready && t != proto.MessageTypeReady && t != proto.MessageTypeStop && !s.breaks("not_ready_ignored") {
		s.protoError(proto.ProtocolErrorCodeNotReady, "send ready first", in.Seq)
		return true
	}
	switch t {
	case proto.MessageTypeReady:
		return s.onReady(in)
	case proto.MessageTypeInstruction:
		var b proto.InstructionBody
		if s.decode(in, &b) {
			s.raiseRevision(b.Revision, in.Seq, false)
		}
	case proto.MessageTypeResume:
		var b proto.ResumeBody
		if s.decode(in, &b) {
			s.raiseRevision(b.Revision, in.Seq, true)
		}
	case proto.MessageTypeCommand:
		s.onCommand(in)
	case proto.MessageTypeApprovalRequest:
		var b proto.ApprovalRequestBody
		if s.decode(in, &b) {
			go s.approve(b)
		}
	case proto.MessageTypeOverlay:
	case proto.MessageTypeStop:
		if !s.breaks("no_release") {
			s.srv.dev.releaseAll()
		}
		if !s.breaks("no_stop_ack") {
			s.send(proto.MessageTypeStop, proto.StopBody{Reason: proto.StopReasonAck})
			s.wmu.Lock()
			_ = s.conn.WriteMessage(websocket.CloseMessage,
				websocket.FormatCloseMessage(websocket.CloseNormalClosure, "stop"))
			s.wmu.Unlock()
		}
		return false
	default:
		s.protoError(proto.ProtocolErrorCodeBadMessage, fmt.Sprintf("%s is executor to brain", t), in.Seq)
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

func (s *session) onReady(in inbound) bool {
	var b proto.ReadyBody
	if !s.decode(in, &b) {
		return true
	}
	if !slices.Contains(supportedVersions, b.Version) {
		s.protoError(proto.ProtocolErrorCodeVersionUnsupported, "version "+b.Version+" not spoken", in.Seq)
		return false
	}
	if b.Capture.MaxFps <= 0 || b.Capture.MaxWidth <= 0 {
		s.protoError(proto.ProtocolErrorCodeBadMessage, "capture needs max_fps and max_width", in.Seq)
		return true
	}
	s.mu.Lock()
	if s.ready {
		s.mu.Unlock()
		s.protoError(proto.ProtocolErrorCodeBadMessage, "ready sent twice", in.Seq)
		return true
	}
	s.ready, s.capture, s.rules = true, b.Capture, b.HardRules
	s.mu.Unlock()
	go s.frameLoop()
	s.startTimedTriggers()
	return true
}

// raiseRevision handles instruction and resume.
func (s *session) raiseRevision(rev, ref int64, resume bool) {
	s.mu.Lock()
	ok := rev > s.revision
	if ok {
		s.revision = rev
		if resume {
			s.paused = false
		}
	}
	s.mu.Unlock()
	if !ok {
		s.protoError(proto.ProtocolErrorCodeBadRevision, fmt.Sprintf("revision %d is not above the current one", rev), ref)
	}
	s.kick()
}

func validCommand(c proto.Command) error {
	switch {
	case c.ID == "" || c.Batch == "" || c.Type == "":
		return errors.New("command needs id, batch and type")
	case !c.State.Valid():
		return fmt.Errorf("bad state %q", c.State)
	case c.State == proto.CommandStateReady && len(c.Args) == 0:
		return errors.New("a ready command needs args")
	case c.DeadlineMs != nil && (*c.DeadlineMs < 1 || *c.DeadlineMs > 120000):
		return errors.New("deadline_ms out of range")
	}
	return nil
}

func (s *session) onCommand(in inbound) {
	var c proto.Command
	if !s.decode(in, &c) {
		return
	}
	if err := validCommand(c); err != nil {
		s.protoError(proto.ProtocolErrorCodeBadMessage, err.Error(), in.Seq)
		return
	}
	var args any
	if c.State == proto.CommandStateReady && c.Type.Valid() {
		a, err := c.DecodeArgs()
		if err != nil {
			s.protoError(proto.ProtocolErrorCodeBadMessage, "args: "+err.Error(), in.Seq)
			return
		}
		args = a
	}
	now := time.Now()
	s.mu.Lock()
	if c.Revision > s.revision {
		s.revision = c.Revision
	}
	old := s.byID[c.ID]
	switch {
	case old == nil || s.breaks("no_duplicate") && old.state() != proto.CommandStateAnnounced:
		deadline := int64(30000)
		if c.DeadlineMs != nil {
			deadline = *c.DeadlineMs
		}
		e := &entry{cmd: c, args: args, firstSeen: now, deadline: now.Add(time.Duration(deadline) * time.Millisecond)}
		if c.State != proto.CommandStateAnnounced {
			e.readyAt = now
		}
		s.byID[c.ID] = e
		s.queue = append(s.queue, e)
	case old.state() == proto.CommandStateAnnounced && c.State != proto.CommandStateAnnounced && s.inQueue(old):
		old.cmd, old.args, old.readyAt = c, args, now
		if c.DeadlineMs != nil {
			old.deadline = old.firstSeen.Add(time.Duration(*c.DeadlineMs) * time.Millisecond)
		}
	default:
		s.mu.Unlock()
		s.result(&proto.ResultBody{ID: c.ID, Status: proto.ResultStatusRejected,
			ErrorCode: code(proto.ResultErrorCodeDuplicateID), Detail: str("id already seen in this session")})
		return
	}
	s.mu.Unlock()
	s.kick()
}

func (s *session) inQueue(e *entry) bool { return slices.Contains(s.queue, e) }

// result sends a result with the device's held keys.
func (s *session) result(r *proto.ResultBody) {
	r.HeldModifiers = s.srv.dev.heldKeys()
	s.send(proto.MessageTypeResult, r)
	if s.breaks("double_result") {
		s.send(proto.MessageTypeResult, r)
	}
}

// takeover pauses, releases all input, then tells the brain (C-1 rule 4, 5).
func (s *session) takeover(kind proto.TakeoverKind) {
	s.mu.Lock()
	if !s.breaks("ignore_takeover") {
		s.paused = true
		s.batchStart = nil // nothing after human input is the batch's own
		if s.runningCause != nil {
			s.runningCause(errTakeover)
		}
	}
	s.mu.Unlock()
	if !s.breaks("no_release") {
		s.srv.dev.releaseAll()
	}
	s.send(proto.MessageTypeTakeover, proto.TakeoverBody{Kind: kind, AtUs: s.us(time.Now())})
	s.kick()
}

func (s *session) approve(b proto.ApprovalRequestBody) {
	sc := s.srv.script
	reply := proto.ApprovalReplyBody{CommandID: b.CommandID, Decision: proto.ApprovalDecisionDeny,
		By: proto.ApprovalByUnavailable}
	if sc.overlay {
		wait := sc.approvalWait
		reply.By = proto.ApprovalByOverlay
		switch sc.approval {
		case proto.ApprovalBehaviorAllow:
			reply.Decision = proto.ApprovalDecisionAllow
		case proto.ApprovalBehaviorTimeout:
			wait, reply.By = time.Duration(b.TimeoutS)*time.Second, proto.ApprovalByTimeout
		}
		select {
		case <-time.After(wait):
		case <-s.done:
			return
		}
	}
	s.send(proto.MessageTypeApprovalReply, reply)
}

// apply runs scripted actions that act on the session or device.
func (s *session) apply(actions []proto.Action) (delay time.Duration, fail *proto.Action) {
	for i := range actions {
		a := actions[i]
		switch a.Op {
		case proto.ActionOpChange:
			if a.Region != nil {
				s.srv.dev.change(*a.Region)
			}
		case proto.ActionOpTakeover:
			kind := proto.TakeoverKindMouse
			if a.Kind != nil {
				kind = *a.Kind
			}
			s.takeover(kind)
		case proto.ActionOpDisconnect:
			_ = s.conn.UnderlyingConn().Close()
		case proto.ActionOpStallCapture:
			s.srv.dev.setStalled(true)
		case proto.ActionOpResumeCapture:
			s.srv.dev.setStalled(false)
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

func (s *session) startTimedTriggers() {
	sc := s.srv.script
	for _, i := range sc.timedTriggers() {
		go func(i int) {
			select {
			case <-time.After(sc.afterMs(i)):
				s.apply(sc.fire(i))
			case <-s.done:
			}
		}(i)
	}
}

func code(c proto.ResultErrorCode) *proto.ResultErrorCode { return &c }
func str(v string) *string                                { return &v }
