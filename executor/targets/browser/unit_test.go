package browser

import (
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

func TestParseOptions(t *testing.T) {
	o, err := ParseOptions(nil)
	if err != nil {
		t.Fatal(err)
	}
	if !o.Headless || o.HumanInput || o.Width != 1280 || o.Height != 800 || o.URL != "about:blank" || o.CaptureFormat != "png" {
		t.Fatalf("defaults: %+v", o)
	}
	o, err = ParseOptions(map[string]string{"headless": "false", "width": "1024", "height": "768", "no-sandbox": ""})
	if err != nil {
		t.Fatal(err)
	}
	if o.Headless || !o.HumanInput || o.Width != 1024 || o.Height != 768 || !o.NoSandbox {
		t.Fatalf("headed: %+v", o)
	}
	o, err = ParseOptions(map[string]string{"headless": "true", "human-input": "true"})
	if err != nil || o.HumanInput {
		t.Fatalf("human input must stay off when headless: %+v %v", o, err)
	}
	for _, bad := range []map[string]string{
		{"widht": "100"}, {"width": "10"}, {"height": "x"}, {"headless": "maybe"}, {"capture-format": "gif"},
	} {
		if _, err := ParseOptions(bad); err == nil {
			t.Errorf("ParseOptions(%v): want error", bad)
		}
	}
}

func TestLookupKey(t *testing.T) {
	cases := []struct {
		in   string
		key  string
		code string
		vk   int64
		mod  int64
	}{
		{"cmd", "Meta", "MetaLeft", 91, modMeta},
		{"ctrl", "Control", "ControlLeft", 17, modCtrl},
		{"Shift", "Shift", "ShiftLeft", 16, modShift},
		{"alt", "Alt", "AltLeft", 18, modAlt},
		{"Enter", "Enter", "Enter", 13, 0},
		{"esc", "Escape", "Escape", 27, 0},
		{"ArrowDown", "ArrowDown", "ArrowDown", 40, 0},
		{"a", "a", "KeyA", 65, 0},
		{"Z", "Z", "KeyZ", 90, 0},
		{"7", "7", "Digit7", 55, 0},
		{"/", "/", "Slash", 191, 0},
		{" ", " ", "Space", 32, 0},
		{"F5", "F5", "F5", 116, 0},
		{"é", "é", "", 0, 0},
	}
	for _, c := range cases {
		d, err := lookupKey(c.in)
		if err != nil {
			t.Errorf("%q: %v", c.in, err)
			continue
		}
		if d.Key != c.key || d.Code != c.code || d.VK != c.vk || d.Mod != c.mod {
			t.Errorf("%q: got %+v", c.in, d)
		}
	}
	for _, bad := range []string{"", "NoSuchKey", "F99", "F05"} {
		if _, err := lookupKey(bad); err == nil {
			t.Errorf("%q: want error", bad)
		} else if targets.CodeOf(err) != proto.ResultErrorCodeTargetError {
			t.Errorf("%q: code %s", bad, targets.CodeOf(err))
		}
	}
}

func TestModifiersAndShift(t *testing.T) {
	if got := modifierBits([]proto.Modifier{proto.ModifierCmd, proto.ModifierShift}); got != modMeta|modShift {
		t.Fatalf("bits %d", got)
	}
	if shiftRune('a') != 'A' || shiftRune('1') != '!' || shiftRune('é') != 'é' {
		t.Fatal("shiftRune")
	}
	if got := macEditCommands("a", modMeta); len(got) != 1 || got[0] != "selectAll" {
		t.Fatalf("cmd+a: %v", got)
	}
	if got := macEditCommands("z", modMeta|modShift); got[0] != "redo" {
		t.Fatalf("cmd+shift+z: %v", got)
	}
	if macEditCommands("a", modCtrl) != nil || macEditCommands("q", modMeta) != nil {
		t.Fatal("no command expected")
	}
}

func TestCheckURL(t *testing.T) {
	for _, ok := range []string{"http://127.0.0.1:8000/form.html", "HTTPS://example.test/", "about:blank"} {
		if err := checkURL(ok, false); err != nil {
			t.Errorf("%s: %v", ok, err)
		}
	}
	for _, bad := range []string{"javascript:alert(1)", "chrome://settings", "file:///etc/passwd", "data:text/html,x", "devtools://x"} {
		if err := checkURL(bad, false); err == nil {
			t.Errorf("%s: want error", bad)
		}
	}
	if err := checkURL("file:///tmp/x.html", true); err != nil {
		t.Errorf("file with allow-file: %v", err)
	}
}

func TestNormalizeURL(t *testing.T) {
	for in, want := range map[string]string{
		"http://127.0.0.1:8000/form.html#confirmed": "http://127.0.0.1:8000/form.html#confirmed",
		"http://127.0.0.1:8000/table.html?page=3":   "http://127.0.0.1:8000/table.html?page=3",
		"about:blank": "about:blank",
		"https://ana:s3cret@example.test/a?b=1#c": "https://example.test/a?b=1#c",
		"https://ana@example.test/":               "https://example.test/",
		"http://[::1/broken":                      "",
		"":                                        "",
	} {
		if got := normalizeURL(in); got != want {
			t.Errorf("normalizeURL(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestRectsIntersect(t *testing.T) {
	a := proto.Region{X: 0, Y: 0, Width: 10, Height: 10}
	if !rectsIntersect(a, proto.Region{X: 5, Y: 5, Width: 10, Height: 10}) {
		t.Fatal("overlap")
	}
	if rectsIntersect(a, proto.Region{X: 10, Y: 0, Width: 5, Height: 5}) {
		t.Fatal("touching edges do not intersect")
	}
	if rectsIntersect(a, proto.Region{X: 1, Y: 1}) {
		t.Fatal("empty rect")
	}
}

// TestHumanInput checks takeover classification without a browser: events
// during our own input are ignored, Escape twice is the stop key.
func TestHumanInput(t *testing.T) {
	tg := &Target{human: make(chan targets.Takeover, 8)}
	next := func() (targets.Takeover, bool) {
		select {
		case k := <-tg.human:
			return k, true
		default:
			return targets.Takeover{}, false
		}
	}
	tg.beginSynthetic()
	tg.onHuman(`{"t":"mouse"}`)
	if _, ok := next(); ok {
		t.Fatal("synthetic input reported as human")
	}
	tg.endSynthetic()
	tg.onHuman(`{"t":"keyboard","k":"a"}`)
	if _, ok := next(); ok {
		t.Fatal("event inside the grace period reported as human")
	}
	tg.mu.Lock()
	tg.syntheticUntil = time.Time{}
	tg.mu.Unlock()
	tg.onHuman(`{"t":"mouse"}`)
	if k, ok := next(); !ok || k.Kind != proto.TakeoverKindMouse {
		t.Fatalf("mouse: %v %v", k, ok)
	}
	tg.onHuman(`{"t":"keyboard","k":"Escape"}`)
	if k, ok := next(); !ok || k.Kind != proto.TakeoverKindKeyboard {
		t.Fatalf("first escape: %v %v", k, ok)
	}
	tg.onHuman(`{"t":"keyboard","k":"Escape"}`)
	if k, ok := next(); !ok || k.Kind != proto.TakeoverKindStopKey {
		t.Fatalf("second escape: %v %v", k, ok)
	}
	tg.onHuman(`not json`)
	if _, ok := next(); ok {
		t.Fatal("bad payload reported")
	}
}

func TestNotes(t *testing.T) {
	tg := &Target{}
	for i := 0; i < 20; i++ {
		tg.note("x")
	}
	if got := tg.takeNotes(); len(got) != 16*3-2 {
		t.Fatalf("notes capped at 16: %q", got)
	}
	if tg.takeNotes() != "" {
		t.Fatal("notes not cleared")
	}
	if joinDetail("", "a", "", "b") != "a; b" {
		t.Fatal("joinDetail")
	}
	if truncate("héllo", 2) != "hé…" {
		t.Fatal("truncate")
	}
}
