// Package session is the executor core (A-2.1 to A-2.7): the C-1 WebSocket
// server, one session per brain, the command queue worker with freshness and
// revision checks, takeover handling, coordinate mapping and timing. A target
// (C-4) does capture, input and readback; this package decides nothing about
// what to do (D-6).
package session

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"runtime/debug"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/gorilla/websocket"

	"github.com/shriyanshagnihotri/anydive/executor/internal/frames"
	"github.com/shriyanshagnihotri/anydive/executor/internal/metrics"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// Paths served by the executor.
const (
	SessionPath = "/v0/session"
	MetricsPath = "/v0/metrics"
)

// ProtocolVersions are the versions this executor speaks (hello).
var ProtocolVersions = []string{"0.1"}

// releaseTimeout bounds every ReleaseAll call.
const releaseTimeout = 3 * time.Second

// Config holds the executor settings that are not per session.
type Config struct {
	// Token, when set, is the bearer token a brain must present.
	Token string
	// RequireToken makes the token mandatory; the cmd sets it for
	// non-loopback listeners (C-1: remote needs TLS and a token).
	RequireToken bool
	// AllowedOrigins lists browser origins allowed to connect. Requests with
	// any other Origin header are refused (no cross-site WebSocket use).
	AllowedOrigins []string
	// FreshnessMs is the freshness window (default 1500).
	FreshnessMs int64
	// DefaultDeadlineMs applies to commands without deadline_ms (default 30000).
	DefaultDeadlineMs int64
	// CaptureFPS is the lowest capture rate asked of the target, for change
	// tracking between sent frames (default 10).
	CaptureFPS float64
	// ExecutorVersion goes into hello.
	ExecutorVersion string
	// Log receives diagnostics. Never command text or readback content.
	Log *slog.Logger
}

func (c *Config) defaults() {
	if c.FreshnessMs <= 0 {
		c.FreshnessMs = 1500
	}
	if c.DefaultDeadlineMs <= 0 {
		c.DefaultDeadlineMs = 30000
	}
	if c.CaptureFPS <= 0 {
		c.CaptureFPS = 10
	}
	if c.ExecutorVersion == "" {
		c.ExecutorVersion = "0.0.0-dev"
	}
	if c.Log == nil {
		c.Log = slog.New(slog.DiscardHandler)
	}
}

// Server owns the target and the single session slot (C-1: one brain).
type Server struct {
	cfg      Config
	tgt      *guarded
	caps     targets.Capabilities
	commands []proto.CommandType
	log      *slog.Logger
	upgrader websocket.Upgrader

	heldMu sync.Mutex
	held   []string

	mu      sync.Mutex
	current *session
	count   int
	last    *sessionSummary
	closing bool
}

type sessionSummary struct {
	Session string          `json:"session"`
	Live    bool            `json:"live"`
	Metrics metrics.Summary `json:"metrics"`
}

// NewServer describes the target and prepares the server. The target stays
// owned by the caller, who closes it after Shutdown.
func NewServer(ctx context.Context, tgt targets.Target, cfg Config) (*Server, error) {
	cfg.defaults()
	g := &guarded{t: tgt, log: cfg.Log}
	caps, err := g.Describe(ctx)
	if err != nil {
		return nil, fmt.Errorf("describe target: %w", err)
	}
	if len(caps.Displays) == 0 {
		return nil, errors.New("target reports no display")
	}
	cmds := slices.Clone(caps.Commands)
	for _, own := range []proto.CommandType{proto.CommandTypeWait, proto.CommandTypeStop} {
		if !slices.Contains(cmds, own) {
			cmds = append(cmds, own) // performed by the core itself
		}
	}
	s := &Server{cfg: cfg, tgt: g, caps: caps, commands: cmds, log: cfg.Log, held: []string{}}
	s.upgrader = websocket.Upgrader{
		CheckOrigin:     func(*http.Request) bool { return true }, // checked in allowed()
		ReadBufferSize:  4096,
		WriteBufferSize: 64 << 10,
	}
	return s, nil
}

// Handler serves the session and metrics endpoints.
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc(SessionPath, s.handleSession)
	mux.HandleFunc(MetricsPath, s.handleMetrics)
	return mux
}

// Run watches the target's human input and scripted disconnects until ctx
// ends, then shuts down: the current session is stopped and all input is
// released.
func (s *Server) Run(ctx context.Context) {
	defer s.recoverLoop("run")
	if ch := s.tgt.t.HumanInput(); ch != nil {
		go s.humanLoop(ctx, ch)
	}
	if d, ok := s.tgt.t.(targets.ConnectionDropper); ok {
		go s.dropLoop(ctx, d.DropConnection())
	}
	<-ctx.Done()
	s.Shutdown()
}

// Shutdown stops the current session with reason shutdown and releases all
// input. New connections are refused afterwards.
func (s *Server) Shutdown() {
	s.mu.Lock()
	s.closing = true
	cur := s.current
	s.mu.Unlock()
	if cur != nil {
		cur.end(endShutdown)
	}
	s.releaseAll("shutdown")
}

// recoverLoop keeps a server goroutine's panic from leaving input held.
func (s *Server) recoverLoop(where string) {
	if r := recover(); r != nil {
		s.log.Error("executor panic", "where", where, "panic_type", fmt.Sprintf("%T", r), "stack", string(debug.Stack()))
		s.releaseAll("panic in " + where)
	}
}

func (s *Server) humanLoop(ctx context.Context, ch <-chan targets.Takeover) {
	defer s.recoverLoop("human input")
	for {
		select {
		case <-ctx.Done():
			return
		case tk, ok := <-ch:
			if !ok {
				return
			}
			if cur := s.session(); cur != nil {
				cur.takeover(tk)
			} else {
				s.releaseAll("human input with no session")
			}
		}
	}
}

func (s *Server) dropLoop(ctx context.Context, ch <-chan struct{}) {
	defer s.recoverLoop("drop")
	for {
		select {
		case <-ctx.Done():
			return
		case _, ok := <-ch:
			if !ok {
				return
			}
			if cur := s.session(); cur != nil {
				cur.end(endDropped)
			}
		}
	}
}

func (s *Server) session() *session {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.current
}

// detach frees the session slot and keeps its metrics.
func (s *Server) detach(sess *session) {
	sum := &sessionSummary{Session: sess.id, Metrics: sess.metrics.Snapshot()}
	s.mu.Lock()
	if s.current == sess {
		s.current = nil
	}
	s.last = sum
	s.mu.Unlock()
	if b, err := json.Marshal(sum.Metrics); err == nil {
		s.log.Info("session ended", "session", sess.id, "metrics", string(b))
	}
}

// releaseAll releases every held key and button on the target with a fresh
// context, so it works after cancellation, and records the result. A failed
// release is retried; if every attempt fails the held set is kept (results
// then still report the keys as held) and the failure is logged loudly.
func (s *Server) releaseAll(why string) {
	var err error
	for i, pause := range releaseBackoff {
		time.Sleep(pause)
		ctx, cancel := context.WithTimeout(context.Background(), releaseTimeout)
		err = s.tgt.ReleaseAll(ctx)
		cancel()
		if err == nil {
			s.setHeld([]string{})
			return
		}
		s.log.Warn("release all failed", "why", why, "attempt", i+1, "code", targets.CodeOf(err))
	}
	s.log.Error("RELEASE ALL FAILED: input may still be held", "why", why, "code", targets.CodeOf(err))
}

// releaseBackoff is the pause before each ReleaseAll attempt.
var releaseBackoff = []time.Duration{0, 50 * time.Millisecond, 250 * time.Millisecond}

// heldKeys is what the executor holds down now (result.held_modifiers).
func (s *Server) heldKeys() []string {
	s.heldMu.Lock()
	defer s.heldMu.Unlock()
	return slices.Clone(s.held)
}

func (s *Server) setHeld(keys []string) {
	k := slices.Clone(keys)
	slices.Sort(k)
	k = slices.Compact(k)
	if k == nil {
		k = []string{}
	}
	s.heldMu.Lock()
	s.held = k
	s.heldMu.Unlock()
}

// track updates the held set from a hold or release the target performed
// without reporting HeldKeys.
func (s *Server) track(args any) {
	s.heldMu.Lock()
	defer s.heldMu.Unlock()
	switch a := args.(type) {
	case *proto.HoldArgs:
		if !slices.Contains(s.held, a.Key) {
			s.held = append(s.held, a.Key)
			slices.Sort(s.held)
		}
	case *proto.ReleaseArgs:
		s.held = slices.DeleteFunc(s.held, func(k string) bool { return k == a.Key })
	}
}

// allowed applies the origin and token rules: originOK is false for a
// browser Origin not in AllowedOrigins, tokenOK false for a missing or wrong
// bearer token when one is configured.
func (s *Server) allowed(r *http.Request) (originOK, tokenOK bool) {
	o := r.Header.Get("Origin")
	originOK = o == "" || slices.Contains(s.cfg.AllowedOrigins, o)
	tokenOK = true
	if s.cfg.RequireToken || s.cfg.Token != "" {
		got, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		tokenOK = ok && s.cfg.Token != "" && tokenEqual(got, s.cfg.Token)
	}
	return originOK, tokenOK
}

func tokenEqual(a, b string) bool {
	ha, hb := sha256.Sum256([]byte(a)), sha256.Sum256([]byte(b))
	return subtle.ConstantTimeCompare(ha[:], hb[:]) == 1
}

func (s *Server) handleSession(w http.ResponseWriter, r *http.Request) {
	origin, token := s.allowed(r)
	if !origin {
		http.Error(w, "origin not allowed", http.StatusForbidden)
		return
	}
	conn, err := s.upgrader.Upgrade(w, r, nil)
	if err != nil {
		s.log.Warn("websocket upgrade failed", "err", err)
		return
	}
	if !token {
		refuse(conn, proto.ProtocolErrorCodeUnauthorized, "missing or wrong bearer token")
		return
	}
	s.mu.Lock()
	if s.current != nil || s.closing {
		s.mu.Unlock()
		refuse(conn, proto.ProtocolErrorCodeSessionBusy, "another brain holds the session")
		return
	}
	s.count++
	sess := newSession(s, conn, newSessionID())
	s.current = sess
	s.mu.Unlock()
	s.log.Info("session started", "session", sess.id, "remote", r.RemoteAddr)
	sess.serve()
}

// refuse answers a connection that gets no session with one error and closes.
func refuse(conn *websocket.Conn, code proto.ProtocolErrorCode, detail string) {
	body, _ := json.Marshal(proto.ErrorBody{Code: code, Detail: detail})
	env := proto.Envelope{V: 0, Type: proto.MessageTypeError, Session: "", Seq: 1, TsUs: 0, Body: body}
	_ = conn.SetWriteDeadline(time.Now().Add(time.Second))
	_ = conn.WriteJSON(env)
	_ = conn.WriteMessage(websocket.CloseMessage,
		websocket.FormatCloseMessage(websocket.ClosePolicyViolation, string(code)))
	_ = conn.Close()
}

func (s *Server) handleMetrics(w http.ResponseWriter, r *http.Request) {
	origin, token := s.allowed(r)
	switch {
	case !origin:
		http.Error(w, "origin not allowed", http.StatusForbidden)
		return
	case !token:
		http.Error(w, "unauthorized", http.StatusUnauthorized)
		return
	}
	s.mu.Lock()
	var out *sessionSummary
	if s.current != nil {
		out = &sessionSummary{Session: s.current.id, Live: true, Metrics: s.current.metrics.Snapshot()}
	} else {
		out = s.last
	}
	s.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(out)
}

func newSessionID() string {
	var b [8]byte
	_, _ = rand.Read(b[:])
	return "s-" + hex.EncodeToString(b[:])
}

// frameCapture builds the pipeline config for a session (kept here so the
// server's defaults live in one place).
func (s *Server) frameConfig(d proto.Display, c proto.CaptureOptions, start time.Time,
	send func(proto.FrameBody) error) frames.Config {
	return frames.Config{Display: d, MaxFPS: c.MaxFps, MaxWidth: int(c.MaxWidth), Format: c.Format,
		Start: start, Send: send}
}
