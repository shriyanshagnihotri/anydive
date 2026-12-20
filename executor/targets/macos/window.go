package macos

import (
	"context"
	"math"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// windowResult is the C-5 `window` reply: the frontmost app and its focused
// window, bounds in global points (RFC 0002).
type windowResult struct {
	PID            int64     `json:"pid"`
	App            string    `json:"app"`
	Title          string    `json:"title,omitempty"`
	Bounds         *pointBox `json:"bounds,omitempty"`
	ActivatedMsAgo *int64    `json:"activated_ms_ago,omitempty"`
}

type pointBox struct {
	X      float64 `json:"x"`
	Y      float64 `json:"y"`
	Width  float64 `json:"width"`
	Height float64 `json:"height"`
}

// ActionWindow implements targets.WindowTracker.
func (t *Target) ActionWindow(ctx context.Context) (targets.Window, error) {
	var r windowResult
	asked := time.Now()
	if err := t.call(ctx, "window", struct{}{}, &r); err != nil {
		return targets.Window{}, err
	}
	w := targets.Window{App: r.App, PID: r.PID, Title: r.Title}
	if r.ActivatedMsAgo != nil {
		w.ActivatedAt = asked.Add(-time.Duration(*r.ActivatedMsAgo) * time.Millisecond)
	}
	if r.Bounds != nil {
		w.Bounds = t.localBounds(*r.Bounds)
	}
	return w, nil
}

// localBounds converts global points to points of the captured display,
// clipped to it; nil when the window is not on that display.
func (t *Target) localBounds(b pointBox) *proto.Region {
	t.mu.Lock()
	id := t.display
	displays := t.desc.Displays
	t.mu.Unlock()
	var d *DisplayGeometry
	for i := range displays {
		if displays[i].ID == id || (id == "" && displays[i].Primary) {
			d = &displays[i]
		}
	}
	if d == nil {
		return nil
	}
	x0, y0 := math.Max(b.X, d.X), math.Max(b.Y, d.Y)
	x1, y1 := math.Min(b.X+b.Width, d.X+d.WidthPoints), math.Min(b.Y+b.Height, d.Y+d.HeightPoints)
	if x1-x0 < 1 || y1-y0 < 1 {
		return nil
	}
	return &proto.Region{X: int64(x0 - d.X), Y: int64(y0 - d.Y), Width: int64(x1 - x0), Height: int64(y1 - y0)}
}
