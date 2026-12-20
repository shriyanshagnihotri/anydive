package macos

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"image"
	"image/png"
	"log"
	"sync"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// captureState runs one capture: it decodes frames from the helper and keeps
// delivering the last image at the requested rate while the screen is idle
// (the helper sends only changed frames; the core needs a steady cadence,
// ADR-0007). Images stay in memory (D-11).
type captureState struct {
	ctx     context.Context
	cancel  context.CancelFunc
	params  captureStartParams
	display string
	period  time.Duration
	out     chan targets.Frame
	latest  chan json.RawMessage // newest undecoded frame; older ones are dropped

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
	params := captureStartParams{
		Display: opts.Display, MaxFPS: fps, Format: "png",
		ExcludeApps: opts.ExcludeApps, ExcludeWindows: opts.ExcludeWindows,
	}
	cctx, cancel := context.WithCancel(ctx)
	c := &captureState{
		ctx: cctx, cancel: cancel, params: params,
		period: time.Duration(float64(time.Second) / fps),
		out:    make(chan targets.Frame, 1), latest: make(chan json.RawMessage, 1),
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

// offer hands a frame notification to the decoder, replacing an undecoded one.
func (c *captureState) offer(params json.RawMessage) {
	for {
		select {
		case c.latest <- params:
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
	var lastSent time.Time
	for {
		select {
		case <-c.ctx.Done():
			return
		case raw := <-c.latest:
			img, display, err := decodeFrame(raw)
			if err != nil {
				log.Printf("macos: dropping frame: %v", err)
				continue
			}
			c.setHealthy(true)
			last = img
			c.deliver(targets.Frame{Display: display, CapturedAt: time.Now(), Image: img})
			lastSent = time.Now()
		case now := <-ticker.C:
			// Repeat the last image only while the helper is alive and capturing,
			// so a stalled capture is never reported as fresh.
			if last != nil && c.isHealthy() && now.Sub(lastSent) >= c.period*9/10 {
				c.deliver(targets.Frame{Display: c.display, CapturedAt: now, Image: last})
				lastSent = now
			}
		}
	}
}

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

// decodeFrame turns a frame notification into an image of native pixels.
func decodeFrame(raw json.RawMessage) (image.Image, string, error) {
	var n frameNotice
	if err := json.Unmarshal(raw, &n); err != nil {
		return nil, "", fmt.Errorf("frame: %w", err)
	}
	switch n.Format {
	case "png":
		img, err := png.Decode(bytes.NewReader(n.Data))
		if err != nil {
			return nil, "", fmt.Errorf("frame png: %w", err)
		}
		return img, n.Display, nil
	case "raw":
		if n.Width <= 0 || n.Height <= 0 || len(n.Data) != n.Width*n.Height*4 {
			return nil, "", fmt.Errorf("frame raw: %d bytes for %dx%d", len(n.Data), n.Width, n.Height)
		}
		img := image.NewRGBA(image.Rect(0, 0, n.Width, n.Height))
		for i := 0; i < len(n.Data); i += 4 {
			// BGRA (premultiplied) to RGBA (premultiplied).
			img.Pix[i], img.Pix[i+1], img.Pix[i+2], img.Pix[i+3] = n.Data[i+2], n.Data[i+1], n.Data[i], n.Data[i+3]
		}
		return img, n.Display, nil
	}
	return nil, "", fmt.Errorf("frame format %q", n.Format)
}
