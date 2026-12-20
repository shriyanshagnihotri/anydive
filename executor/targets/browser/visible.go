package browser

import (
	"context"
	"encoding/json"
	"time"

	"github.com/chromedp/cdproto/browser"
	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/page"
)

// visibleWait bounds how long ensureVisible waits for a shown window to
// render again.
const visibleWait = 3 * time.Second

// ensureVisible brings a hidden headed window back before input. Chromium
// stops rendering a page whose window is minimized or whose app is hidden,
// whatever the launch flags; input to it then waits for a frame that never
// comes, and canvases do not paint. A window that is only behind other
// windows stays visible (see awakeFlags) and is left where it is. Headless
// tabs are always visible; attached browsers belong to someone else.
func (t *Target) ensureVisible(ctx context.Context) {
	if t.opts.Headless || t.opts.Attach != "" || !t.hidden(ctx) {
		return
	}
	if win, err := cdp.Call(ctx, t.brw, browser.GetWindowForTarget, browser.GetWindowForTargetParams{TargetID: t.tab.TargetID}); err == nil &&
		win.Bounds != nil && win.Bounds.WindowState == browser.WindowStateMinimized {
		_, _ = cdp.Call(ctx, t.brw, browser.SetWindowBounds, browser.SetWindowBoundsParams{
			WindowID: win.WindowID, Bounds: &browser.Bounds{WindowState: browser.WindowStateNormal},
		})
	}
	_, _ = cdp.Call(ctx, t.tab, page.BringToFront, cdp.Empty{})
	deadline := time.Now().Add(visibleWait)
	for t.hidden(ctx) {
		if time.Now().After(deadline) || sleep(ctx, 50*time.Millisecond) != nil {
			t.note("browser window is hidden or minimized and did not come back; input may not render")
			return
		}
	}
	t.note("browser window was hidden or minimized; brought it to the front")
}

// hidden reports whether the page says it is not visible.
func (t *Target) hidden(ctx context.Context) bool {
	res, err := t.evalIsolated(ctx, "document.visibilityState")
	if err != nil || res.Result == nil {
		return false
	}
	var state string
	return json.Unmarshal(res.Result.Value, &state) == nil && state == "hidden"
}
