package session

import (
	"net/url"
	"strings"
	"unicode/utf8"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// Automatic overlay visualisation (ADR-0013): before each command runs in an
// interactive session the core tells the target what is about to happen, so a
// person watching sees a ghost pointer, a click ripple, a drag path, a scroll
// mark or a short caption, whatever brain drives the run. Typed text is never
// shown, only its length.

// showAction queues the visualisation of a command without waiting. args are
// already in display points. A full overlay queue drops the update: the
// visualisation never delays a command.
func (s *session) showAction(args any) {
	if a := actionFor(args); a != nil {
		s.draw(targets.OverlayUpdate{Action: a})
	}
}

// Pill texts for a takeover and the resume after it (ADR-0013, UX 5).
const (
	pausedLabel   = "Paused, you're driving"
	resumingLabel = "Resuming"
)

// showState puts a run state in the overlay's label pill. The brain's next
// label replaces it.
func (s *session) showState(text string) {
	s.draw(targets.OverlayUpdate{Label: &text})
}

// draw queues u for the overlay in interactive sessions on targets that
// draw, without waiting; a full queue drops it.
func (s *session) draw(u targets.OverlayUpdate) {
	if !s.srv.caps.Overlay {
		return
	}
	s.mu.Lock()
	interactive := s.interactive
	s.mu.Unlock()
	if !interactive {
		return // headless runs draw nothing (DR-6)
	}
	select {
	case s.overlay <- u:
	default:
	}
}

// actionFor describes a command (with display-point args) for the overlay.
func actionFor(args any) *targets.OverlayAction {
	switch a := args.(type) {
	case *proto.MoveArgs:
		return &targets.OverlayAction{Kind: targets.ActionMove, Points: []proto.Point{{X: a.X, Y: a.Y}}}
	case *proto.ClickArgs:
		btn := proto.MouseButtonLeft
		if a.Button != nil {
			btn = *a.Button
		}
		n := 1
		if a.Count != nil {
			n = int(*a.Count)
		}
		return &targets.OverlayAction{Kind: targets.ActionClick, Points: []proto.Point{{X: a.X, Y: a.Y}},
			Button: btn, Count: n, Caption: clickCaption(btn, n, a.Modifiers)}
	case *proto.DragArgs:
		return &targets.OverlayAction{Kind: targets.ActionDrag, Points: []proto.Point{a.From, a.To}, Caption: "Dragging"}
	case *proto.ScrollArgs:
		return &targets.OverlayAction{Kind: targets.ActionScroll, Points: []proto.Point{{X: a.X, Y: a.Y}},
			Dx: a.Dx, Dy: a.Dy, Caption: "Scrolling " + scrollArrow(a.Dx, a.Dy)}
	case *proto.PressArgs:
		return &targets.OverlayAction{Kind: targets.ActionKey, Caption: "Pressing " + keyLabel(a.Keys)}
	case *proto.HoldArgs:
		return &targets.OverlayAction{Kind: targets.ActionKey, Caption: "Holding " + keyLabel([]string{a.Key})}
	case *proto.ReleaseArgs:
		return &targets.OverlayAction{Kind: targets.ActionKey, Caption: "Releasing " + keyLabel([]string{a.Key})}
	case *proto.TextArgs:
		return &targets.OverlayAction{Kind: targets.ActionKey, Caption: typingCaption(a.Text)}
	case *proto.LaunchArgs:
		return &targets.OverlayAction{Kind: targets.ActionKey, Caption: launchCaption(a)}
	}
	return nil
}

// typingCaption shows only the length: the text may be secret.
func typingCaption(text string) string {
	n := utf8.RuneCountInString(text)
	if n == 1 {
		return "Typing (1 char)"
	}
	return "Typing (" + itoa(n) + " chars)"
}

func clickCaption(btn proto.MouseButton, count int, mods []proto.Modifier) string {
	var b strings.Builder
	for _, m := range mods {
		b.WriteString(keySymbol(string(m)))
	}
	if b.Len() > 0 {
		b.WriteString("-")
	}
	switch {
	case count == 2:
		b.WriteString("Double-click")
	case count >= 3:
		b.WriteString("Triple-click")
	case btn == proto.MouseButtonRight:
		b.WriteString("Right-click")
	case btn == proto.MouseButtonMiddle:
		b.WriteString("Middle-click")
	default:
		b.WriteString("Click")
	}
	return b.String()
}

func scrollArrow(dx, dy int64) string {
	switch {
	case abs(dy) >= abs(dx) && dy > 0:
		return "↓"
	case abs(dy) >= abs(dx) && dy < 0:
		return "↑"
	case dx > 0:
		return "→"
	default:
		return "←"
	}
}

// launchCaption names an app, or only the host of a URL (a URL may carry a token).
func launchCaption(a *proto.LaunchArgs) string {
	if a.App != nil {
		return "Opening " + clip(*a.App, 40)
	}
	if a.URL != nil {
		if u, err := url.Parse(*a.URL); err == nil && u.Hostname() != "" {
			return "Opening " + u.Hostname()
		}
	}
	return "Opening"
}

var keySymbols = map[string]string{
	"cmd": "⌘", "command": "⌘", "meta": "⌘", "ctrl": "⌃", "control": "⌃", "alt": "⌥", "option": "⌥",
	"shift": "⇧", "enter": "↩", "return": "↩", "tab": "⇥", "escape": "⎋", "esc": "⎋",
	"backspace": "⌫", "delete": "⌦", "arrowleft": "←", "arrowright": "→", "arrowup": "↑",
	"arrowdown": "↓", " ": "Space", "space": "Space", "pageup": "⇞", "pagedown": "⇟", "home": "↖", "end": "↘",
}

func keySymbol(k string) string {
	if s, ok := keySymbols[strings.ToLower(k)]; ok {
		return s
	}
	if utf8.RuneCountInString(k) == 1 {
		return strings.ToUpper(k)
	}
	return clip(k, 12)
}

// keyLabel renders a key combination the macOS way, for example ⌘⇧S.
func keyLabel(keys []string) string {
	var b strings.Builder
	for i, k := range keys {
		if i > 8 {
			b.WriteString("…")
			break
		}
		b.WriteString(keySymbol(k))
	}
	return b.String()
}

func abs(v int64) int64 {
	if v < 0 {
		return -v
	}
	return v
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	var d []byte
	for ; n > 0; n /= 10 {
		d = append([]byte{byte('0' + n%10)}, d...)
	}
	return string(d)
}

// clip shortens v to at most n runes.
func clip(v string, n int) string {
	r := []rune(v)
	if len(r) <= n {
		return v
	}
	return string(r[:n]) + "…"
}
