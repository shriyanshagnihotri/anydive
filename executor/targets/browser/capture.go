package browser

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"image"
	"image/jpeg"
	"image/png"
	"time"

	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/page"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

const (
	// defaultFPS applies when the core asks for no particular rate.
	defaultFPS = 4.0
	// maxFPS caps polling; screenshots of a 1280 x 800 tab take tens of ms.
	maxFPS = 15.0
	// shotTimeout bounds one screenshot. A tab blocked by a dialog or a busy
	// page simply delivers no frame; the core then sees capture stall.
	shotTimeout = 2 * time.Second
)

// StartCapture polls screenshots of the display tab at up to opts.MaxFPS and
// delivers them as raw frames, including frames identical to the last one, so
// the core can vouch for freshness (ADR-0002). Change detection, scaling and
// encoding are the core's. The channel closes when ctx ends or on Close.
// ExcludeApps and ExcludeWindows do not apply: the tab shows only the page.
func (t *Target) StartCapture(ctx context.Context, opts targets.CaptureOptions) (<-chan targets.Frame, error) {
	if opts.Display != "" && opts.Display != DisplayID {
		return nil, &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: fmt.Sprintf("browser: unknown display %q", opts.Display)}
	}
	fps := opts.MaxFPS
	if fps <= 0 {
		fps = defaultFPS
	}
	fps = min(fps, maxFPS)
	interval := time.Duration(float64(time.Second) / fps)

	// Fail fast if the first screenshot does not work at all.
	first, err := t.screenshot(ctx, nil)
	if err != nil {
		return nil, wrapErr("capture", err)
	}
	ch := make(chan targets.Frame, 1)
	go func() {
		defer close(ch)
		var lastBytes []byte
		var lastImg image.Image
		deliver := func(b []byte, at time.Time) bool {
			img := lastImg
			if !bytes.Equal(b, lastBytes) {
				dec, err := decode(b, t.opts.CaptureFormat)
				if err != nil {
					return true // skip a frame that does not decode
				}
				img, lastImg, lastBytes = dec, dec, b
			}
			select {
			case ch <- targets.Frame{Display: DisplayID, CapturedAt: at, Image: img}:
			case <-ctx.Done():
				return false
			case <-t.ctx.Done():
				return false
			}
			return true
		}
		if !deliver(first, time.Now()) {
			return
		}
		tick := time.NewTicker(interval)
		defer tick.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-t.ctx.Done():
				return
			case <-tick.C:
			}
			at := time.Now()
			b, err := t.screenshot(ctx, nil)
			if err != nil {
				if errors.Is(err, context.Canceled) && (ctx.Err() != nil || t.ctx.Err() != nil) {
					return
				}
				continue
			}
			if !deliver(b, at) {
				return
			}
		}
	}()
	return ch, nil
}

// screenshot captures the viewport, or clip (CSS pixels) when given.
func (t *Target) screenshot(ctx context.Context, clip *page.Viewport) ([]byte, error) {
	sctx, cancel := context.WithTimeout(ctx, shotTimeout)
	defer cancel()
	p := page.CaptureScreenshotParams{Format: page.CaptureScreenshotFormatPng, Clip: clip}
	if t.opts.CaptureFormat == "jpeg" && clip == nil {
		q := int64(90)
		p.Format, p.Quality = page.CaptureScreenshotFormatJpeg, &q
	}
	speed := true
	p.OptimizeForSpeed = &speed
	t.shotMu.Lock()
	defer t.shotMu.Unlock()
	res, err := cdp.Call(sctx, t.tab, page.CaptureScreenshot, p)
	if err != nil {
		return nil, err
	}
	return res.Data, nil
}

func decode(b []byte, format string) (image.Image, error) {
	if format == "jpeg" {
		return jpeg.Decode(bytes.NewReader(b))
	}
	return png.Decode(bytes.NewReader(b))
}
