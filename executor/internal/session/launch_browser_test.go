package session

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
	"github.com/shriyanshagnihotri/anydive/executor/targets/browser"
)

// TestLaunchStartsFreshAfterAnEarlierSession: the browser tab outlives a
// session, so a new session's first frame shows whatever the last one left
// (here the order confirmation). A launch result must only arrive after a
// frame of the launched page: captured after the launch finished, and not
// the old page.
func TestLaunchStartsFreshAfterAnEarlierSession(t *testing.T) {
	if os.Getenv("ANYDIVE_BROWSER_TESTS") != "1" {
		t.Skip("set ANYDIVE_BROWSER_TESTS=1 to run browser integration tests")
	}
	dir, err := filepath.Abs("../../../bench/fixtures/web")
	if err != nil {
		t.Fatal(err)
	}
	site := httptest.NewServer(http.FileServer(http.Dir(dir)))
	t.Cleanup(site.Close)
	opts := map[string]string{}
	if c := os.Getenv("ANYDIVE_BROWSER_TESTS_CHROME"); c != "" {
		opts[browser.OptChrome] = c
	}
	if runtime.GOOS == "linux" {
		opts[browser.OptNoSandbox] = "true"
	}
	f, ok := targets.Lookup(browser.Name)
	if !ok {
		t.Fatal("browser target not registered")
	}
	tgt, err := f(context.Background(), opts)
	if err != nil {
		t.Fatalf("start browser: %v", err)
	}
	h := newHarnessFor(t, tgt, Config{})
	form := site.URL + "/form.html"

	// Run 1 ends on the confirmation page.
	b1 := h.connect(nil)
	launchOK(t, b1, "l1", form)
	n := 0
	key := func(typ proto.CommandType, args any) {
		n++
		id := fmt.Sprintf("k%d", n)
		b1.command(id, id, typ, args, "")
		if r := b1.result(10 * time.Second); r.Status != proto.ResultStatusSucceeded {
			t.Fatalf("%s %+v: %+v", typ, args, r)
		}
	}
	press := func(k ...string) { key(proto.CommandTypePress, map[string]any{"keys": k}) }
	text := func(s string) { key(proto.CommandTypeText, map[string]any{"text": s}) }
	press("Tab")
	text("Ada Lovelace")
	press("Tab")
	text("ada@example.test")
	press("Tab")
	text("never-read-back-pw")
	press("Tab")
	text("p")
	press("Tab")
	press("End")
	press("Backspace")
	text("2")
	press("Tab")
	press("ArrowRight")
	press("Tab")
	text("Ring after six")
	press("Tab")
	press(" ")
	press("Tab")
	press(" ")
	press("Tab")
	press("Enter")
	eventually(t, 5*time.Second, "order confirmed", func() bool {
		return strings.Contains(readText(t, b1, fmt.Sprintf("t%d", time.Now().UnixNano())), "Order confirmed")
	})
	b1.close()

	// Run 2 starts on that page and launches the form again. Every check
	// waits on a condition, not on time, so a busy machine only makes it
	// slower.
	eventually(t, 5*time.Second, "run 1 to end", func() bool {
		h.srv.mu.Lock()
		defer h.srv.mu.Unlock()
		return h.srv.current == nil
	})
	b2 := h.connect(nil)
	if got := readText(t, b2, "t-before"); !strings.Contains(got, "Order confirmed") {
		t.Fatalf("precondition: run 2 should start on run 1's confirmation page, got %q", got)
	}
	r := launchOK(t, b2, "l2", form)
	before := b2.lastFrameAt(*r.StartedUs)
	latest := b2.frame(b2.latestFrame())
	// The latest frame when the result arrives shows the page after the
	// launch: it was captured once the launch had started, and the page it
	// shows is the form, not the confirmation still on screen before.
	if latest.CapturedAtUs < *r.StartedUs || (before != nil && latest.Hash == before.Hash) {
		t.Fatalf("launch result arrived with the old page still the latest frame (%s at %d us, launch %d..%d us)",
			latest.FrameID, latest.CapturedAtUs, *r.StartedUs, *r.FinishedUs)
	}
	if got := readText(t, b2, "t-after"); strings.Contains(got, "Order confirmed") || !strings.Contains(got, "Submit order") {
		t.Fatalf("page after launch: %q", got)
	}
}

func launchOK(t *testing.T, b *brain, id, url string) proto.ResultBody {
	t.Helper()
	b.command(id, id, proto.CommandTypeLaunch, map[string]any{"url": url}, "")
	r := b.result(15 * time.Second)
	if r.Status != proto.ResultStatusSucceeded || r.FinishedUs == nil {
		t.Fatalf("launch %s: %+v", url, r)
	}
	return r
}

func readText(t *testing.T, b *brain, id string) string {
	t.Helper()
	b.command(id, id, proto.CommandTypeInspect, map[string]any{"kind": "text"}, "")
	env := b.next(proto.MessageTypeReadback, 10*time.Second)
	b.result(10 * time.Second)
	var rb proto.ReadbackBody
	var p proto.TextPayload
	if json.Unmarshal(env.Body, &rb) != nil || json.Unmarshal(rb.Payload, &p) != nil {
		t.Fatalf("bad readback %s", env.Body)
	}
	return p.Text
}

// lastFrameAt returns the newest frame the brain got that was captured
// before us, or nil.
func (b *brain) lastFrameAt(us int64) *proto.FrameBody {
	b.mu.Lock()
	defer b.mu.Unlock()
	for i := len(b.frames) - 1; i >= 0; i-- {
		if f := b.meta[b.frames[i]]; f.CapturedAtUs < us {
			return &f
		}
	}
	return nil
}
