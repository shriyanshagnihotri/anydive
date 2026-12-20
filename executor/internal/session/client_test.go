package session

import (
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
	"github.com/shriyanshagnihotri/anydive/executor/targets/fake"
)

// harness runs a Server over a fake target on an httptest listener.
type harness struct {
	t      *testing.T
	srv    *Server
	fake   *fake.Target
	tgt    targets.Target
	http   *httptest.Server
	cancel context.CancelFunc
	done   chan struct{}
}

func i64(v int64) *int64 { return &v }

func quietLog() *slog.Logger { return slog.New(slog.NewTextHandler(io.Discard, nil)) }

// newHarness starts a server. wrap, when set, wraps the fake target.
func newHarness(t *testing.T, fs proto.FakeScreen, cfg Config, wrap func(*fake.Target) targets.Target) *harness {
	t.Helper()
	ft, err := fake.NewFromScript(fs)
	if err != nil {
		t.Fatal(err)
	}
	var tgt targets.Target = ft
	if wrap != nil {
		tgt = wrap(ft)
	}
	h := newHarnessFor(t, tgt, cfg)
	h.fake = ft
	return h
}

// newHarnessFor starts a server over any target.
func newHarnessFor(t *testing.T, tgt targets.Target, cfg Config) *harness {
	t.Helper()
	if cfg.Log == nil {
		cfg.Log = quietLog()
	}
	ctx, cancel := context.WithCancel(context.Background())
	srv, err := NewServer(ctx, tgt, cfg)
	if err != nil {
		cancel()
		t.Fatal(err)
	}
	h := &harness{t: t, srv: srv, tgt: tgt, http: httptest.NewServer(srv.Handler()),
		cancel: cancel, done: make(chan struct{})}
	go func() { srv.Run(ctx); close(h.done) }()
	t.Cleanup(h.stop)
	return h
}

func (h *harness) stop() {
	h.cancel()
	<-h.done
	h.http.Close()
	_ = h.tgt.Close()
}

func (h *harness) url() string { return "ws" + strings.TrimPrefix(h.http.URL, "http") + SessionPath }

// brain is a minimal C-1 client.
type brain struct {
	t       *testing.T
	conn    *websocket.Conn
	session string
	seq     int64
	hello   proto.HelloBody

	mu     sync.Mutex
	frames []string                   // frame ids in arrival order
	meta   map[string]proto.FrameBody // frame id to body without image
	in     chan proto.Envelope
}

func dial(t *testing.T, url string, hdr http.Header) (*websocket.Conn, *http.Response, error) {
	t.Helper()
	d := websocket.Dialer{HandshakeTimeout: 5 * time.Second}
	return d.Dial(url, hdr)
}

// connect dials, reads hello and sends ready and instruction revision 1.
func (h *harness) connect(hdr http.Header) *brain {
	h.t.Helper()
	c, _, err := dial(h.t, h.url(), hdr)
	if err != nil {
		h.t.Fatal(err)
	}
	b := &brain{t: h.t, conn: c, in: make(chan proto.Envelope, 1024), meta: map[string]proto.FrameBody{}}
	go b.readLoop()
	env := b.next(proto.MessageTypeHello, 5*time.Second)
	b.session = env.Session
	if err := json.Unmarshal(env.Body, &b.hello); err != nil {
		h.t.Fatal(err)
	}
	b.send(proto.MessageTypeReady, proto.ReadyBody{Version: "0.1",
		Capture: proto.CaptureOptions{MaxFps: 10, MaxWidth: 1280, Format: proto.ImageFormatPng}})
	b.send(proto.MessageTypeInstruction, map[string]any{"revision": 1, "source": "text"})
	b.waitFrame(5 * time.Second)
	return b
}

func (b *brain) readLoop() {
	defer close(b.in)
	for {
		_, data, err := b.conn.ReadMessage()
		if err != nil {
			return
		}
		var env proto.Envelope
		if err := json.Unmarshal(data, &env); err != nil {
			b.t.Errorf("bad envelope: %v", err)
			return
		}
		if env.Type == proto.MessageTypeFrame {
			var f proto.FrameBody
			_ = json.Unmarshal(env.Body, &f)
			f.Image = proto.Image{}
			b.mu.Lock()
			b.frames = append(b.frames, f.FrameID)
			if b.meta == nil {
				b.meta = map[string]proto.FrameBody{}
			}
			b.meta[f.FrameID] = f
			b.mu.Unlock()
			continue
		}
		b.in <- env
	}
}

func (b *brain) send(t proto.MessageType, body any) {
	b.t.Helper()
	raw, err := json.Marshal(body)
	if err != nil {
		b.t.Fatal(err)
	}
	b.seq++
	env := proto.Envelope{V: 0, Type: t, Session: b.session, Seq: b.seq, TsUs: 0, Body: raw}
	if err := b.conn.WriteJSON(env); err != nil {
		b.t.Fatal(err)
	}
}

// next returns the next non-frame message, which must have type want.
func (b *brain) next(want proto.MessageType, d time.Duration) proto.Envelope {
	b.t.Helper()
	select {
	case env, ok := <-b.in:
		if !ok {
			b.t.Fatalf("connection closed waiting for %s", want)
		}
		if env.Type != want {
			b.t.Fatalf("got %s %s, want %s", env.Type, env.Body, want)
		}
		return env
	case <-time.After(d):
		b.t.Fatalf("no %s within %s", want, d)
	}
	return proto.Envelope{}
}

func (b *brain) result(d time.Duration) proto.ResultBody {
	b.t.Helper()
	env := b.next(proto.MessageTypeResult, d)
	var r proto.ResultBody
	if err := json.Unmarshal(env.Body, &r); err != nil {
		b.t.Fatal(err)
	}
	return r
}

func (b *brain) latestFrame() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	if len(b.frames) == 0 {
		return ""
	}
	return b.frames[len(b.frames)-1]
}

// frame returns what the brain was told about frame id.
func (b *brain) frame(id string) proto.FrameBody {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.meta[id]
}

func (b *brain) waitFrame(d time.Duration) string {
	b.t.Helper()
	deadline := time.Now().Add(d)
	for time.Now().Before(deadline) {
		if f := b.latestFrame(); f != "" {
			return f
		}
		time.Sleep(2 * time.Millisecond)
	}
	b.t.Fatal("no frame")
	return ""
}

// command sends a ready command in batch.
func (b *brain) command(id, batch string, typ proto.CommandType, args any, frame string) {
	b.t.Helper()
	raw, err := json.Marshal(args)
	if err != nil {
		b.t.Fatal(err)
	}
	c := map[string]any{"id": id, "batch": batch, "revision": 1, "state": "ready", "type": typ, "args": json.RawMessage(raw)}
	if frame != "" {
		c["based_on_frame"] = frame
	}
	b.send(proto.MessageTypeCommand, c)
}

func (b *brain) close() { _ = b.conn.Close() }

// eventually polls cond for up to d.
func eventually(t *testing.T, d time.Duration, what string, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(d)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatalf("timed out: %s", what)
		}
		time.Sleep(5 * time.Millisecond)
	}
}
