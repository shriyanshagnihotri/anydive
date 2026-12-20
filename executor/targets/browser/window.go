package browser

import (
	"context"
	"encoding/json"

	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/runtime"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// ActionWindow implements targets.WindowTracker (RFC 0002): the browser
// target acts in one tab, so the window is that tab, named by its page
// title, and covers the whole viewport. The app never changes, so the core
// never refuses a command for a focus change here.
func (t *Target) ActionWindow(ctx context.Context) (targets.Window, error) {
	yes := true
	res, err := cdp.Call(ctx, t.tab, runtime.Evaluate, runtime.EvaluateParams{
		Expression: "document.title", ReturnByValue: &yes, Silent: &yes,
	})
	if err != nil {
		return targets.Window{}, err
	}
	var title string
	if res.Result != nil {
		_ = json.Unmarshal(res.Result.Value, &title)
	}
	return targets.Window{
		App: "Chromium", PID: 1, Title: title,
		Bounds: &proto.Region{X: 0, Y: 0, Width: int64(t.opts.Width), Height: int64(t.opts.Height)},
	}, nil
}

var _ targets.WindowTracker = (*Target)(nil)
