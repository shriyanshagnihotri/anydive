package browser

import (
	"fmt"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// keyDef describes one key for Input.dispatchKeyEvent.
type keyDef struct {
	Key  string // W3C UI Events key value, e.g. "Enter", "a", "Meta"
	Code string // physical key, e.g. "KeyA"
	VK   int64  // Windows virtual key code
	Text string // text the key produces without modifiers ("" for none)
	Mod  int64  // modifier bit if the key is a modifier
}

// CDP modifier bits.
const (
	modAlt   int64 = 1
	modCtrl  int64 = 2
	modMeta  int64 = 4
	modShift int64 = 8
)

var namedKeys = map[string]keyDef{
	"meta":       {Key: "Meta", Code: "MetaLeft", VK: 91, Mod: modMeta},
	"control":    {Key: "Control", Code: "ControlLeft", VK: 17, Mod: modCtrl},
	"alt":        {Key: "Alt", Code: "AltLeft", VK: 18, Mod: modAlt},
	"shift":      {Key: "Shift", Code: "ShiftLeft", VK: 16, Mod: modShift},
	"enter":      {Key: "Enter", Code: "Enter", VK: 13, Text: "\r"},
	"tab":        {Key: "Tab", Code: "Tab", VK: 9},
	"backspace":  {Key: "Backspace", Code: "Backspace", VK: 8},
	"delete":     {Key: "Delete", Code: "Delete", VK: 46},
	"escape":     {Key: "Escape", Code: "Escape", VK: 27},
	" ":          {Key: " ", Code: "Space", VK: 32, Text: " "},
	"arrowleft":  {Key: "ArrowLeft", Code: "ArrowLeft", VK: 37},
	"arrowup":    {Key: "ArrowUp", Code: "ArrowUp", VK: 38},
	"arrowright": {Key: "ArrowRight", Code: "ArrowRight", VK: 39},
	"arrowdown":  {Key: "ArrowDown", Code: "ArrowDown", VK: 40},
	"home":       {Key: "Home", Code: "Home", VK: 36},
	"end":        {Key: "End", Code: "End", VK: 35},
	"pageup":     {Key: "PageUp", Code: "PageUp", VK: 33},
	"pagedown":   {Key: "PageDown", Code: "PageDown", VK: 34},
	"insert":     {Key: "Insert", Code: "Insert", VK: 45},
	"capslock":   {Key: "CapsLock", Code: "CapsLock", VK: 20},
}

var keyAliases = map[string]string{
	"cmd": "meta", "command": "meta", "os": "meta", "super": "meta",
	"ctrl": "control", "option": "alt", "opt": "alt",
	"return": "enter", "esc": "escape", "space": " ", "spacebar": " ", "del": "delete",
	"left": "arrowleft", "up": "arrowup", "right": "arrowright", "down": "arrowdown",
}

// punctuation keys on a US layout: rune -> (code, vk).
var punct = map[rune]struct {
	code string
	vk   int64
}{
	'-': {"Minus", 189}, '=': {"Equal", 187}, '[': {"BracketLeft", 219}, ']': {"BracketRight", 221},
	'\\': {"Backslash", 220}, ';': {"Semicolon", 186}, '\'': {"Quote", 222}, ',': {"Comma", 188},
	'.': {"Period", 190}, '/': {"Slash", 191}, '`': {"Backquote", 192},
}

// lookupKey maps a C-2 key name (W3C key value, or cmd/ctrl/alt/shift) to a
// key definition.
func lookupKey(name string) (keyDef, error) {
	if name == "" {
		return keyDef{}, badKey(name)
	}
	if utf8.RuneCountInString(name) == 1 {
		r, _ := utf8.DecodeRuneInString(name)
		if r == ' ' {
			return namedKeys[" "], nil
		}
		return runeKey(r), nil
	}
	l := strings.ToLower(name)
	if a, ok := keyAliases[l]; ok {
		l = a
	}
	if d, ok := namedKeys[l]; ok {
		return d, nil
	}
	if len(l) >= 2 && l[0] == 'f' {
		var n int
		if _, err := fmt.Sscanf(l[1:], "%d", &n); err == nil && n >= 1 && n <= 24 && fmt.Sprint(n) == l[1:] {
			f := fmt.Sprintf("F%d", n)
			return keyDef{Key: f, Code: f, VK: int64(111 + n)}, nil
		}
	}
	return keyDef{}, badKey(name)
}

// runeKey is the key that types r on a US layout; other runes still type
// through their text.
func runeKey(r rune) keyDef {
	s := string(r)
	switch {
	case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z':
		u := unicode.ToUpper(r)
		return keyDef{Key: s, Code: "Key" + string(u), VK: int64(u), Text: s}
	case r >= '0' && r <= '9':
		return keyDef{Key: s, Code: "Digit" + s, VK: int64(r), Text: s}
	case r == '\n', r == '\r':
		return namedKeys["enter"]
	case r == '\t':
		return keyDef{Key: "Tab", Code: "Tab", VK: 9}
	}
	if p, ok := punct[r]; ok {
		return keyDef{Key: s, Code: p.code, VK: p.vk, Text: s}
	}
	return keyDef{Key: s, Text: s}
}

func badKey(name string) error {
	return &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: fmt.Sprintf("browser: unknown key %q", name)}
}

// modifierBits maps C-2 modifier names to CDP bits.
func modifierBits(mods []proto.Modifier) int64 {
	var m int64
	for _, x := range mods {
		switch x {
		case proto.ModifierCmd:
			m |= modMeta
		case proto.ModifierCtrl:
			m |= modCtrl
		case proto.ModifierAlt:
			m |= modAlt
		case proto.ModifierShift:
			m |= modShift
		}
	}
	return m
}

// macEditCommands returns the editing command for cmd+key on macOS, where
// Chromium handles these shortcuts in the native menu layer that DevTools
// input bypasses.
func macEditCommands(key string, mods int64) []string {
	if mods&modMeta == 0 || mods&(modCtrl|modAlt) != 0 {
		return nil
	}
	shift := mods&modShift != 0
	switch strings.ToLower(key) {
	case "a":
		return []string{"selectAll"}
	case "c":
		return []string{"copy"}
	case "x":
		return []string{"cut"}
	case "v":
		return []string{"paste"}
	case "z":
		if shift {
			return []string{"redo"}
		}
		return []string{"undo"}
	}
	return nil
}
