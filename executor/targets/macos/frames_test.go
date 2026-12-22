package macos

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"image"
	"image/color"
	"image/png"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/test-zeus-ai/anydive/executor/internal/proto"
	"github.com/test-zeus-ai/anydive/executor/targets"
)

func firstFrame(t *testing.T, tg *Target) targets.Frame {
	t.Helper()
	frames, err := tg.StartCapture(ctxT(t), targets.CaptureOptions{MaxFPS: 4})
	if err != nil {
		t.Fatal(err)
	}
	select {
	case f := <-frames:
		return f
	case <-time.After(2 * time.Second):
		t.Fatal("no frame")
		return targets.Frame{}
	}
}

// A helper that offers binary frames is asked for them; an older one still
// gets png. Both show the same pixels.
func TestCaptureFormatNegotiation(t *testing.T) {
	for _, tc := range []struct {
		name, want string
		env        []string
	}{
		{name: "current helper", want: formatBinary},
		{name: "older helper", want: formatPNG, env: []string{"ANYDIVE_FAKE_OLD_SHIM=1"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			tg := newFake(t, tc.env...)
			f := firstFrame(t, tg)
			tg.mu.Lock()
			got := tg.capture.params.Format
			tg.mu.Unlock()
			if got != tc.want {
				t.Errorf("format = %q, want %q", got, tc.want)
			}
			if f.Image.Bounds() != image.Rect(0, 0, 4, 2) {
				t.Fatalf("bounds = %v", f.Image.Bounds())
			}
			if c := color.RGBAModel.Convert(f.Image.At(1, 0)); c != (color.RGBA{R: 10, G: 20, B: 200, A: 255}) {
				t.Errorf("pixel = %v", c)
			}
			// The stream is still in step after the frame's body.
			if _, err := tg.Describe(ctxT(t)); err != nil {
				t.Errorf("describe after a frame: %v", err)
			}
		})
	}
}

func TestCaptureStampsWhenTheScreenWasSeen(t *testing.T) {
	before := time.Now()
	f := firstFrame(t, newFake(t))
	if age := time.Since(f.CapturedAt); age < fakeFrameAge || age > fakeFrameAge+time.Since(before) {
		t.Errorf("frame age = %v, want at least the helper's %v", age, fakeFrameAge)
	}
}

// An idle repeat says "the screen still looks like this". It must not say so
// while a newer frame is part way through the pipe.
func TestNoIdleRepeatWhileAFrameArrives(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	var arriving atomic.Bool
	c := &captureState{
		ctx: ctx, period: 5 * time.Millisecond, arriving: arriving.Load,
		out: make(chan targets.Frame), latest: make(chan notification, 1), healthy: true,
	}
	go c.run()
	c.offer(notification{
		params: json.RawMessage(`{"width":4,"height":2,"format":"binary"}`), body: syntheticBGRA(), at: time.Now(),
	})
	<-c.out
	<-c.out // idle: repeats flow
	arriving.Store(true)
	time.Sleep(20 * time.Millisecond) // a tick that had already looked may finish
	select {
	case <-c.out:
		t.Error("repeated the old image while a new frame was arriving")
	case <-time.After(50 * time.Millisecond):
	}
	arriving.Store(false)
	select {
	case <-c.out:
	case <-time.After(time.Second):
		t.Error("repeats did not resume")
	}
}

func TestBinaryCaptureResumesAfterAHelperCrash(t *testing.T) {
	tg := newFake(t)
	frames, err := tg.StartCapture(ctxT(t), targets.CaptureOptions{MaxFPS: 20})
	if err != nil {
		t.Fatal(err)
	}
	first := <-frames
	_, _ = tg.Do(ctxT(t), targets.Command{ID: "x", Type: proto.CommandTypePress, Args: &proto.PressArgs{Keys: []string{"crash"}}})
	deadline := time.After(5 * time.Second)
	for {
		select {
		case f := <-frames:
			if f.Image != first.Image {
				return // decoded from the new helper
			}
		case <-deadline:
			t.Fatal("no new frame after the helper restarted")
		}
	}
}

func TestCapturedAt(t *testing.T) {
	now := time.Now()
	ms := func(n int) time.Time { return now.Add(time.Duration(n) * time.Millisecond) }
	for _, tc := range []struct {
		name string
		age  uint64
		last time.Time
		want time.Time
	}{
		{"no age: when it arrived", 0, time.Time{}, now},
		{"age is subtracted", 40e6, ms(-100), ms(-40)},
		{"never before the last frame", 40e6, ms(-10), ms(-10)},
		{"an absurd age is ignored", 1 << 63, time.Time{}, now},
	} {
		if got := capturedAt(now, tc.age, tc.last); !got.Equal(tc.want) {
			t.Errorf("%s: %v, want %v", tc.name, got.Sub(now), tc.want.Sub(now))
		}
	}
}

func TestReadMessagesBodies(t *testing.T) {
	type seen struct {
		method string
		body   string
	}
	read := func(stream string) (got []seen, err error) {
		var receiving atomic.Bool
		err = readMessages(strings.NewReader(stream), &receiving, func(m message, body []byte, _ time.Time) {
			if receiving.Load() != (len(body) > 0) {
				t.Errorf("%s: receiving = %v with a body of %d", m.Method, receiving.Load(), len(body))
			}
			got = append(got, seen{m.Method, string(body)})
		})
		return got, err
	}
	got, err := read("{\"method\":\"frame\",\"body\":4}\na\n{b{\"method\":\"log\"}\nnot json\n{\"method\":\"end\"}")
	want := []seen{{"frame", "a\n{b"}, {"log", ""}, {"end", ""}}
	if err != nil || fmt.Sprint(got) != fmt.Sprint(want) {
		t.Errorf("got %q %v, want %q", got, err, want)
	}
	if got, err := read("{\"method\":\"frame\",\"body\":9}\nshort"); err != nil || got != nil {
		t.Errorf("cut-off body: %q %v", got, err)
	}
	for _, n := range []int{-1, maxBody + 1} {
		if _, err := read(fmt.Sprintf("{\"method\":\"frame\",\"body\":%d}\n", n)); err == nil {
			t.Errorf("body of %d bytes accepted", n)
		}
	}
}

func TestDecodeFrameFormatsAgree(t *testing.T) {
	bgra := syntheticBGRA
	raw := fmt.Sprintf(`{"width":4,"height":2,"format":"raw","data":%q}`, base64.StdEncoding.EncodeToString(bgra()))
	a, _, err := decodeFrame(json.RawMessage(raw), nil)
	if err != nil {
		t.Fatal(err)
	}
	b, _, err := decodeFrame(json.RawMessage(`{"width":4,"height":2,"format":"binary"}`), bgra())
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(a.(*image.RGBA).Pix, b.(*image.RGBA).Pix) {
		t.Error("raw and binary frames differ")
	}
	for _, bad := range []string{
		`{"width":4,"height":3,"format":"binary"}`, `{"width":0,"height":2,"format":"binary"}`,
		`{"format":"heic"}`, `{"format":"png"}`, `[]`,
	} {
		if _, _, err := decodeFrame(json.RawMessage(bad), bgra()); err == nil {
			t.Errorf("%s: accepted", bad)
		}
	}
}

// BenchmarkDecodeFrame compares the two ways a 4K frame can arrive. The noisy
// half stands in for a photo wallpaper, which PNG cannot shrink.
func BenchmarkDecodeFrame(b *testing.B) {
	const w, h = 3840, 2160
	img := image.NewNRGBA(image.Rect(0, 0, w, h))
	seed := uint32(1)
	for i := range img.Pix {
		if i < len(img.Pix)/2 {
			seed = seed*1664525 + 1013904223
			img.Pix[i] = byte(seed >> 24)
		}
		if i%4 == 3 {
			img.Pix[i] = 255
		}
	}
	var buf bytes.Buffer
	if err := png.Encode(&buf, img); err != nil {
		b.Fatal(err)
	}
	notice := func(n frameNotice) json.RawMessage {
		n.Width, n.Height = w, h
		raw, err := json.Marshal(n)
		if err != nil {
			b.Fatal(err)
		}
		return raw
	}
	asPNG := notice(frameNotice{Format: formatPNG, Data: buf.Bytes()})
	asBinary := notice(frameNotice{Format: formatBinary})
	b.Run("png", func(b *testing.B) {
		for b.Loop() {
			if _, _, err := decodeFrame(asPNG, nil); err != nil {
				b.Fatal(err)
			}
		}
	})
	b.Run("binary", func(b *testing.B) {
		for b.Loop() {
			if _, _, err := decodeFrame(asBinary, img.Pix); err != nil {
				b.Fatal(err)
			}
		}
	})
}
