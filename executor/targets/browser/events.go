package browser

import (
	"context"
	"encoding/json"
	"fmt"
	"time"

	"github.com/chromedp/cdproto/browser"
	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/page"
	"github.com/chromedp/cdproto/runtime"
	"github.com/chromedp/cdproto/target"
	"github.com/chromedp/chromedp"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

const (
	humanBinding = "__anydiveHuman"
	// syntheticGrace is how long after our own input events we still treat
	// page input events as ours.
	syntheticGrace = 300 * time.Millisecond
	// stopKeyWindow: Escape twice within this window is the stop key (DR-6).
	stopKeyWindow = time.Second
	// popupWait is how long a blank popup may take to get its URL.
	popupWait = 3 * time.Second
)

// humanScript reports trusted mouse, wheel and key input to the binding. It
// runs in every document of the display tab.
const humanScript = `(() => {
  if (window.__anydiveHumanInstalled) return;
  window.__anydiveHumanInstalled = true;
  const send = (t, k) => { try { window.` + humanBinding + `(JSON.stringify({t: t, k: k || ""})); } catch (e) {} };
  window.addEventListener("mousedown", e => { if (e.isTrusted) send("mouse"); }, true);
  window.addEventListener("wheel", e => { if (e.isTrusted) send("mouse"); }, {capture: true, passive: true});
  window.addEventListener("keydown", e => { if (e.isTrusted) send("keyboard", e.key); }, true);
})();`

// setupEvents installs dialog, download, popup and human-input handling.
func (t *Target) setupEvents(ctx context.Context, bc cdp.BrowserContextID) error {
	if _, err := cdp.Call(ctx, t.brw, browser.SetDownloadBehavior, downloadParams(t.opts, bc)); err != nil {
		return fmt.Errorf("browser: download behaviour: %w", err)
	}
	info, err := cdp.Call(ctx, t.brw, target.GetTargetInfo, target.GetTargetInfoParams{TargetID: t.tab.TargetID})
	if err != nil {
		return fmt.Errorf("browser: tab info: %w", err)
	}
	myContext := info.TargetInfo.BrowserContextID
	if _, err := cdp.Call(ctx, t.brw, target.SetDiscoverTargets, target.SetDiscoverTargetsParams{Discover: true}); err != nil {
		return fmt.Errorf("browser: discover targets: %w", err)
	}
	// Listener funcs run on chromedp's read loop: they must not block or call
	// CDP, so real work goes to goroutines.
	if err := chromedp.ListenBrowser(t.ctx, func(ev any) {
		switch e := ev.(type) {
		case *target.EventTargetCreated:
			t.onTarget(e.TargetInfo, myContext, true)
		case *target.EventTargetInfoChanged:
			t.onTarget(e.TargetInfo, myContext, false)
		case *browser.EventDownloadWillBegin:
			if t.opts.DownloadDir == "" {
				t.note(fmt.Sprintf("download of %q denied", e.SuggestedFilename))
			} else {
				t.note(fmt.Sprintf("download of %q saved to the download directory", e.SuggestedFilename))
			}
		}
	}); err != nil {
		return fmt.Errorf("browser: listen browser: %w", err)
	}
	if err := chromedp.Listen(t.ctx, func(ev any) {
		switch e := ev.(type) {
		case *page.EventJavascriptDialogOpening:
			go t.onDialog(e)
		case *runtime.EventBindingCalled:
			if e.Name == humanBinding {
				t.onHuman(e.Payload)
			}
		}
	}); err != nil {
		return fmt.Errorf("browser: listen tab: %w", err)
	}
	if !t.opts.HumanInput {
		return nil
	}
	if _, err := cdp.Call(ctx, t.tab, runtime.AddBinding, runtime.AddBindingParams{Name: humanBinding}); err != nil {
		return fmt.Errorf("browser: human-input binding: %w", err)
	}
	now := true
	if _, err := cdp.Call(ctx, t.tab, page.AddScriptToEvaluateOnNewDocument, page.AddScriptToEvaluateOnNewDocumentParams{
		Source: humanScript, RunImmediately: &now,
	}); err != nil {
		return fmt.Errorf("browser: human-input script: %w", err)
	}
	return nil
}

// onDialog applies the defined dialog behaviour: accept alert and
// beforeunload, dismiss confirm and prompt.
func (t *Target) onDialog(e *page.EventJavascriptDialogOpening) {
	accept := e.Type == page.DialogTypeAlert || e.Type == page.DialogTypeBeforeunload
	ctx, cancel := context.WithTimeout(t.ctx, 5*time.Second)
	defer cancel()
	_, err := cdp.Call(ctx, t.tab, page.HandleJavaScriptDialog, page.HandleJavaScriptDialogParams{Accept: accept})
	verb := "dismissed"
	if accept {
		verb = "accepted"
	}
	if err != nil {
		verb = "could not be handled: " + err.Error()
	}
	t.note(fmt.Sprintf("%s dialog %q %s", e.Type, truncate(e.Message, 200), verb))
}

// onTarget redirects popups: a new page in our browser context other than the
// display is closed and its URL opened in the display tab.
func (t *Target) onTarget(info *target.Info, myContext cdp.BrowserContextID, created bool) {
	if info == nil || info.Type != "page" || info.TargetID == t.tab.TargetID || info.BrowserContextID != myContext {
		return
	}
	id := string(info.TargetID)
	blank := info.URL == "" || info.URL == "about:blank"
	t.mu.Lock()
	pending, seen := t.popups[id]
	if !seen {
		if !created {
			t.mu.Unlock()
			return
		}
		t.popups[id] = true
		pending = true
		if blank {
			// Wait for the URL (targetInfoChanged); close it blank if none comes.
			t.mu.Unlock()
			time.AfterFunc(popupWait, func() { t.finishPopup(info.TargetID, "") })
			return
		}
	}
	t.mu.Unlock()
	if pending && !blank {
		go t.finishPopup(info.TargetID, info.URL)
	}
}

func (t *Target) finishPopup(id target.ID, url string) {
	t.mu.Lock()
	if !t.popups[string(id)] {
		t.mu.Unlock()
		return
	}
	t.popups[string(id)] = false
	t.mu.Unlock()
	ctx, cancel := context.WithTimeout(t.ctx, 10*time.Second)
	defer cancel()
	_, _ = cdp.Call(ctx, t.brw, target.CloseTarget, target.CloseTargetParams{TargetID: id})
	if url == "" {
		t.note("blank new tab closed")
		return
	}
	if err := checkURL(url, t.opts.AllowFile); err != nil {
		t.note(fmt.Sprintf("new tab for %q closed: %v", truncate(url, 200), err))
		return
	}
	detail, err := t.navigate(ctx, url)
	if err != nil {
		t.note(fmt.Sprintf("new tab for %q closed; opening it in the display failed: %v", truncate(url, 200), err))
		return
	}
	t.note(joinDetail(fmt.Sprintf("new tab for %q opened in the display tab instead", truncate(url, 200)), detail))
}

// onHuman turns a trusted page input event into a takeover unless it was ours.
func (t *Target) onHuman(payload string) {
	var p struct {
		T string `json:"t"`
		K string `json:"k"`
	}
	if json.Unmarshal([]byte(payload), &p) != nil {
		return
	}
	now := time.Now()
	t.mu.Lock()
	if now.Before(t.syntheticUntil) {
		t.mu.Unlock()
		return
	}
	kind := proto.TakeoverKindMouse
	if p.T == "keyboard" {
		kind = proto.TakeoverKindKeyboard
		if p.K == "Escape" {
			if now.Sub(t.lastEscape) <= stopKeyWindow {
				kind = proto.TakeoverKindStopKey
				t.lastEscape = time.Time{}
			} else {
				t.lastEscape = now
			}
		}
	}
	t.mu.Unlock()
	select {
	case t.human <- targets.Takeover{Kind: kind, At: now}:
	default: // the core already has unread takeovers; it pauses on the first.
	}
}

// beginSynthetic marks the start of our own input; endSynthetic its end plus
// a grace period, so the page's echo of our events is not a takeover.
func (t *Target) beginSynthetic() {
	t.mu.Lock()
	t.syntheticUntil = time.Now().Add(24 * time.Hour)
	t.mu.Unlock()
}

func (t *Target) endSynthetic() {
	t.mu.Lock()
	t.syntheticUntil = time.Now().Add(syntheticGrace)
	t.mu.Unlock()
}

func truncate(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n]) + "…"
}
