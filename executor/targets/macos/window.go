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
		w.Display, w.Bounds = t.localBounds(*r.Bounds)
	}
	return w, nil
}

// activateParams is the C-5 `window.activate` request (RFC 0011).
type activateParams struct {
	PID int64 `json:"pid"`
}

// ActivateWindow implements targets.WindowActivator: the helper brings the
// app to the front and raises its main window, without input events.
func (t *Target) ActivateWindow(ctx context.Context, pid int64) error {
	return t.call(ctx, "window.activate", activateParams{PID: pid}, nil)
}

// localBounds finds the display holding most of the window and returns its
// id and the window in that display's points, clipped to it. The id is empty
// when the window is on no known display.
func (t *Target) localBounds(b pointBox) (string, *proto.Region) {
	t.mu.Lock()
	displays := append([]DisplayGeometry(nil), t.desc.Displays...)
	t.mu.Unlock()
	best, bestArea := -1, 0.0
	var box [4]float64
	for i, d := range displays {
		x0, y0 := math.Max(b.X, d.X), math.Max(b.Y, d.Y)
		x1, y1 := math.Min(b.X+b.Width, d.X+d.WidthPoints), math.Min(b.Y+b.Height, d.Y+d.HeightPoints)
		if x1-x0 < 1 || y1-y0 < 1 {
			continue
		}
		if area := (x1 - x0) * (y1 - y0); area > bestArea {
			best, bestArea, box = i, area, [4]float64{x0 - d.X, y0 - d.Y, x1 - x0, y1 - y0}
		}
	}
	if best < 0 {
		return "", nil
	}
	return displays[best].ID, &proto.Region{X: int64(box[0]), Y: int64(box[1]), Width: int64(box[2]), Height: int64(box[3])}
}
