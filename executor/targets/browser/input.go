package browser

import (
	"context"
	"fmt"
	"math"
	"runtime"
	"slices"
	"time"

	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/input"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

const (
	// defaultMoveMs is the animated move time in interactive headed sessions (DR-6).
	defaultMoveMs = 100
	moveStep      = 16 * time.Millisecond
	maxWaitMs     = 10000
)

// Do performs one C-2 command on the display tab. Coordinates are display
// points, which equal CSS pixels of the fixed viewport. It is safe to cancel:
// every DevTools call honours ctx, and ReleaseAll undoes held input.
func (t *Target) Do(ctx context.Context, cmd targets.Command) (targets.Outcome, error) {
	t.inputMu.Lock()
	defer t.inputMu.Unlock()
	t.beginSynthetic()
	defer t.endSynthetic()

	switch cmd.Type {
	case proto.CommandTypeWait, proto.CommandTypeStop:
	default:
		t.ensureVisible(ctx)
	}
	detail, err := t.do(ctx, cmd)
	out := targets.Outcome{Detail: joinDetail(detail, t.takeNotes()), HeldKeys: t.heldKeys()}
	return out, wrapErr(string(cmd.Type), err)
}

func (t *Target) do(ctx context.Context, cmd targets.Command) (string, error) {
	animate := cmd.Interactive && !t.opts.Headless
	switch a := cmd.Args.(type) {
	case *proto.MoveArgs:
		ms := int64(0)
		if animate {
			ms = defaultMoveMs
			if a.DurationMs != nil {
				ms = *a.DurationMs
			}
		}
		return "", t.moveTo(ctx, float64(a.X), float64(a.Y), ms)
	case *proto.ClickArgs:
		return "", t.click(ctx, a, animate)
	case *proto.DragArgs:
		return "", t.drag(ctx, a)
	case *proto.ScrollArgs:
		if err := t.moveTo(ctx, float64(a.X), float64(a.Y), 0); err != nil {
			return "", err
		}
		return "", t.wheel(ctx, float64(a.Dx), float64(a.Dy))
	case *proto.PressArgs:
		return "", t.press(ctx, a.Keys)
	case *proto.HoldArgs:
		return "", t.hold(ctx, a.Key)
	case *proto.ReleaseArgs:
		return "", t.release(ctx, a.Key)
	case *proto.TextArgs:
		return "", t.typeText(ctx, a.Text)
	case *proto.WaitArgs:
		return "", sleep(ctx, time.Duration(min(max(a.Ms, 0), maxWaitMs))*time.Millisecond)
	case *proto.LaunchArgs:
		return t.launch(ctx, a)
	case *proto.StopArgs:
		return "", nil
	}
	return "", &targets.Error{Code: proto.ResultErrorCodeUnsupported, Detail: fmt.Sprintf("browser: command %q with args %T", cmd.Type, cmd.Args)}
}

func (t *Target) launch(ctx context.Context, a *proto.LaunchArgs) (string, error) {
	if a.URL != nil {
		if err := checkURL(*a.URL, t.opts.AllowFile); err != nil {
			return "", err
		}
		return t.navigate(ctx, *a.URL)
	}
	// The browser target has one app, the browser, and it is already in front.
	// The core has checked the app against the allow list (ADR-0002, check 6).
	return "browser target has no apps; the display tab stays in front", nil
}

// ReleaseAll lifts every held key and mouse button. It clears the state even
// when the browser no longer answers, so it always succeeds.
func (t *Target) ReleaseAll(ctx context.Context) error {
	t.inputMu.Lock()
	defer t.inputMu.Unlock()
	t.beginSynthetic()
	defer t.endSynthetic()
	t.mu.Lock()
	held := slices.Clone(t.held)
	t.held = nil
	t.mu.Unlock()
	for i := len(held) - 1; i >= 0; i-- {
		if d, err := lookupKey(held[i]); err == nil {
			_ = t.key(ctx, input.DispatchKeyEventTypeKeyUp, d, 0, "")
		}
	}
	// A mouseReleased with no button down is harmless.
	for _, b := range []input.MouseButton{input.MouseButtonLeft, input.MouseButtonRight, input.MouseButtonMiddle} {
		_ = t.mouse(ctx, input.DispatchMouseEventTypeMouseReleased, b, 1, nil)
	}
	return nil
}

func (t *Target) heldKeys() []string {
	t.mu.Lock()
	defer t.mu.Unlock()
	out := slices.Clone(t.held)
	if out == nil {
		out = []string{}
	}
	return out
}

// heldMods is the modifier bits of keys held by hold.
func (t *Target) heldMods() int64 {
	var m int64
	for _, k := range t.heldKeys() {
		if d, err := lookupKey(k); err == nil {
			m |= d.Mod
		}
	}
	return m
}

func (t *Target) mouse(ctx context.Context, typ input.DispatchMouseEventType, b input.MouseButton, clicks int64, edit func(*input.DispatchMouseEventParams)) error {
	t.mu.Lock()
	x, y := t.mouseX, t.mouseY
	t.mu.Unlock()
	p := input.DispatchMouseEventParams{Type: typ, X: x, Y: y, Button: b, ClickCount: clicks, Modifiers: t.heldMods()}
	if typ == input.DispatchMouseEventTypeMousePressed {
		p.Buttons = buttonMask(b)
	}
	if edit != nil {
		edit(&p)
	}
	t.shotMu.Lock()
	defer t.shotMu.Unlock()
	_, err := cdp.Call(ctx, t.tab, input.DispatchMouseEvent, p)
	return err
}

// wheelParams always sends both deltas; the generated params type omits zero
// values, which Chromium rejects for mouseWheel.
type wheelParams struct {
	Type      input.DispatchMouseEventType `json:"type"`
	X         float64                      `json:"x"`
	Y         float64                      `json:"y"`
	DeltaX    float64                      `json:"deltaX"`
	DeltaY    float64                      `json:"deltaY"`
	Modifiers int64                        `json:"modifiers"`
}

var dispatchWheel = cdp.Command[wheelParams, cdp.Empty]{Method: input.CommandDispatchMouseEvent}

func (t *Target) wheel(ctx context.Context, dx, dy float64) error {
	t.mu.Lock()
	x, y := t.mouseX, t.mouseY
	t.mu.Unlock()
	t.shotMu.Lock()
	defer t.shotMu.Unlock()
	_, err := cdp.Call(ctx, t.tab, dispatchWheel, wheelParams{
		Type: input.DispatchMouseEventTypeMouseWheel, X: x, Y: y, DeltaX: dx, DeltaY: dy, Modifiers: t.heldMods(),
	})
	return err
}

func buttonMask(b input.MouseButton) int64 {
	switch b {
	case input.MouseButtonLeft:
		return 1
	case input.MouseButtonRight:
		return 2
	case input.MouseButtonMiddle:
		return 4
	}
	return 0
}

func cdpButton(b *proto.MouseButton) input.MouseButton {
	if b == nil {
		return input.MouseButtonLeft
	}
	switch *b {
	case proto.MouseButtonRight:
		return input.MouseButtonRight
	case proto.MouseButtonMiddle:
		return input.MouseButtonMiddle
	}
	return input.MouseButtonLeft
}

// moveTo moves the pointer, in steps over ms milliseconds when ms > 0.
// pressed is the button held during a drag (MouseButtonNone otherwise).
func (t *Target) moveTo(ctx context.Context, x, y float64, ms int64) error {
	return t.moveWith(ctx, x, y, ms, input.MouseButtonNone)
}

func (t *Target) moveWith(ctx context.Context, x, y float64, ms int64, pressed input.MouseButton) error {
	t.mu.Lock()
	x0, y0 := t.mouseX, t.mouseY
	t.mu.Unlock()
	steps := 1
	if ms > 0 {
		steps = max(1, int(math.Round(float64(ms)/float64(moveStep.Milliseconds()))))
	}
	for i := 1; i <= steps; i++ {
		f := float64(i) / float64(steps)
		px, py := x0+(x-x0)*f, y0+(y-y0)*f
		t.mu.Lock()
		t.mouseX, t.mouseY = px, py
		t.mu.Unlock()
		err := t.mouse(ctx, input.DispatchMouseEventTypeMouseMoved, pressed, 0, func(p *input.DispatchMouseEventParams) {
			p.Buttons = buttonMask(pressed)
		})
		if err != nil {
			return err
		}
		if i < steps {
			if err := sleep(ctx, moveStep); err != nil {
				return err
			}
		}
	}
	return nil
}

func (t *Target) click(ctx context.Context, a *proto.ClickArgs, animate bool) error {
	x, y := float64(a.X), float64(a.Y)
	t.mu.Lock()
	moved := t.mouseX != x || t.mouseY != y
	t.mu.Unlock()
	if moved {
		ms := int64(0)
		if animate {
			ms = defaultMoveMs
		}
		if err := t.moveTo(ctx, x, y, ms); err != nil {
			return err
		}
	}
	count := int64(1)
	if a.Count != nil {
		count = min(max(*a.Count, 1), 3)
	}
	b := cdpButton(a.Button)
	extra := modifierBits(a.Modifiers)
	withMods := func(p *input.DispatchMouseEventParams) { p.Modifiers |= extra }
	for i := int64(1); i <= count; i++ {
		if err := t.mouse(ctx, input.DispatchMouseEventTypeMousePressed, b, i, withMods); err != nil {
			return err
		}
		if err := t.mouse(ctx, input.DispatchMouseEventTypeMouseReleased, b, i, withMods); err != nil {
			return err
		}
	}
	return nil
}

// drag presses at from, sends every move of targets.DragPlan with the button
// held (buttons mask set on each), then releases at to (RFC 0009). Canvas
// apps draw from the pointermove events between pointerdown and pointerup,
// so a drag never jumps straight from press to release.
func (t *Target) drag(ctx context.Context, a *proto.DragArgs) error {
	b := cdpButton(a.Button)
	if err := t.moveTo(ctx, float64(a.From.X), float64(a.From.Y), 0); err != nil {
		return err
	}
	if err := t.mouse(ctx, input.DispatchMouseEventTypeMousePressed, b, 1, nil); err != nil {
		return err
	}
	// Release even when the moves are cancelled, so no button stays down.
	err := t.dragMoves(ctx, targets.DragPlan(a), b)
	if err == nil {
		// Canvas apps take pointer moves on animation frames: let the page
		// render the last move before the release, or the stroke ends short.
		t.settle(ctx)
	}
	rctx := ctx
	if err != nil {
		var cancel context.CancelFunc
		rctx, cancel = context.WithTimeout(context.WithoutCancel(ctx), time.Second)
		defer cancel()
	}
	if rerr := t.mouse(rctx, input.DispatchMouseEventTypeMouseReleased, b, 1, nil); err == nil {
		err = rerr
	}
	if err == nil {
		// And let it finish the stroke before the next input: a press that
		// comes in the same frame as this release can join the two strokes.
		t.settle(ctx)
	}
	return err
}

// settleFrames is the JavaScript that resolves after two animation frames.
const settleFrames = `new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(1))))`

// settleMax bounds settle when the page does not render (hidden tab).
const settleMax = 150 * time.Millisecond

// settle waits until the page has rendered twice, at most settleMax. It is
// best effort: errors only end the wait.
func (t *Target) settle(ctx context.Context) {
	sctx, cancel := context.WithTimeout(ctx, settleMax)
	defer cancel()
	_, _ = t.evalIsolatedWith(sctx, settleFrames, true)
}

// dragMoves sends the planned moves, each at its time after now.
func (t *Target) dragMoves(ctx context.Context, plan []targets.DragSample, b input.MouseButton) error {
	start := time.Now()
	held := func(p *input.DispatchMouseEventParams) { p.Buttons = buttonMask(b) }
	for _, s := range plan {
		if d := s.At - time.Since(start); d > 0 {
			if err := sleep(ctx, d); err != nil {
				return err
			}
		}
		t.mu.Lock()
		t.mouseX, t.mouseY = s.X, s.Y
		t.mu.Unlock()
		if err := t.mouse(ctx, input.DispatchMouseEventTypeMouseMoved, b, 0, held); err != nil {
			return err
		}
	}
	return nil
}

// key sends one key event. mods are the modifier bits in effect.
func (t *Target) key(ctx context.Context, typ input.DispatchKeyEventType, d keyDef, mods int64, text string) error {
	p := input.DispatchKeyEventParams{
		Type: typ, Key: d.Key, Code: d.Code, WindowsVirtualKeyCode: d.VK, NativeVirtualKeyCode: d.VK,
		Modifiers: mods, Text: text, UnmodifiedText: text,
	}
	if typ != input.DispatchKeyEventTypeKeyUp && runtime.GOOS == "darwin" {
		p.Commands = macEditCommands(d.Key, mods)
	}
	_, err := cdp.Call(ctx, t.tab, input.DispatchKeyEvent, p)
	return err
}

// keyDown presses d with the modifiers already down. Keys that type text do
// so unless ctrl, meta or alt is down (then they are shortcuts).
func (t *Target) keyDown(ctx context.Context, d keyDef, mods int64) error {
	text := d.Text
	if mods&modShift != 0 && len([]rune(text)) == 1 {
		text = string(shiftRune([]rune(text)[0]))
	}
	if mods&(modCtrl|modMeta|modAlt) != 0 {
		text = ""
	}
	typ := input.DispatchKeyEventTypeRawKeyDown
	if text != "" {
		typ = input.DispatchKeyEventTypeKeyDown
	}
	dd := d
	if text != "" && d.Mod == 0 && len([]rune(d.Key)) == 1 {
		dd.Key = text
	}
	return t.key(ctx, typ, dd, mods, text)
}

var shifted = map[rune]rune{
	'1': '!', '2': '@', '3': '#', '4': '$', '5': '%', '6': '^', '7': '&', '8': '*', '9': '(', '0': ')',
	'-': '_', '=': '+', '[': '{', ']': '}', '\\': '|', ';': ':', '\'': '"', ',': '<', '.': '>', '/': '?', '`': '~',
}

func shiftRune(r rune) rune {
	if r >= 'a' && r <= 'z' {
		return r - 'a' + 'A'
	}
	if s, ok := shifted[r]; ok {
		return s
	}
	return r
}

// press sends keys down in order and up in reverse (C-2).
func (t *Target) press(ctx context.Context, keys []string) error {
	defs := make([]keyDef, len(keys))
	for i, k := range keys {
		d, err := lookupKey(k)
		if err != nil {
			return err
		}
		defs[i] = d
	}
	mods := t.heldMods()
	down := 0
	var err error
	for _, d := range defs {
		mods |= d.Mod
		if err = t.keyDown(ctx, d, mods); err != nil {
			break
		}
		down++
	}
	// Always lift what went down, even after a cancel.
	uctx := ctx
	if err != nil {
		var cancel context.CancelFunc
		uctx, cancel = context.WithTimeout(context.WithoutCancel(ctx), time.Second)
		defer cancel()
	}
	for i := down - 1; i >= 0; i-- {
		uerr := t.key(uctx, input.DispatchKeyEventTypeKeyUp, defs[i], mods, "")
		mods &^= defs[i].Mod
		if err == nil {
			err = uerr
		}
	}
	return err
}

func (t *Target) hold(ctx context.Context, name string) error {
	d, err := lookupKey(name)
	if err != nil {
		return err
	}
	t.mu.Lock()
	already := slices.Contains(t.held, name)
	t.mu.Unlock()
	if already {
		return nil
	}
	if err := t.keyDown(ctx, d, t.heldMods()|d.Mod); err != nil {
		return err
	}
	t.mu.Lock()
	t.held = append(t.held, name)
	t.mu.Unlock()
	return nil
}

func (t *Target) release(ctx context.Context, name string) error {
	t.mu.Lock()
	i := slices.Index(t.held, name)
	t.mu.Unlock()
	if i < 0 {
		return nil // releasing a key that is not held succeeds (C-2)
	}
	d, err := lookupKey(name)
	if err != nil {
		return err
	}
	mods := t.heldMods()
	t.mu.Lock()
	t.held = slices.Delete(t.held, i, i+1)
	t.mu.Unlock()
	return t.key(ctx, input.DispatchKeyEventTypeKeyUp, d, mods&^d.Mod, "")
}

// typeText types each character as a key press, so pages see keydown, input
// and keyup like real typing. It stops between characters when ctx ends.
func (t *Target) typeText(ctx context.Context, s string) error {
	mods := t.heldMods() & modShift
	for _, r := range s {
		if err := ctx.Err(); err != nil {
			return err
		}
		if r == '\r' {
			continue
		}
		d := runeKey(r)
		text := d.Text
		typ := input.DispatchKeyEventTypeKeyDown
		if text == "" {
			typ = input.DispatchKeyEventTypeRawKeyDown
		}
		if err := t.key(ctx, typ, d, mods, text); err != nil {
			return err
		}
		if err := t.key(ctx, input.DispatchKeyEventTypeKeyUp, d, mods, ""); err != nil {
			return err
		}
	}
	return nil
}

func sleep(ctx context.Context, d time.Duration) error {
	if d <= 0 {
		return ctx.Err()
	}
	tm := time.NewTimer(d)
	defer tm.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-tm.C:
		return nil
	}
}
