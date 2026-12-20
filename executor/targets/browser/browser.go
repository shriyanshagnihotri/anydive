// Package browser is the C-4 target for a Chromium browser driven over the
// Chrome DevTools Protocol (A-4, DR-6).
//
// One tab is the display. Its viewport is fixed (default 1280 x 800) with a
// device scale factor of 1, so frame pixels, display points and CSS pixels are
// the same numbers (D-7). Capture polls screenshots of that tab; input uses
// DevTools input events; readback serves dom, text, accessibility and still.
//
// Defined behaviour for things a page can do on its own (ADR-0011):
//   - JavaScript dialogs: alert and beforeunload are accepted, confirm and
//     prompt are dismissed. The dialog is noted in the command's result detail.
//   - Downloads are denied unless the download-dir option is set.
//   - A new tab or window opened by the display tab is closed and its URL is
//     opened in the display tab instead, so there is always exactly one display.
package browser

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"

	"github.com/chromedp/cdproto/browser"
	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/emulation"
	"github.com/chromedp/cdproto/page"
	"github.com/chromedp/cdproto/runtime"
	"github.com/chromedp/chromedp"
	"github.com/chromedp/chromedp/remote"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// Name is the registry name of this target.
const Name = "browser"

// DisplayID is the id of the single display: the tab.
const DisplayID = "tab"

// startTimeout bounds launching or attaching to the browser.
const startTimeout = 30 * time.Second

func init() {
	targets.Register(Name, func(ctx context.Context, options map[string]string) (targets.Target, error) {
		o, err := ParseOptions(options)
		if err != nil {
			return nil, err
		}
		return New(ctx, o)
	})
}

// Target drives one Chromium tab. It implements targets.Target.
type Target struct {
	opts Options

	// ctx is the chromedp context of the display tab; it lives until Close.
	ctx    context.Context
	cancel context.CancelFunc // cancels tab, browser and allocator
	tab    *chromedp.Target   // cdp.Session of the display tab
	brw    *chromedp.Browser  // cdp.Session of the browser

	human chan targets.Takeover

	// inputMu serialises input so mouse and key state stay consistent.
	inputMu sync.Mutex
	// shotMu keeps screenshots and pointer events apart. When the window's
	// real device pixel ratio differs from the emulated one, Chromium
	// switches to the real ratio while it takes a screenshot, and a pointer
	// event dispatched then is scaled by the ratio between them. start
	// emulates the real ratio so this does not happen; the lock covers a
	// window moved to a screen with another ratio.
	shotMu sync.Mutex

	// ratio is the device pixel ratio the page is emulated at: the window's
	// own (2 on a Retina screen, 1 headless). nativeW x nativeH is the size
	// of a viewport screenshot, the display's native pixels.
	ratio            float64
	nativeW, nativeH int

	mu             sync.Mutex
	held           []string // keys held by hold, in order
	mouseX, mouseY float64
	notes          []string  // dialogs, downloads, popups since the last command
	syntheticUntil time.Time // human-input events before this are ours
	lastEscape     time.Time
	// world is the isolated world readback scripts run in, for worldDoc.
	world    runtime.ExecutionContextID
	worldDoc cdp.LoaderID
	popups   map[string]bool // target ids of popups being redirected

	closeOnce sync.Once
}

var _ targets.Target = (*Target)(nil)

// New launches (or attaches to) Chromium and opens the display tab.
func New(ctx context.Context, o Options) (*Target, error) {
	if ctx == nil {
		ctx = context.Background()
	}
	// The browser must outlive the factory's context; only Close ends it.
	base := context.WithoutCancel(ctx)
	var allocCtx context.Context
	var allocCancel context.CancelFunc
	var ctxOpts []chromedp.ContextOption
	if o.Attach != "" {
		allocCtx, allocCancel = remote.NewAllocator(base, o.Attach)
		// A fresh browser context is an isolated profile inside a shared browser.
		ctxOpts = append(ctxOpts, chromedp.WithNewBrowserContext())
	} else {
		allocCtx, allocCancel = chromedp.NewExecAllocator(base, execOptions(o)...)
	}
	tabCtx, tabCancel := chromedp.NewContext(allocCtx, ctxOpts...)
	t := &Target{
		opts:   o,
		ctx:    tabCtx,
		cancel: func() { tabCancel(); allocCancel() },
		human:  make(chan targets.Takeover, 8),
		popups: map[string]bool{},
	}
	if err := t.start(ctx); err != nil {
		t.cancel()
		return nil, err
	}
	return t, nil
}

// awakeFlags keep a headed window rendering and running timers while it is
// behind other windows or not focused. Without them a canvas the target draws
// on does not paint and popups show late. They are set here, not left to the
// chromedp defaults, so a dependency update cannot drop them.
var awakeFlags = []string{
	"disable-backgrounding-occluded-windows",
	"disable-renderer-backgrounding",
	"disable-background-timer-throttling",
}

// disabledFeatures is the --disable-features list. CalculateNativeWinOcclusion
// is the Windows occlusion tracker (a no-op elsewhere).
const disabledFeatures = "Translate,BlinkGenPropertyTrees,MediaRouter,OptimizationHints,CalculateNativeWinOcclusion"

func execOptions(o Options) []chromedp.ExecAllocatorOption {
	opts := append([]chromedp.ExecAllocatorOption{}, chromedp.DefaultExecAllocatorOptions[:]...)
	if !o.Headless {
		opts = append(opts, chromedp.VisibleWindow, chromedp.Flag("start-maximized", false))
	}
	// Window a little larger than the viewport; the viewport itself is fixed by
	// emulation, so the window size does not change frame geometry.
	opts = append(opts,
		chromedp.WindowSize(o.Width, o.Height+120),
		chromedp.Flag("disable-features", disabledFeatures),
		chromedp.Flag("no-service-autorun", true),
		chromedp.Flag("disable-component-update", true),
		chromedp.Flag("disable-domain-reliability", true),
	)
	for _, f := range awakeFlags {
		opts = append(opts, chromedp.Flag(f, true))
	}
	if o.Chrome != "" {
		opts = append(opts, chromedp.ExecPath(o.Chrome))
	}
	if o.NoSandbox {
		opts = append(opts, chromedp.NoSandbox)
	}
	if o.UserDataDir != "" {
		opts = append(opts, chromedp.UserDataDir(o.UserDataDir))
	}
	return opts
}

// start opens the tab, fixes the viewport, installs event handling and loads
// the start page.
func (t *Target) start(parent context.Context) error {
	sctx, cancel := context.WithTimeout(parent, startTimeout)
	defer cancel()

	// The first Run must use the tab context itself (not a timeout child),
	// because it allocates the browser for that context's lifetime.
	errc := make(chan error, 1)
	go func() {
		errc <- chromedp.Do(t.ctx, chromedp.Func(func(context.Context, *chromedp.Target) error { return nil }))
	}()
	select {
	case err := <-errc:
		if err != nil {
			return fmt.Errorf("browser: start: %w", err)
		}
	case <-sctx.Done():
		return fmt.Errorf("browser: start: %w", sctx.Err())
	}
	c := chromedp.FromContext(t.ctx)
	t.tab, t.brw = c.Target, c.Browser

	t.ratio = t.windowRatio(sctx)
	if err := t.setViewport(sctx); err != nil {
		return err
	}
	if err := t.measureNative(sctx); err != nil {
		return err
	}
	// A headed window we launched starts in front, once, so it renders from
	// the first frame. Attached browsers belong to someone else: left alone.
	if !t.opts.Headless && t.opts.Attach == "" {
		if _, err := cdp.Call(sctx, t.tab, page.BringToFront, cdp.Empty{}); err != nil {
			return fmt.Errorf("browser: bring to front: %w", err)
		}
	}
	if err := t.setupEvents(sctx, c.BrowserContextID); err != nil {
		return err
	}
	if t.opts.URL != "" && t.opts.URL != "about:blank" {
		if err := checkURL(t.opts.URL, t.opts.AllowFile); err != nil {
			return err
		}
		if _, err := t.navigate(sctx, t.opts.URL); err != nil {
			return err
		}
	}
	return nil
}

func (t *Target) setViewport(ctx context.Context) error {
	_, err := cdp.Call(ctx, t.tab, emulation.SetDeviceMetricsOverride, emulation.SetDeviceMetricsOverrideParams{
		Width:             int64(t.opts.Width),
		Height:            int64(t.opts.Height),
		DeviceScaleFactor: t.ratio,
		Mobile:            false,
	})
	if err != nil {
		return fmt.Errorf("browser: set viewport: %w", err)
	}
	return nil
}

// Describe reports one display (the tab) and everything this target supports.
func (t *Target) Describe(context.Context) (targets.Capabilities, error) {
	return targets.Capabilities{
		Target: Name,
		Displays: []proto.Display{{
			ID: DisplayID, Width: int64(t.nativeW), Height: int64(t.nativeH),
			Scale: float64(t.nativeW) / float64(t.opts.Width), Primary: true,
		}},
		Commands: []proto.CommandType{
			proto.CommandTypeMove, proto.CommandTypeClick, proto.CommandTypeDrag, proto.CommandTypeScroll,
			proto.CommandTypePress, proto.CommandTypeHold, proto.CommandTypeRelease, proto.CommandTypeText,
			proto.CommandTypeWait, proto.CommandTypeInspect, proto.CommandTypeLaunch, proto.CommandTypeStop,
		},
		InspectKinds: []proto.InspectKind{
			proto.InspectKindDom, proto.InspectKindText, proto.InspectKindAccessibility, proto.InspectKindStill,
		},
		Overlay:    false,
		HumanInput: t.opts.HumanInput,
	}, nil
}

// Overlay is a no-op: the browser target has no overlay (C-1: ignored by
// targets without one).
func (t *Target) Overlay(context.Context, targets.OverlayUpdate) error { return nil }

// HumanInput reports human mouse and keyboard input in headed mode. It never
// reports the target's own synthetic events.
func (t *Target) HumanInput() <-chan targets.Takeover { return t.human }

// Close releases input and shuts the browser down (or, when attached, closes
// the tab and its browser context). It is safe to call more than once.
func (t *Target) Close() error {
	t.closeOnce.Do(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		_ = t.ReleaseAll(ctx)
		cancel()
		t.cancel()
	})
	return nil
}

// loadWait bounds how long launch waits for the page's load event. A page
// that loads longer still counts as launched (detail says so).
const loadWait = 10 * time.Second

// navigate opens url in the display tab, waits for its load event (bounded by
// loadWait), and returns the browser's navigation error text, if any. A failed
// load (for example an unknown host) still shows Chromium's error page in the
// tab; it is reported in the detail, not as a command failure, because the
// input was delivered (C-3).
func (t *Target) navigate(ctx context.Context, url string) (string, error) {
	lctx, cancel := context.WithTimeout(ctx, loadWait)
	defer cancel()
	// Subscribe before navigating so the load event cannot be missed.
	loads := cdp.Events(lctx, t.tab, page.LoadEventFired)
	res, err := cdp.Call(ctx, t.tab, page.Navigate, page.NavigateParams{URL: url})
	if err != nil {
		return "", fmt.Errorf("browser: navigate: %w", err)
	}
	var detail string
	switch {
	case res.IsDownload:
		return "navigation started a download", nil
	case res.ErrorText != "":
		detail = "navigation error: " + res.ErrorText
	case res.LoaderID == "":
		return "", nil // same-document navigation: no load event follows
	}
	for _, err := range loads {
		if err != nil {
			if ctx.Err() != nil {
				return "", ctx.Err()
			}
			return joinDetail(detail, "page still loading"), nil
		}
		break
	}
	return detail, nil
}

// checkURL allows only web URLs (and file URLs when allowFile). Domain
// allowlisting is the executor core's job (ADR-0002 check 6); this is a second
// layer against schemes that could reach browser internals.
func checkURL(u string, allowFile bool) error {
	lower := strings.ToLower(strings.TrimSpace(u))
	switch {
	case strings.HasPrefix(lower, "http://"), strings.HasPrefix(lower, "https://"), lower == "about:blank":
		return nil
	case strings.HasPrefix(lower, "file://") && allowFile:
		return nil
	}
	scheme, _, _ := strings.Cut(lower, ":")
	return &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: fmt.Sprintf("browser: URL scheme %q is not allowed", scheme)}
}

// note records something the page did on its own (dialog, download, popup);
// the next command result carries it in its detail.
func (t *Target) note(s string) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if len(t.notes) < 16 {
		t.notes = append(t.notes, s)
	}
}

func (t *Target) takeNotes() string {
	t.mu.Lock()
	defer t.mu.Unlock()
	s := strings.Join(t.notes, "; ")
	t.notes = nil
	return s
}

func joinDetail(parts ...string) string {
	var out []string
	for _, p := range parts {
		if p != "" {
			out = append(out, p)
		}
	}
	return strings.Join(out, "; ")
}

// wrapErr turns a CDP error into a C-3 target error, keeping context errors.
func wrapErr(what string, err error) error {
	if err == nil {
		return nil
	}
	if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	var te *targets.Error
	if errors.As(err, &te) {
		return err
	}
	return &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: fmt.Sprintf("browser: %s: %v", what, err)}
}

// downloadBehavior denies downloads unless a directory was configured.
func downloadParams(o Options, bc cdp.BrowserContextID) browser.SetDownloadBehaviorParams {
	events := true
	p := browser.SetDownloadBehaviorParams{Behavior: browser.SetDownloadBehaviorBehaviorDeny, BrowserContextID: bc, EventsEnabled: &events}
	if o.DownloadDir != "" {
		p.Behavior = browser.SetDownloadBehaviorBehaviorAllow
		p.DownloadPath = o.DownloadDir
	}
	return p
}
