package macos

import (
	"bufio"
	"bytes"
	"encoding/json"
	"fmt"
	"image"
	"image/color"
	"image/png"
	"os"
	"strings"
	"sync"
	"time"
)

// The test binary doubles as a scripted C-5 helper: with ANYDIVE_FAKE_SHIM=1
// it speaks the protocol on stdin/stdout instead of running tests. Behaviour
// is keyed on command arguments, so no OS permission is needed.

func init() {
	if os.Getenv("ANYDIVE_FAKE_SHIM") == "1" {
		runFakeShim()
		os.Exit(0)
	}
}

type fakeShim struct {
	mu        sync.Mutex
	out       *bufio.Writer
	held      []string
	cancelled map[int64]chan struct{}
}

func runFakeShim() {
	f := &fakeShim{out: bufio.NewWriter(os.Stdout), cancelled: map[int64]chan struct{}{}}
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(make([]byte, 1<<20), 1<<24)
	var wg sync.WaitGroup
	for in.Scan() {
		var req struct {
			ID     int64           `json:"id"`
			Method string          `json:"method"`
			Params json.RawMessage `json:"params"`
		}
		if json.Unmarshal(in.Bytes(), &req) != nil {
			continue
		}
		if req.Method == "input.do" {
			ch := make(chan struct{})
			f.mu.Lock()
			f.cancelled[req.ID] = ch
			f.mu.Unlock()
			wg.Add(1)
			go func() {
				defer wg.Done()
				f.input(req.ID, req.Params, ch)
			}()
			continue
		}
		f.handle(req.ID, req.Method, req.Params)
	}
	// Like the real helper, exit as soon as stdin closes.
}

// fakeFrameAge is the age the fake helper gives its binary frames.
const fakeFrameAge = 300 * time.Millisecond

func (f *fakeShim) write(v any) { f.writeBody(v, nil) }

func (f *fakeShim) writeBody(v any, body []byte) {
	line, _ := json.Marshal(v)
	f.mu.Lock()
	defer f.mu.Unlock()
	f.out.Write(append(line, '\n'))
	f.out.Write(body)
	f.out.Flush()
}

func (f *fakeShim) reply(id int64, result any) {
	f.write(map[string]any{"jsonrpc": "2.0", "id": id, "result": result})
}

func (f *fakeShim) fail(id int64, code, detail string) {
	f.write(map[string]any{"jsonrpc": "2.0", "id": id, "error": map[string]any{
		"code": -32000, "message": detail, "data": map[string]any{"code": code, "detail": detail}}})
}

func (f *fakeShim) notify(method string, params any) {
	f.write(map[string]any{"jsonrpc": "2.0", "method": method, "params": params})
}

func (f *fakeShim) handle(id int64, method string, params json.RawMessage) {
	switch method {
	case "describe":
		describe := map[string]any{
			"shim_version": "test", "protocol": "c5/1",
			"displays": []map[string]any{{
				"id": "1", "x": 0, "y": 0, "width_points": 1440, "height_points": 900,
				"width_pixels": 2880, "height_pixels": 1800, "scale": 2, "primary": true,
			}},
			"permissions":   map[string]bool{"screen_recording": true, "accessibility": true},
			"commands":      []string{"move", "click", "drag", "scroll", "press", "hold", "release", "text", "launch"},
			"inspect_kinds": []string{"accessibility", "text", "still"},
		}
		if os.Getenv("ANYDIVE_FAKE_OLD_SHIM") != "1" {
			describe["frame_formats"] = []string{"png", "raw", "binary"}
		}
		f.reply(id, describe)
	case "capture.start":
		var p captureStartParams
		_ = json.Unmarshal(params, &p)
		if strings.Contains(strings.Join(p.ExcludeApps, ","), "deny") {
			f.fail(id, "permission_missing", "Screen Recording is not granted")
			return
		}
		f.reply(id, map[string]any{"display": "1", "width": 4, "height": 2, "scale": 2})
		frame := map[string]any{"display": "1", "captured_at_ns": 1, "width": 4, "height": 2, "format": p.Format}
		if p.Format != "binary" {
			frame["data"] = syntheticPNG()
			f.notify("frame", frame)
			return
		}
		frame["age_ns"] = fakeFrameAge.Nanoseconds()
		body := syntheticBGRA()
		f.writeBody(map[string]any{"jsonrpc": "2.0", "method": "frame", "params": frame, "body": len(body)}, body)
	case "capture.stop", "overlay.update":
		var p overlayParams
		_ = json.Unmarshal(params, &p)
		f.reply(id, map[string]any{})
		if p.Approval != nil {
			f.notify("approval", map[string]any{"command_id": p.Approval.CommandID, "decision": "allow", "by": "overlay"})
		}
	case "window":
		f.reply(id, map[string]any{"pid": 42, "app": "TextEdit", "title": "note.txt",
			"bounds": map[string]any{"x": 100, "y": 50, "width": 600, "height": 400}, "activated_ms_ago": 2000})
	case "window.activate":
		var p activateParams
		_ = json.Unmarshal(params, &p)
		if p.PID <= 0 {
			f.fail(id, "target_error", "no running app with that pid")
			return
		}
		f.reply(id, map[string]any{})
	case "cancel":
		var p cancelParams
		_ = json.Unmarshal(params, &p)
		f.mu.Lock()
		if ch, ok := f.cancelled[p.Request]; ok {
			close(ch)
			delete(f.cancelled, p.Request)
		}
		f.mu.Unlock()
		f.reply(id, map[string]any{})
	case "release_all":
		var p releaseAllParams
		_ = json.Unmarshal(params, &p)
		f.mu.Lock()
		released := append(append([]string{}, f.held...), p.Keys...)
		f.held = nil
		f.mu.Unlock()
		fmt.Fprintf(os.Stderr, "fake shim released %v\n", released)
		f.reply(id, map[string]any{"released": released})
	case "inspect":
		var p inspectParams
		_ = json.Unmarshal(params, &p)
		f.reply(id, map[string]any{"kind": p.Kind, "truncated": true, "payload": map[string]any{
			"nodes": []map[string]any{{"role": "AXWindow", "name": "Untitled", "bounds": map[string]int{"x": 1, "y": 2, "width": 3, "height": 4},
				"children": []map[string]any{{"role": "AXTextField", "states": []string{"secure"}}}}},
		}})
	default:
		f.write(map[string]any{"jsonrpc": "2.0", "id": id, "error": map[string]any{"code": -32601, "message": "no method", "data": map[string]string{"code": "unsupported", "detail": "no method"}}})
	}
}

func (f *fakeShim) input(id int64, params json.RawMessage, cancelled chan struct{}) {
	defer func() {
		f.mu.Lock()
		delete(f.cancelled, id)
		f.mu.Unlock()
	}()
	var p struct {
		Type string `json:"type"`
		Args struct {
			Key        string   `json:"key"`
			Keys       []string `json:"keys"`
			Text       string   `json:"text"`
			DurationMs int      `json:"duration_ms"`
		} `json:"args"`
	}
	_ = json.Unmarshal(params, &p)
	switch {
	case p.Type == "press" && len(p.Args.Keys) == 1 && p.Args.Keys[0] == "crash":
		os.Exit(3)
	case p.Type == "press" && len(p.Args.Keys) == 1 && p.Args.Keys[0] == "human":
		f.mu.Lock()
		f.held = nil // the real helper releases everything before it reports
		f.mu.Unlock()
		f.notify("takeover", map[string]string{"kind": "mouse"})
		f.notify("stop_key", map[string]any{})
	case p.Type == "hold":
		f.mu.Lock()
		f.held = append(f.held, p.Args.Key)
		f.mu.Unlock()
	case p.Type == "move" && p.Args.DurationMs >= 5000:
		select {
		case <-cancelled:
			f.fail(id, "target_error", "cancelled")
			return
		case <-time.After(5 * time.Second):
		}
	}
	f.mu.Lock()
	held := append([]string{}, f.held...)
	f.mu.Unlock()
	f.reply(id, map[string]any{"held_keys": held, "detail": p.Type + ":" + p.Args.Text})
}

func syntheticPNG() []byte {
	img := image.NewNRGBA(image.Rect(0, 0, 4, 2))
	for x := 0; x < 4; x++ {
		img.Set(x, 0, color.NRGBA{R: 10, G: 20, B: 200, A: 255})
	}
	var buf bytes.Buffer
	_ = png.Encode(&buf, img)
	return buf.Bytes()
}

// syntheticBGRA is the picture of syntheticPNG as the helper's raw pixels. The
// red of 10 is also a newline byte, which a body may contain.
func syntheticBGRA() []byte {
	var b []byte
	for range 4 {
		b = append(b, 200, 20, 10, 255)
	}
	return append(b, make([]byte, 16)...)
}
