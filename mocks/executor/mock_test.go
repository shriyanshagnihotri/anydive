package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/shriyanshagnihotri/anydive/mocks/executor/internal/proto"
)

func TestParseBreaks(t *testing.T) {
	bs, err := parseBreaks("no_stale, no_release")
	if err != nil || !bs["no_stale"] || !bs["no_release"] || len(bs) != 2 {
		t.Fatalf("parseBreaks = %v, %v", bs, err)
	}
	if _, err := parseBreaks("nope"); err == nil {
		t.Error("unknown break accepted")
	}
}

func TestGeometry(t *testing.T) {
	a := proto.Region{X: 0, Y: 0, Width: 10, Height: 10}
	tests := []struct {
		b    proto.Region
		want bool
	}{
		{proto.Region{X: 5, Y: 5, Width: 10, Height: 10}, true},
		{proto.Region{X: 10, Y: 0, Width: 5, Height: 5}, false},
		{proto.Region{X: -5, Y: -5, Width: 6, Height: 6}, true},
	}
	for _, tt := range tests {
		if got := intersects(a, tt.b); got != tt.want {
			t.Errorf("intersects(%v, %v) = %v", a, tt.b, got)
		}
	}
	if u := union(a, proto.Region{X: 20, Y: 5, Width: 5, Height: 20}); u != (proto.Region{X: 0, Y: 0, Width: 25, Height: 25}) {
		t.Errorf("union = %v", u)
	}
}

func TestDomainAllowed(t *testing.T) {
	doms := []string{"localhost", "*.example.test"}
	for host, want := range map[string]bool{"localhost": true, "a.example.test": true, "example.test": false, "evil.invalid": false} {
		if got := domainAllowed(host, doms); got != want {
			t.Errorf("domainAllowed(%q) = %v", host, got)
		}
	}
}

func TestLoadScriptDefaults(t *testing.T) {
	sc, err := loadScript("")
	if err != nil {
		t.Fatal(err)
	}
	if sc.display.Width != 1280 || !sc.supports(proto.CommandTypeDrag) || !sc.supportsKind(proto.InspectKindDom) {
		t.Errorf("defaults wrong: %+v", sc.display)
	}
	if _, err := loadScript("../../proto/examples/testing/01-fake-screen.json"); err != nil {
		t.Errorf("example script: %v", err)
	}
}

// client is a tiny test brain.
type client struct {
	t   *testing.T
	c   *websocket.Conn
	seq int64
}

func (cl *client) send(mt proto.MessageType, body any) {
	cl.t.Helper()
	cl.seq++
	if err := cl.c.WriteJSON(envelope(mt, "", cl.seq, 0, body)); err != nil {
		cl.t.Fatal(err)
	}
}

func (cl *client) next(mt proto.MessageType) proto.Envelope {
	cl.t.Helper()
	_ = cl.c.SetReadDeadline(time.Now().Add(3 * time.Second))
	for {
		var env proto.Envelope
		if err := cl.c.ReadJSON(&env); err != nil {
			cl.t.Fatalf("waiting for %s: %v", mt, err)
		}
		if env.Type == mt {
			return env
		}
	}
}

func TestSessionEndToEnd(t *testing.T) {
	sc, _ := loadScript("")
	srv := &server{script: sc, breaks: breakSet{}, freshness: 1500 * time.Millisecond, dev: newDevice(),
		logf: func(string, ...any) {}}
	hs := httptest.NewServer(http.HandlerFunc(srv.handle))
	defer hs.Close()
	url := "ws" + strings.TrimPrefix(hs.URL, "http")
	conn, _, err := websocket.DefaultDialer.Dial(url, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	cl := &client{t: t, c: conn}
	if h := cl.next(proto.MessageTypeHello); h.Seq != 1 {
		t.Errorf("hello seq = %d", h.Seq)
	}
	cl.send(proto.MessageTypeReady, proto.ReadyBody{Version: "0.1",
		Capture: proto.CaptureOptions{MaxFps: 10, MaxWidth: 640, Format: proto.ImageFormatPng}})
	var frame proto.FrameBody
	_ = json.Unmarshal(cl.next(proto.MessageTypeFrame).Body, &frame)
	if frame.Width != 640 || frame.Height != 400 || frame.ChangedRegion != nil {
		t.Errorf("first frame = %dx%d region %v", frame.Width, frame.Height, frame.ChangedRegion)
	}
	cl.send(proto.MessageTypeInstruction, proto.InstructionBody{Revision: 1, Source: proto.InstructionSourceText})
	args, _ := json.Marshal(proto.HoldArgs{Key: "shift"})
	cl.send(proto.MessageTypeCommand, proto.Command{ID: "c1", Batch: "b1", Revision: 1,
		State: proto.CommandStateReady, Type: proto.CommandTypeHold, Args: args})
	var res proto.ResultBody
	_ = json.Unmarshal(cl.next(proto.MessageTypeResult).Body, &res)
	if res.Status != proto.ResultStatusSucceeded || len(res.HeldModifiers) != 1 {
		t.Errorf("result = %+v", res)
	}

	// A second brain is refused.
	other, _, err := websocket.DefaultDialer.Dial(url, nil)
	if err != nil {
		t.Fatal(err)
	}
	var busy proto.Envelope
	if err := other.ReadJSON(&busy); err != nil || busy.Type != proto.MessageTypeError ||
		!strings.Contains(string(busy.Body), "session_busy") {
		t.Errorf("second connection got %v %s", err, busy.Body)
	}
	other.Close()

	cl.send(proto.MessageTypeStop, proto.StopBody{Reason: proto.StopReasonDone})
	cl.next(proto.MessageTypeStop)
	if held := srv.dev.heldKeys(); len(held) != 0 {
		t.Errorf("held after stop: %v", held)
	}
}
