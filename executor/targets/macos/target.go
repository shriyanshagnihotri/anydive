// Package macos is the macOS target (A-3.7). It supervises the Swift helper
// anydive-shim (shims/macos), restarts it when it crashes, and maps the C-4
// Target interface onto the C-5 shim protocol (ADR-0006).
//
// Coordinates arrive from the core in display points (D-7); the helper posts
// them as Quartz events. Displays are described in both points and pixels
// (DisplayGeometry) because Retina displays differ.
package macos

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"sync"
	"time"

	"github.com/test-zeus-ai/anydive/executor/internal/proto"
	"github.com/test-zeus-ai/anydive/executor/targets"
)

// Name is the registered target name.
const Name = "macos"

// textChunk is the largest text sent in one input.do (C-2).
const textChunk = 32

// Target implements targets.Target and targets.Approver for a real Mac.
type Target struct {
	cfg helperConfig

	mu       sync.Mutex
	proc     *process
	closed   bool
	restarts int
	started  time.Time
	desc     describeResult
	held     []string // keys the helper holds, from the last result
	pointer  bool     // a pointer command is running (buttons may be down)
	crashed  bool     // the helper died during a pointer command
	capture  *captureState
	display  string // display of the running capture, for overlay and commands

	human chan targets.Takeover

	approvalMu sync.Mutex
	waiters    map[string]chan proto.ApprovalDecision
	decided    map[string]proto.ApprovalDecision
}

var (
	_ targets.Target   = (*Target)(nil)
	_ targets.Approver = (*Target)(nil)
)

// New starts the helper and checks that it answers describe.
func New(ctx context.Context, cfg helperConfig) (*Target, error) {
	t := &Target{
		cfg:     cfg,
		human:   make(chan targets.Takeover, 16),
		waiters: map[string]chan proto.ApprovalDecision{},
		decided: map[string]proto.ApprovalDecision{},
	}
	if _, err := t.Describe(ctx); err != nil {
		t.Close()
		return nil, err
	}
	return t, nil
}

// Describe reports displays in pixels with their scale, and what the helper supports.
func (t *Target) Describe(ctx context.Context) (targets.Capabilities, error) {
	var d describeResult
	if err := t.call(ctx, "describe", struct{}{}, &d); err != nil {
		return targets.Capabilities{}, err
	}
	t.mu.Lock()
	t.desc = d
	t.mu.Unlock()
	caps := targets.Capabilities{
		Target:       Name,
		Commands:     append(append([]proto.CommandType{}, d.Commands...), proto.CommandTypeInspect, proto.CommandTypeWait, proto.CommandTypeStop),
		InspectKinds: d.InspectKinds,
		Overlay:      true,
		HumanInput:   true,
	}
	for _, g := range d.Displays {
		caps.Displays = append(caps.Displays, proto.Display{
			ID: g.ID, Width: g.WidthPixels, Height: g.HeightPixels, Scale: g.Scale, Primary: g.Primary,
		})
	}
	return caps, nil
}

// Geometry returns every display in points and pixels, from the last Describe.
func (t *Target) Geometry() []DisplayGeometry {
	t.mu.Lock()
	defer t.mu.Unlock()
	return append([]DisplayGeometry(nil), t.desc.Displays...)
}

// Permissions returns the helper's permission state from the last Describe.
func (t *Target) Permissions() Permissions {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.desc.Permissions
}

// Do performs one command. Text is sent in chunks of at most 32 characters and
// the context is checked between chunks. Cancelling ctx aborts the helper's
// input between events.
func (t *Target) Do(ctx context.Context, cmd targets.Command) (targets.Outcome, error) {
	switch cmd.Type {
	case proto.CommandTypeWait:
		if a, ok := cmd.Args.(*proto.WaitArgs); ok {
			select {
			case <-time.After(time.Duration(a.Ms) * time.Millisecond):
			case <-ctx.Done():
				return targets.Outcome{}, ctx.Err()
			}
		}
		return t.outcome(), nil
	case proto.CommandTypeStop:
		return t.outcome(), nil
	case proto.CommandTypeInspect:
		return targets.Outcome{}, &targets.Error{Code: proto.ResultErrorCodeUnsupported, Detail: "inspect goes through Inspect"}
	case proto.CommandTypeText:
		a, ok := cmd.Args.(*proto.TextArgs)
		if !ok {
			return targets.Outcome{}, badArgs(cmd)
		}
		var out targets.Outcome
		for _, chunk := range chunkText(a.Text, textChunk) {
			if err := ctx.Err(); err != nil {
				return out, err
			}
			var err error
			if out, err = t.input(ctx, cmd, &proto.TextArgs{Text: chunk}); err != nil {
				return out, err
			}
		}
		return out, nil
	}
	return t.input(ctx, cmd, cmd.Args)
}

func (t *Target) input(ctx context.Context, cmd targets.Command, args any) (targets.Outcome, error) {
	raw, err := json.Marshal(args)
	if err != nil {
		return targets.Outcome{}, badArgs(cmd)
	}
	pointer := isPointer(cmd.Type)
	t.mu.Lock()
	t.pointer = pointer
	display := cmd.Display
	if display == "" {
		display = t.display
	}
	t.mu.Unlock()
	defer func() {
		t.mu.Lock()
		t.pointer = false
		t.mu.Unlock()
	}()
	var res inputResult
	err = t.callCancel(ctx, "input.do", inputParams{
		ID: cmd.ID, Display: display, Type: cmd.Type, Args: raw, Interactive: cmd.Interactive,
	}, &res)
	if err != nil {
		return t.outcome(), err
	}
	t.mu.Lock()
	t.held = append([]string{}, res.HeldKeys...)
	t.mu.Unlock()
	return targets.Outcome{Detail: res.Detail, HeldKeys: append([]string{}, res.HeldKeys...)}, nil
}

func (t *Target) outcome() targets.Outcome {
	t.mu.Lock()
	defer t.mu.Unlock()
	return targets.Outcome{HeldKeys: append([]string{}, t.held...)}
}

// Inspect reads the accessibility tree, visible text or a still image.
func (t *Target) Inspect(ctx context.Context, req targets.InspectRequest) (targets.Readback, error) {
	p := inspectParams{ID: req.ID, Kind: req.Kind, Display: req.Display, Query: req.Query, MaxNodes: req.MaxNodes}
	if p.Display == "" {
		t.mu.Lock()
		p.Display = t.display
		t.mu.Unlock()
	}
	if r := req.Region; r != nil {
		p.Region = &rect{X: float64(r.X), Y: float64(r.Y), Width: float64(r.Width), Height: float64(r.Height)}
	}
	var res inspectResult
	if err := t.call(ctx, "inspect", p, &res); err != nil {
		return targets.Readback{}, err
	}
	var payload any
	switch res.Kind {
	case proto.InspectKindAccessibility, proto.InspectKindDom:
		payload = &proto.TreePayload{}
	case proto.InspectKindText:
		payload = &proto.TextPayload{}
	case proto.InspectKindStill:
		payload = &proto.StillPayload{}
	default:
		return targets.Readback{}, &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: "unknown readback kind " + string(res.Kind)}
	}
	if err := json.Unmarshal(res.Payload, payload); err != nil {
		return targets.Readback{}, fmt.Errorf("decode readback: %w", err)
	}
	return targets.Readback{Kind: res.Kind, Payload: payload, Truncated: res.Truncated}, nil
}

// HumanInput reports human mouse and keyboard input and the stop key. The
// helper ignores its own tagged events, so synthetic input never appears here.
func (t *Target) HumanInput() <-chan targets.Takeover { return t.human }

// Overlay updates the label, strokes and approval card.
func (t *Target) Overlay(ctx context.Context, upd targets.OverlayUpdate) error {
	t.mu.Lock()
	display := t.display
	t.mu.Unlock()
	return t.call(ctx, "overlay.update", overlayFor(display, upd), nil)
}

// overlayFor maps a core overlay update to C-5 overlay.update params.
func overlayFor(display string, upd targets.OverlayUpdate) overlayParams {
	p := overlayParams{Display: display, Label: upd.Label, Clear: upd.Clear}
	for _, s := range upd.Strokes {
		os := overlayStroke{Kind: s.Kind}
		for _, pt := range s.Points {
			os.Points = append(os.Points, overlayPoint{X: float64(pt.X), Y: float64(pt.Y)})
		}
		p.Strokes = append(p.Strokes, os)
	}
	if c := upd.Approval; c != nil {
		p.Approval = &approvalCard{CommandID: c.CommandID, Summary: c.Summary, TimeoutMs: max(time.Until(c.Deadline).Milliseconds(), 0)}
		if c.Handoff {
			p.Approval.Kind = "handoff"
		}
	}
	if a := upd.Action; a != nil {
		oa := &overlayAction{Kind: string(a.Kind), Button: string(a.Button), Count: a.Count, Dx: a.Dx, Dy: a.Dy, Caption: a.Caption}
		for _, pt := range a.Points {
			oa.Points = append(oa.Points, overlayPoint{X: float64(pt.X), Y: float64(pt.Y)})
		}
		p.Action = oa
	}
	return p
}

// Approve waits for the human's answer to the card shown through Overlay. The
// card's own countdown answers deny by timeout; if ctx ends first the card is
// removed and the result is deny with ctx's error.
func (t *Target) Approve(ctx context.Context, card targets.ApprovalCard) (proto.ApprovalDecision, error) {
	t.approvalMu.Lock()
	if d, ok := t.decided[card.CommandID]; ok {
		delete(t.decided, card.CommandID)
		t.approvalMu.Unlock()
		return d, nil
	}
	ch := make(chan proto.ApprovalDecision, 1)
	t.waiters[card.CommandID] = ch
	t.approvalMu.Unlock()
	select {
	case d := <-ch:
		return d, nil
	case <-ctx.Done():
		t.approvalMu.Lock()
		delete(t.waiters, card.CommandID)
		t.approvalMu.Unlock()
		cctx, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		_ = t.call(cctx, "overlay.update", overlayParams{CancelApproval: card.CommandID}, nil)
		return proto.ApprovalDecisionDeny, ctx.Err()
	}
}

// ReleaseAll releases every key and button, including keys the previous
// helper held if it crashed. It restarts the helper if needed.
func (t *Target) ReleaseAll(ctx context.Context) error {
	t.mu.Lock()
	keys := t.releaseKeysLocked(t.pointer)
	t.mu.Unlock()
	var res releaseAllResult
	err := t.call(ctx, "release_all", releaseAllParams{Keys: keys}, &res)
	if isGone(err) {
		err = t.call(ctx, "release_all", releaseAllParams{Keys: keys}, &res)
	}
	if err != nil {
		return fmt.Errorf("release all: %w", err)
	}
	t.mu.Lock()
	t.held = nil
	t.mu.Unlock()
	return nil
}

// releaseKeysLocked lists what to release: held keys, and every mouse button
// when buttons may be down (withPointer, or the helper died mid-pointer).
func (t *Target) releaseKeysLocked(withPointer bool) []string {
	keys := append([]string{}, t.held...)
	if withPointer || t.crashed {
		keys = append(keys, "mouse_left", "mouse_right", "mouse_middle")
	}
	return keys
}

// Close stops capture and the helper. The helper releases all input as it exits.
func (t *Target) Close() error {
	t.mu.Lock()
	t.closed = true
	p := t.proc
	if t.capture != nil {
		t.capture.cancel()
	}
	t.mu.Unlock()
	if p != nil {
		p.stop(2 * time.Second)
	}
	return nil
}

// call runs one request, starting or restarting the helper when needed.
func (t *Target) call(ctx context.Context, method string, params, result any) error {
	p, err := t.ensure()
	if err != nil {
		return err
	}
	return p.call(ctx, method, params, result, nil)
}

// callCancel is call for input.do: when ctx ends the helper is told to abort.
func (t *Target) callCancel(ctx context.Context, method string, params, result any) error {
	p, err := t.ensure()
	if err != nil {
		return err
	}
	return p.call(ctx, method, params, result, func(id int64) {
		_, _, _ = p.send("cancel", cancelParams{Request: id})
	})
}

// ensure returns the running helper, starting one if there is none. After a
// crash it releases what the old helper held and resumes capture.
func (t *Target) ensure() (*process, error) {
	t.mu.Lock()
	if t.closed {
		t.mu.Unlock()
		return nil, &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: "macos target closed"}
	}
	if t.proc != nil && t.proc.alive() {
		p := t.proc
		t.mu.Unlock()
		return p, nil
	}
	restart := t.proc != nil
	p, err := startProcess(t.cfg, t.notify)
	if err != nil {
		t.mu.Unlock()
		return nil, &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: err.Error()}
	}
	t.proc = p
	t.started = time.Now()
	keys := t.releaseKeysLocked(false)
	var resume *captureStartParams
	if c := t.capture; c != nil && c.ctx.Err() == nil {
		params := c.params
		resume = &params
	}
	t.mu.Unlock()
	go t.watch(p)
	if restart {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		if err := p.call(ctx, "release_all", releaseAllParams{Keys: keys}, nil, nil); err == nil {
			t.mu.Lock()
			t.held = nil
			t.crashed = false
			t.mu.Unlock()
		}
		if resume != nil {
			// The binary may have been replaced: ask again what it can send.
			var d describeResult
			if err := p.call(ctx, "describe", struct{}{}, &d, nil); err == nil {
				resume.Format = frameFormat(d.FrameFormats)
			}
			if err := p.call(ctx, "capture.start", resume, nil, nil); err != nil {
				log.Printf("macos: resuming capture after restart: %v", err)
			}
		}
	}
	return p, nil
}

// watch restarts the helper with backoff when it exits on its own.
func (t *Target) watch(p *process) {
	<-p.done
	t.mu.Lock()
	if t.closed || t.proc != p {
		t.mu.Unlock()
		return
	}
	if time.Since(t.started) > 30*time.Second {
		t.restarts = 0
	}
	t.restarts++
	t.crashed = t.pointer
	delay := min(100*time.Millisecond<<min(t.restarts, 6), 5*time.Second)
	if t.capture != nil {
		t.capture.setHealthy(false)
	}
	t.mu.Unlock()
	log.Printf("macos: shim helper exited; restarting in %v", delay)
	time.Sleep(delay)
	if _, err := t.ensure(); err != nil {
		log.Printf("macos: restarting shim helper: %v", err)
	}
}

// notify handles notifications on the helper's reader goroutine. It never blocks.
func (t *Target) notify(m notification) {
	switch m.method {
	case "frame":
		t.mu.Lock()
		c := t.capture
		t.mu.Unlock()
		if c != nil {
			c.offer(m)
		}
	case "takeover":
		var n takeoverNotice
		if json.Unmarshal(m.params, &n) == nil {
			t.report(n.Kind)
		}
	case "stop_key":
		t.report(proto.TakeoverKindStopKey)
	case "approval":
		var n approvalNotice
		if json.Unmarshal(m.params, &n) != nil {
			return
		}
		t.approvalMu.Lock()
		if ch, ok := t.waiters[n.CommandID]; ok {
			delete(t.waiters, n.CommandID)
			ch <- n.Decision
		} else {
			t.decided[n.CommandID] = n.Decision
		}
		t.approvalMu.Unlock()
	case "capture_error":
		var n codeNotice
		_ = json.Unmarshal(m.params, &n)
		log.Printf("macos: capture stopped: %s: %s", n.Code, n.Detail)
		t.mu.Lock()
		if t.capture != nil {
			t.capture.setHealthy(false)
		}
		t.mu.Unlock()
	case "log":
		var n logNotice
		if json.Unmarshal(m.params, &n) == nil {
			log.Printf("macos shim %s: %s", n.Level, n.Message)
		}
	}
}

func (t *Target) report(kind proto.TakeoverKind) {
	// The helper released every key and button before it reported (ADR-0006).
	t.mu.Lock()
	t.held = nil
	t.mu.Unlock()
	select {
	case t.human <- targets.Takeover{Kind: kind, At: time.Now()}:
	default: // the core is already paused; a full channel loses nothing new
	}
}

func isPointer(c proto.CommandType) bool {
	return c == proto.CommandTypeClick || c == proto.CommandTypeDrag || c == proto.CommandTypeMove || c == proto.CommandTypeScroll
}

func badArgs(cmd targets.Command) error {
	return &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: fmt.Sprintf("bad args for %s", cmd.Type)}
}

// chunkText splits s into pieces of at most n characters (runes).
func chunkText(s string, n int) []string {
	runes := []rune(s)
	if len(runes) == 0 {
		return []string{""}
	}
	var out []string
	for len(runes) > 0 {
		k := min(n, len(runes))
		out = append(out, string(runes[:k]))
		runes = runes[k:]
	}
	return out
}

var errNoShim = errors.New("anydive-shim not found: build it with `make build` or set ANYDIVE_SHIM")
