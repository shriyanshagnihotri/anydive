package frames

import (
	"bytes"
	"context"
	"encoding/base64"
	"image"
	"image/color"
	"image/draw"
	"image/jpeg"
	"image/png"
	"testing"
	"time"

	"github.com/test-zeus-ai/anydive/executor/internal/geom"
	"github.com/test-zeus-ai/anydive/executor/internal/proto"
	"github.com/test-zeus-ai/anydive/executor/targets"
)

type rig struct {
	p     *Pipeline
	sent  []proto.FrameBody
	start time.Time
	img   *image.RGBA
}

func newRig(t *testing.T, w, h int, maxWidth int, fps float64, format proto.ImageFormat) *rig {
	t.Helper()
	r := &rig{start: time.Now()}
	r.img = image.NewRGBA(image.Rect(0, 0, w, h))
	draw.Draw(r.img, r.img.Rect, &image.Uniform{C: color.Gray{Y: 200}}, image.Point{}, draw.Src)
	r.p = New(Config{
		Display: proto.Display{ID: "d", Width: int64(w), Height: int64(h), Scale: 1, Primary: true},
		MaxFPS:  fps, MaxWidth: maxWidth, Format: format, Start: r.start,
		Send: func(b proto.FrameBody) error { r.sent = append(r.sent, b); return nil },
	})
	return r
}

// paint changes a region on a copy, like a target must.
func (r *rig) paint(x, y, w, h int, c uint8) {
	next := image.NewRGBA(r.img.Rect)
	copy(next.Pix, r.img.Pix)
	draw.Draw(next, image.Rect(x, y, x+w, y+h), &image.Uniform{C: color.Gray{Y: c}}, image.Point{}, draw.Src)
	r.img = next
}

func (r *rig) capture(t *testing.T, afterMs int) {
	t.Helper()
	at := r.start.Add(time.Duration(afterMs) * time.Millisecond)
	if err := r.p.Process(targets.Frame{Display: "d", CapturedAt: at, Image: r.img}); err != nil {
		t.Fatal(err)
	}
}

func TestFirstFrameThenOnlyOnChange(t *testing.T) {
	r := newRig(t, 1280, 800, 640, 4, proto.ImageFormatPng)
	r.capture(t, 0)
	if len(r.sent) != 1 || r.sent[0].ChangedRegion != nil || r.sent[0].Width != 640 || r.sent[0].Height != 400 {
		t.Fatalf("first frame: %+v", r.sent)
	}
	r.capture(t, 300) // unchanged
	if len(r.sent) != 1 {
		t.Fatal("unchanged capture sent")
	}
	r.paint(0, 0, 100, 100, 50)
	r.capture(t, 350) // changed, but within 250 ms of the last frame's capture? no: 350 >= 250
	if len(r.sent) != 2 {
		t.Fatalf("changed capture not sent: %d", len(r.sent))
	}
	cr := r.sent[1].ChangedRegion
	if cr == nil || cr.X != 0 || cr.Y != 0 || cr.Width != 52 || cr.Height != 52 {
		t.Errorf("changed region = %+v (tile-aligned 104 px native = 52 frame px)", cr)
	}
	if r.sent[1].Hash == r.sent[0].Hash {
		t.Error("hash did not change")
	}
}

func TestRateLimitCombinesChanges(t *testing.T) {
	r := newRig(t, 1280, 800, 640, 4, proto.ImageFormatJpeg)
	r.capture(t, 0)
	r.paint(0, 0, 100, 100, 50)
	r.capture(t, 100)
	r.paint(1000, 600, 100, 100, 80)
	r.capture(t, 150)
	if len(r.sent) != 1 {
		t.Fatalf("sent faster than max_fps: %d", len(r.sent))
	}
	r.capture(t, 260)
	if len(r.sent) != 2 {
		t.Fatalf("pending change not sent: %d", len(r.sent))
	}
	cr := r.sent[1].ChangedRegion
	if cr.X != 0 || cr.Y != 0 || cr.X+cr.Width < 550 || cr.Y+cr.Height < 350 {
		t.Errorf("region does not cover both changes: %+v", cr)
	}
	if r.sent[1].Image.Format != proto.ImageFormatJpeg {
		t.Errorf("format %s", r.sent[1].Image.Format)
	}
	data, _ := base64.StdEncoding.DecodeString(r.sent[1].Image.Data)
	if _, err := jpeg.Decode(bytes.NewReader(data)); err != nil {
		t.Errorf("not a jpeg: %v", err)
	}
	if got := r.sent[1].CapturedAtUs - r.sent[0].CapturedAtUs; got < 250_000 {
		t.Errorf("frames %d us apart", got)
	}
}

func TestRevertIsNoChangeVsSent(t *testing.T) {
	r := newRig(t, 64, 64, 64, 30, proto.ImageFormatPng)
	r.capture(t, 0)
	old := r.img
	r.paint(0, 0, 8, 8, 0)
	r.capture(t, 10) // too early to send
	r.img = old
	r.capture(t, 100)
	if len(r.sent) != 1 {
		t.Error("frame identical to the last sent one was sent")
	}
	// ...but the change log saw it: a command on the first frame there is stale.
	info, _ := r.p.Lookup("f-000001")
	if !r.p.ChangedSince(info.Seq, geom.Rect{X1: 4, Y1: 4}) {
		t.Error("transient change not in the change log")
	}
}

func TestChangedSinceIsPerRegion(t *testing.T) {
	r := newRig(t, 1280, 800, 1280, 10, proto.ImageFormatPng)
	r.capture(t, 0)
	first, ok := r.p.Lookup("f-000001")
	if !ok {
		t.Fatal("frame not remembered")
	}
	changes := r.p.Changes()
	r.paint(600, 180, 40, 40, 10)
	r.capture(t, 50)
	select {
	case <-changes:
	default:
		t.Error("change not signalled")
	}
	if !r.p.ChangedSince(first.Seq, geom.Rect{X0: 598, Y0: 178, X1: 622, Y1: 202}) {
		t.Error("changed region not stale")
	}
	if r.p.ChangedSince(first.Seq, geom.Rect{X0: 88, Y0: 88, X1: 112, Y1: 112}) {
		t.Error("unchanged region stale")
	}
	r.capture(t, 200)
	latest, _ := r.p.Latest()
	if r.p.ChangedSince(latest.Seq, geom.Rect{X0: 598, Y0: 178, X1: 622, Y1: 202}) {
		t.Error("region stale on the frame that shows the change")
	}
	if !r.p.LastCapture().Equal(r.start.Add(200 * time.Millisecond)) {
		t.Error("LastCapture")
	}
}

func TestOnePixelChangeDetected(t *testing.T) {
	r := newRig(t, 64, 64, 64, 30, proto.ImageFormatPng)
	r.capture(t, 0)
	r.paint(33, 17, 1, 1, 0)
	r.capture(t, 100)
	if len(r.sent) != 2 {
		t.Fatal("one-pixel change not sent")
	}
	if cr := r.sent[1].ChangedRegion; cr.X != 32 || cr.Y != 16 || cr.Width != 8 || cr.Height != 8 {
		t.Errorf("region %+v", cr)
	}
}

func TestKeepsLast64Frames(t *testing.T) {
	r := newRig(t, 16, 16, 16, 30, proto.ImageFormatPng)
	for i := 0; i < 70; i++ {
		r.paint(0, 0, 16, 16, uint8(i*3))
		r.capture(t, i*100)
	}
	if _, ok := r.p.Lookup("f-000001"); ok {
		t.Error("frame 1 still remembered after 70")
	}
	if _, ok := r.p.Lookup("f-000070"); !ok {
		t.Error("latest frame forgotten")
	}
	if s := r.p.Stats(); s.Sent != 70 || s.Captures != 70 {
		t.Errorf("stats %+v", s)
	}
}

func TestWrongSizeDropped(t *testing.T) {
	r := newRig(t, 64, 64, 64, 30, proto.ImageFormatPng)
	if err := r.p.Process(targets.Frame{Image: image.NewRGBA(image.Rect(0, 0, 10, 10))}); err != nil {
		t.Fatal(err)
	}
	if r.p.Stats().Dropped != 1 || len(r.sent) != 0 {
		t.Error("wrong-size capture not dropped")
	}
}

func TestRunAndGenericImages(t *testing.T) {
	r := newRig(t, 40, 30, 20, 30, proto.ImageFormatWebp)
	in := make(chan targets.Frame, 2)
	gray := image.NewGray(image.Rect(0, 0, 40, 30))
	in <- targets.Frame{Image: gray}
	close(in)
	if err := r.p.Run(context.Background(), in); err != nil {
		t.Fatal(err)
	}
	if len(r.sent) != 1 || r.sent[0].Image.Format != proto.ImageFormatPng || r.sent[0].Width != 20 || r.sent[0].Height != 15 {
		t.Fatalf("sent %+v", r.sent)
	}
	data, _ := base64.StdEncoding.DecodeString(r.sent[0].Image.Data)
	img, err := png.Decode(bytes.NewReader(data))
	if err != nil || img.Bounds().Dx() != 20 {
		t.Errorf("png: %v", err)
	}
}

func TestDownscaleAverages(t *testing.T) {
	src := image.NewRGBA(image.Rect(0, 0, 4, 2))
	for i := range src.Pix {
		src.Pix[i] = 255
	}
	src.Set(0, 0, color.RGBA{0, 0, 0, 255})
	dst := downscale(src, 2, 1)
	if got := dst.RGBAAt(0, 0).R; got != 191 {
		t.Errorf("box average = %d, want 191", got)
	}
	if got := dst.RGBAAt(1, 0).R; got != 255 {
		t.Errorf("untouched = %d", got)
	}
	if b := spans(5, 3); b[0] != 0 || b[3] != 5 {
		t.Errorf("spans %v", b)
	}
}

// While the screen is idle a target repeats its image; only the first capture
// of an image is hashed, and a repeat still counts as a fresh look.
func TestRepeatedImageIsHashedOnce(t *testing.T) {
	r := newRig(t, 64, 64, 64, 10, proto.ImageFormatPng)
	r.capture(t, 0)
	r.p.scratch[0]++ // within tolerance; hashing again would undo it
	r.capture(t, 200)
	if r.p.scratch[0] == r.p.sentMeans[0] {
		t.Error("the same image was hashed again")
	}
	if len(r.sent) != 1 || !r.shownBy(200) {
		t.Fatalf("sent %d frames, shown by 200 ms: %v", len(r.sent), r.shownBy(200))
	}
	r.paint(0, 0, 8, 8, 10)
	r.capture(t, 210) // changed, but inside the rate limit
	if len(r.sent) != 2 {
		t.Fatalf("a new image was not compared: sent %d", len(r.sent))
	}
	r.paint(8, 8, 8, 8, 10)
	r.capture(t, 220) // held back by the rate limit
	r.capture(t, 400) // the same image again, now due
	if len(r.sent) != 3 {
		t.Fatalf("a held-back change was lost: sent %d", len(r.sent))
	}
}

func BenchmarkIdleRepeat5K(b *testing.B) {
	img := image.NewRGBA(image.Rect(0, 0, 5120, 2880))
	p := New(Config{
		Display: proto.Display{ID: "d", Width: 5120, Height: 2880, Scale: 2}, MaxFPS: 10, MaxWidth: 1280,
		Format: proto.ImageFormatPng, Start: time.Now(), Send: func(proto.FrameBody) error { return nil },
	})
	for b.Loop() {
		if err := p.Process(targets.Frame{Image: img, CapturedAt: time.Now()}); err != nil {
			b.Fatal(err)
		}
	}
}

func BenchmarkTileMeans5K(b *testing.B) {
	img := image.NewRGBA(image.Rect(0, 0, 5120, 2880))
	g := newGrid(5120, 2880)
	var out []uint8
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		out = tileMeans(img, g, out)
	}
}

// shownBy reports whether WaitShown(at) returns at once.
func (r *rig) shownBy(afterMs int) bool {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	return r.p.WaitShown(ctx, r.start.Add(time.Duration(afterMs)*time.Millisecond), time.Hour)
}

func TestWaitShownNeedsACaptureTheBrainHasSeen(t *testing.T) {
	r := newRig(t, 640, 400, 640, 4, proto.ImageFormatPng) // 250 ms between frames
	if r.shownBy(0) {
		t.Fatal("shown before any capture")
	}
	r.capture(t, 0)
	if !r.shownBy(0) || r.shownBy(1) {
		t.Fatal("first frame shows time 0 only")
	}
	// Unchanged capture: the sent frame still shows the screen.
	r.capture(t, 100)
	if !r.shownBy(100) {
		t.Fatal("an unchanged capture equals the sent frame")
	}
	// Changed but throttled by max_fps: not sent, so not shown.
	r.paint(0, 0, 64, 64, 10)
	r.capture(t, 150)
	if len(r.sent) != 1 || r.shownBy(150) {
		t.Fatalf("throttled change must not count as shown (sent %d)", len(r.sent))
	}
	// The next capture after the interval sends it.
	r.capture(t, 300)
	if len(r.sent) != 2 || !r.shownBy(300) {
		t.Fatalf("sent change must count as shown (sent %d)", len(r.sent))
	}
}

func TestWaitShownWakesOnCapture(t *testing.T) {
	r := newRig(t, 640, 400, 640, 4, proto.ImageFormatPng)
	r.capture(t, 0)
	done := make(chan bool, 1)
	go func() {
		done <- r.p.WaitShown(context.Background(), r.start.Add(50*time.Millisecond), 5*time.Second)
	}()
	time.Sleep(20 * time.Millisecond)
	r.paint(0, 0, 64, 64, 10)
	r.capture(t, 400)
	if !<-done {
		t.Fatal("WaitShown did not wake on the sent frame")
	}
	if r.p.WaitShown(context.Background(), r.start.Add(time.Second), 20*time.Millisecond) {
		t.Fatal("WaitShown must time out without a later capture")
	}
}

func TestChangedBeforeIgnoresChangesAfterTheMark(t *testing.T) {
	r := newRig(t, 1280, 800, 1280, 10, proto.ImageFormatPng)
	r.capture(t, 0)
	first, _ := r.p.Lookup("f-000001")
	before := geom.Rect{X0: 98, Y0: 98, X1: 122, Y1: 122}
	after := geom.Rect{X0: 598, Y0: 178, X1: 622, Y1: 202}
	r.paint(100, 100, 16, 16, 10) // changes before the batch starts
	r.capture(t, 50)
	m := r.p.Mark()
	r.paint(600, 180, 40, 40, 10) // the batch's own change
	r.paint(100, 100, 16, 16, 90) // and it touches the earlier change too
	r.capture(t, 400)
	if !r.p.ChangedBefore(m, first.Seq, before) {
		t.Error("a change before the mark must stay stale even when changed again after it")
	}
	if r.p.ChangedBefore(m, first.Seq, after) {
		t.Error("a change after the mark counted")
	}
	if !r.p.ChangedSince(first.Seq, after) {
		t.Error("ChangedSince must still see every change")
	}
	if r.p.ChangedBefore(m, m.Seq(), before) {
		t.Error("a frame at or after the mark has nothing stale before it")
	}
	other := newRig(t, 1280, 800, 1280, 10, proto.ImageFormatPng)
	other.capture(t, 0)
	if m.Of(other.p) || !m.Of(r.p) {
		t.Error("Of")
	}
	if !r.p.ChangedBefore(Mark{}, first.Seq, after) {
		t.Error("a mark from no pipeline falls back to ChangedSince")
	}
}
