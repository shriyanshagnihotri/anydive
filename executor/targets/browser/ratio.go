package browser

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"image"
	"math"

	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/runtime"
)

// windowRatio reads the tab's own device pixel ratio before any emulation:
// 2 for a headed window on a Retina screen, 1 headless. The page is then
// emulated at that ratio, so Chromium never has to switch ratios to take a
// screenshot. A switch is visible to the page: canvas apps such as
// Excalidraw that size their canvas by devicePixelRatio then render at
// twice the size, and input sent meanwhile lands scaled. Anything unusable
// reads as 1.
func (t *Target) windowRatio(ctx context.Context) float64 {
	yes := true
	res, err := cdp.Call(ctx, t.tab, runtime.Evaluate, runtime.EvaluateParams{Expression: "devicePixelRatio", ReturnByValue: &yes})
	if err != nil || res.Result == nil || res.ExceptionDetails != nil {
		return 1
	}
	var r float64
	if json.Unmarshal(res.Result.Value, &r) != nil || math.IsNaN(r) || r < 1 || r > 4 {
		return 1
	}
	return math.Round(r*100) / 100
}

// measureNative takes one viewport screenshot and records its size: the
// display's native pixels, exactly as every captured frame will be.
func (t *Target) measureNative(ctx context.Context) error {
	b, err := t.screenshot(ctx, nil)
	if err != nil {
		return fmt.Errorf("browser: first screenshot: %w", err)
	}
	cfg, _, err := image.DecodeConfig(bytes.NewReader(b))
	if err != nil {
		return fmt.Errorf("browser: first screenshot: %w", err)
	}
	t.nativeW, t.nativeH = cfg.Width, cfg.Height
	return nil
}
