package macos

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"image"
	"image/png"
	"log"
	"slices"
	"sync"
	"time"

	"github.com/test-zeus-ai/anydive/executor/targets"
)

// captureState runs one capture: it decodes frames from the helper and keeps
// delivering the last image at the requested rate while the screen is idle
// (the helper sends only changed frames; the core needs a steady cadence,
// ADR-0007). Images stay in memory (D-11).
type captureState struct {
	ctx      context.Context
	cancel   context.CancelFunc
	params   captureStartParams
	display  string
	period   time.Duration
	out      chan targets.Frame
	arriving func() bool       // a newer frame is part way through the pipe
	latest   chan notification // newest undecoded frame; older ones are dropped

	mu      sync.Mutex
	healthy bool
}

// StartCapture starts the helper's capture with the exclusions and delivers
// frames until ctx ends or Close is called.
func (t *Target) StartCapture(ctx context.Context, opts targets.CaptureOptions) (<-chan targets.Frame, error) {
	fps := opts.MaxFPS
	if fps <= 0 {
		fps = 4
	}
	t.mu.Lock()
	format := frameFormat(t.desc.FrameFormats)
	t.mu.Unlock()
	params := captureStartParams{
		Display: opts.Display, MaxFPS: fps, Format: format,
		ExcludeApps: opts.ExcludeApps, ExcludeWindows: opts.ExcludeWindows,
	}
	cctx, cancel := context.WithCancel(ctx)
	c := &captureState{
		ctx: cctx, cancel: cancel, params: params,
		period: time.Duration(float64(time.Second) / fps), arriving: t.receiving,
		out: make(chan targets.Frame, 1), latest: make(chan notification, 1),
	}
	t.mu.Lock()
	if old := t.capture; old != nil {
		old.cancel()
	}
	t.capture = c
	t.mu.Unlock()

	var res captureStartResult
	if err := t.call(ctx, "capture.start", params, &res); err != nil {
		cancel()
		t.mu.Lock()
		if t.capture == c {
			t.capture = nil
		}
		t.mu.Unlock()
		return nil, err
	}
	c.setHealthy(true)
	t.mu.Lock()
	c.display = res.Display
	c.params.Display = res.Display // a restart resumes the same display
	t.display = res.Display
	t.mu.Unlock()
	go c.run()
	go func() {
		<-cctx.Done()
		t.mu.Lock()
		current := t.capture == c
		if current {
			t.capture = nil
		}
		t.mu.Unlock()
		if current {
			sctx, scancel := context.WithTimeout(context.Background(), 2*time.Second)
			defer scancel()
			_ = t.call(sctx, "capture.stop", struct{}{}, nil)
		}
	}()
	return c.out, nil
}

// frameFormat picks the cheapest format the helper offers. Binary skips a PNG
// encode, a PNG decode and base64 on every frame (ADR-0022).
func frameFormat(offered []string) string {
	if slices.Contains(offered, formatBinary) {
		return formatBinary
	}
	return formatPNG
}

// receiving reports whether the running helper is part way through a message body.
func (t *Target) receiving() bool {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.proc != nil && t.proc.receiving.Load()
}

// offer hands a frame notification to the decoder, replacing an undecoded one.
func (c *captureState) offer(n notification) {
	for {
		select {
		case c.latest <- n:
			return
		default:
		}
		select {
		case <-c.latest:
		default:
		}
	}
}

func (c *captureState) setHealthy(v bool) {
	c.mu.Lock()
	c.healthy = v
	c.mu.Unlock()
}

func (c *captureState) isHealthy() bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.healthy
}

func (c *captureState) run() {
	defer close(c.out)
	ticker := time.NewTicker(c.period)
	defer ticker.Stop()
	var last image.Image
	var lastSent, lastStamp time.Time
	for {
		select {
		case <-c.ctx.Done():
			return
		case raw := <-c.latest:
			img, n, err := decodeFrame(raw.params, raw.body)
			if err != nil {
				log.Printf("macos: dropping frame: %v", err)
				continue
			}
			c.setHealthy(true)
			last = img
			lastStamp = capturedAt(raw.at, n.AgeNs, lastStamp)
			c.deliver(targets.Frame{Display: n.Display, CapturedAt: lastStamp, Image: img})
			lastSent = time.Now()
		case now := <-ticker.C:
			// Repeat the last image only while the helper is alive and capturing,
			// so a stalled capture is never reported as fresh. A newer frame on its
			// way means the screen no longer looks like the last one.
			if last != nil && c.isHealthy() && len(c.latest) == 0 && !c.arriving() && now.Sub(lastSent) >= c.period*9/10 {
				c.deliver(targets.Frame{Display: c.display, CapturedAt: now, Image: last})
				lastSent, lastStamp = now, now
			}
		}
	}
}

// capturedAt is when the screen looked like a frame that arrived at arrived and
// was age old when sent. Stamping it later (after decoding, say) would let a
// frame from before an action pass for one that shows its result. Capture times
// never go back, so a frame overtaken by an idle repeat takes its time.
func capturedAt(arrived time.Time, ageNs uint64, last time.Time) time.Time {
	at := arrived
	if ageNs < uint64(maxFrameAge) {
		at = arrived.Add(-time.Duration(ageNs))
	}
	if at.Before(last) {
		return last
	}
	return at
}

// maxFrameAge is the oldest a frame can plausibly be; a larger age is ignored.
const maxFrameAge = 10 * time.Second

// deliver sends without blocking the decoder; a slow consumer gets the newest frame.
func (c *captureState) deliver(f targets.Frame) {
	select {
	case c.out <- f:
	default:
		select {
		case <-c.out:
		default:
		}
		select {
		case c.out <- f:
		default:
		}
	}
}

// decodeFrame turns a frame notification into an image of native pixels. It
// takes ownership of body.
func decodeFrame(raw json.RawMessage, body []byte) (image.Image, frameNotice, error) {
	var n frameNotice
	if err := json.Unmarshal(raw, &n); err != nil {
		return nil, n, fmt.Errorf("frame: %w", err)
	}
	pixels := n.Data
	switch n.Format {
	case formatPNG:
		img, err := png.Decode(bytes.NewReader(n.Data))
		if err != nil {
			return nil, n, fmt.Errorf("frame png: %w", err)
		}
		return img, n, nil
	case formatBinary:
		pixels = body
	case formatRaw:
	default:
		return nil, n, fmt.Errorf("frame format %q", n.Format)
	}
	if n.Width <= 0 || n.Height <= 0 || len(pixels) != n.Width*n.Height*4 {
		return nil, n, fmt.Errorf("frame %s: %d bytes for %dx%d", n.Format, len(pixels), n.Width, n.Height)
	}
	bgraToRGBA(pixels)
	return &image.RGBA{Pix: pixels, Stride: 4 * n.Width, Rect: image.Rect(0, 0, n.Width, n.Height)}, n, nil
}

// bgraToRGBA swaps the blue and red bytes of every pixel in place.
func bgraToRGBA(pix []byte) {
	for ; len(pix) >= 4; pix = pix[4:] {
		v := binary.LittleEndian.Uint32(pix)
		binary.LittleEndian.PutUint32(pix, v&0xff00ff00|v>>16&0xff|v&0xff<<16)
	}
}
