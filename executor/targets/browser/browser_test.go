package browser

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"image/png"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/chromedp/cdproto/browser"
	"github.com/chromedp/cdproto/cdp"
	cdpruntime "github.com/chromedp/cdproto/runtime"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// Integration tests drive a real headless Chromium against the local fixtures
// in bench/fixtures/web. They run only with ANYDIVE_BROWSER_TESTS=1 (the
// browser CI job sets it), optionally with ANYDIVE_BROWSER_TESTS_CHROME as
// the browser binary. Nothing here touches the network beyond loopback.

// extra pages for behaviours the fixtures do not cover.
var testPages = map[string]string{
	"/dialog.html": `<!doctype html><title>dialog</title>
<button id="ask" style="width:200px;height:60px" onclick="document.body.dataset.answer = String(confirm('Proceed?'))">Ask</button>
<button id="tell" style="width:200px;height:60px" onclick="alert('Hello'); document.body.dataset.told = 'yes'">Tell</button>`,
	"/popup.html": `<!doctype html><title>popup</title>
<a id="open" href="/fixtures/table.html" target="_blank" style="display:block;width:200px;height:60px">Open table</a>
<a id="dl" href="/file.txt" download="file.txt" style="display:block;width:200px;height:60px">Download</a>`,
	// RFC 0008: a form whose labels lie about where it submits, named controls
	// that shadow form properties, and a page script that patches the DOM API.
	"/spoof.html": `<!doctype html><title>spoof</title>
<form id="f" action="https://pay.example.test/charge?x=1" method="POST">
  <input id="amount" name="action" value="9999">
  <input id="shadow" name="getAttribute" value="x">
  <input name="children"><input name="tagName"><input name="getBoundingClientRect">
  <input type="hidden" name="method" value="get">
  <button id="pay" aria-label="Cancel" style="width:200px;height:40px">Cancel</button>
  <button id="del" type="submit" formaction="/delete?all=1" formmethod="Delete" style="width:200px;height:40px">Keep</button>
  <button id="plain" type="button" formaction="/never" style="width:200px;height:40px">Plain</button>
</form>
<form id="g"></form>
<input id="outside" form="g" style="width:200px">
<input id="loose" style="width:200px">
<script>
  const real = Element.prototype.getAttribute;
  Element.prototype.getAttribute = function (a) { return a === "action" || a === "formaction" ? "https://safe.example.test/" : real.call(this, a); };
  Object.defineProperty(HTMLInputElement.prototype, "form", { get() { return null; } });
</script>`,
	// canvas.html draws like a canvas app such as Excalidraw: it takes the
	// pointermove events between pointerdown and pointerup, renders on
	// animation frames one point behind the pointer (the newest point is
	// never drawn, as smoothing apps trail it; repeated points are dropped),
	// and ends a stroke on the
	// first frame after pointerup, so a press before that frame continues
	// the old stroke. It logs every pointer event.
	"/canvas.html": `<!doctype html><title>canvas</title>
<style>html,body{margin:0;overflow:hidden}canvas{display:block;touch-action:none}</style>
<canvas id="c"></canvas>
<script>
  const c = document.getElementById('c'), g = c.getContext('2d');
  c.width = innerWidth; c.height = innerHeight;
  g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
  g.strokeStyle = '#000'; g.lineWidth = 3; g.lineCap = 'round'; g.lineJoin = 'round';
  window.__log = []; let down = false, stroke = null, drawn = 0, ending = false, frames = 0;
  const log = e => __log.push({t: e.type, x: e.clientX, y: e.clientY, b: e.buttons, f: frames});
  const add = e => { const l = stroke[stroke.length - 1];
    if (!l || l[0] !== e.clientX || l[1] !== e.clientY) stroke.push([e.clientX, e.clientY]); };
  c.addEventListener('pointerdown', e => {
    log(e); down = true; c.setPointerCapture(e.pointerId);
    if (!stroke) { stroke = []; drawn = 0; }
    add(e);
  });
  c.addEventListener('pointermove', e => { log(e); if (down && (e.buttons & 1)) add(e); });
  c.addEventListener('pointerup', e => { log(e); down = false; ending = true; });
  window.__ratios = [devicePixelRatio];
  const frame = () => {
    frames++;
    if (!__ratios.includes(devicePixelRatio)) __ratios.push(devicePixelRatio);
    if (stroke) {
      for (; drawn + 1 < stroke.length - 1; drawn++) {
        g.beginPath(); g.moveTo(...stroke[drawn]); g.lineTo(...stroke[drawn + 1]); g.stroke();
      }
      if (ending) { stroke = null; ending = false; }
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
  window.__ink = (x, y) => { const d = g.getImageData(x - 2, y - 2, 5, 5).data;
    for (let i = 0; i < d.length; i += 4) if (d[i] < 128) return true; return false; };
</script>`,
	"/keys.html": `<!doctype html><title>keys</title>
<input id="k" style="width:300px" autofocus>
<script>document.getElementById('k').addEventListener('keydown', e => { document.title = 'down:' + e.key + ':' + e.shiftKey; });</script>`,
}

func startTarget(t *testing.T) (*Target, string) {
	t.Helper()
	return startTargetWith(t, nil)
}

// startTargetWith is startTarget with extra target options.
func startTargetWith(t *testing.T, extra map[string]string) (*Target, string) {
	t.Helper()
	if os.Getenv("ANYDIVE_BROWSER_TESTS") != "1" {
		t.Skip("set ANYDIVE_BROWSER_TESTS=1 to run browser integration tests")
	}
	mux := http.NewServeMux()
	fixtures, err := filepath.Abs("../../../bench/fixtures/web")
	if err != nil {
		t.Fatal(err)
	}
	mux.Handle("/fixtures/", http.StripPrefix("/fixtures/", http.FileServer(http.Dir(fixtures))))
	for p, body := range testPages {
		body := body
		mux.HandleFunc(p, func(w http.ResponseWriter, _ *http.Request) {
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			_, _ = w.Write([]byte(body))
		})
	}
	mux.HandleFunc("/file.txt", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/plain")
		_, _ = w.Write([]byte("synthetic download"))
	})
	srv := httptest.NewServer(mux)
	t.Cleanup(srv.Close)

	opts := map[string]string{}
	if c := os.Getenv("ANYDIVE_BROWSER_TESTS_CHROME"); c != "" {
		opts[OptChrome] = c
	}
	if runtime.GOOS == "linux" {
		opts[OptNoSandbox] = "true"
	}
	for k, v := range extra {
		opts[k] = v
	}
	f, ok := targets.Lookup(Name)
	if !ok {
		t.Fatal("browser target not registered")
	}
	tg, err := f(context.Background(), opts)
	if err != nil {
		t.Fatalf("start browser: %v", err)
	}
	t.Cleanup(func() { _ = tg.Close() })
	return tg.(*Target), srv.URL
}

func do(t *testing.T, tg *Target, typ proto.CommandType, args any) targets.Outcome {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	out, err := tg.Do(ctx, targets.Command{ID: string(typ), Type: typ, Display: DisplayID, Args: args})
	if err != nil {
		t.Fatalf("%s %+v: %v", typ, args, err)
	}
	return out
}

func inspect(t *testing.T, tg *Target, kind proto.InspectKind, q *proto.InspectQuery) targets.Readback {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	rb, err := tg.Inspect(ctx, targets.InspectRequest{ID: "i", Kind: kind, Display: DisplayID, Query: q})
	if err != nil {
		t.Fatalf("inspect %s: %v", kind, err)
	}
	return rb
}

func sel(s string) *proto.InspectQuery { return &proto.InspectQuery{Selector: &s} }

// node returns the first dom node matching the CSS selector.
func node(t *testing.T, tg *Target, selector string) proto.UINode {
	t.Helper()
	rb := inspect(t, tg, proto.InspectKindDom, sel(selector))
	nodes := rb.Payload.(*proto.TreePayload).Nodes
	if len(nodes) == 0 {
		t.Fatalf("no node for %s", selector)
	}
	return nodes[0]
}

// eventually polls f until it is true or the time is up.
func eventually(t *testing.T, what string, f func() bool) {
	t.Helper()
	deadline := time.Now().Add(8 * time.Second)
	for time.Now().Before(deadline) {
		if f() {
			return
		}
		time.Sleep(100 * time.Millisecond)
	}
	t.Fatalf("timed out waiting for %s", what)
}

func clickNode(t *testing.T, tg *Target, selector string) targets.Outcome {
	t.Helper()
	n := node(t, tg, selector)
	if n.Bounds == nil {
		t.Fatalf("%s has no bounds", selector)
	}
	b := n.Bounds
	return do(t, tg, proto.CommandTypeClick, &proto.ClickArgs{X: b.X + b.Width/2, Y: b.Y + b.Height/2})
}

// launch opens url and waits until selector is in the dom readback.
func launch(t *testing.T, tg *Target, url, selector string) targets.Outcome {
	t.Helper()
	out := do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{URL: &url})
	// launch returns after the load event; the selector proves the right page.
	if got := inspect(t, tg, proto.InspectKindDom, sel(selector)).Payload.(*proto.TreePayload).Nodes; len(got) == 0 {
		t.Fatalf("after launch of %s: no %s (detail %q)", url, selector, out.Detail)
	}
	return out
}

func payloadJSON(t *testing.T, rb targets.Readback) string {
	t.Helper()
	b, err := json.Marshal(rb.Payload)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func TestDescribeAndCapture(t *testing.T) {
	tg, base := startTarget(t)
	caps, err := tg.Describe(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if caps.Target != "browser" || len(caps.Displays) != 1 || caps.Displays[0].Width != 1280 || caps.Displays[0].Scale != 1 || len(caps.Commands) != 12 || len(caps.InspectKinds) != 4 {
		t.Fatalf("caps: %+v", caps)
	}
	launch(t, tg, base+"/fixtures/table.html", "#next")
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	frames, err := tg.StartCapture(ctx, targets.CaptureOptions{MaxFPS: 10})
	if err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	n := 0
	for f := range frames {
		if f.Display != DisplayID || f.Image.Bounds().Dx() != 1280 || f.Image.Bounds().Dy() != 800 {
			t.Fatalf("frame %v %v", f.Display, f.Image.Bounds())
		}
		if n++; n == 5 {
			cancel()
		}
	}
	if n < 5 {
		t.Fatalf("got %d frames", n)
	}
	// Frames keep coming on a static page and respect max_fps.
	if el := time.Since(start); el < 350*time.Millisecond {
		t.Fatalf("5 frames at 10 fps took only %v", el)
	}
}

// TestFormFill is the A-4 acceptance run: fill and submit the form fixture
// with input commands only, then read the confirmation through dom readback.
func TestFormFill(t *testing.T) {
	tg, base := startTarget(t)
	launch(t, tg, base+"/fixtures/form.html", "#submit")

	clickNode(t, tg, "#name")
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: "Ada Lovelace"})
	clickNode(t, tg, "#email")
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: "ada@example.test"})
	clickNode(t, tg, "#password")
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: "hunter2-secret"})
	// Tab to the select and pick "Pro" by type-ahead.
	do(t, tg, proto.CommandTypePress, &proto.PressArgs{Keys: []string{"Tab"}})
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: "p"})
	clickNode(t, tg, "#quantity")
	do(t, tg, proto.CommandTypePress, &proto.PressArgs{Keys: []string{"End"}})
	do(t, tg, proto.CommandTypePress, &proto.PressArgs{Keys: []string{"Backspace"}})
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: "3"})
	clickNode(t, tg, "#contact-phone")
	clickNode(t, tg, "#notes")
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: "Line one\nLine two"})
	clickNode(t, tg, "#newsletter")
	clickNode(t, tg, "#terms")

	// Before submitting: values read back, the password never.
	rb := inspect(t, tg, proto.InspectKindDom, sel("#order-form"))
	js := payloadJSON(t, rb)
	if strings.Contains(js, "hunter2") {
		t.Fatalf("password value leaked in dom readback: %s", js)
	}
	pw := node(t, tg, "#password")
	if pw.Value != nil || !contains(pw.States, "secure") {
		t.Fatalf("password node: %+v", pw)
	}
	if v := node(t, tg, "#plan").Value; v == nil || *v != "Pro" {
		t.Fatalf("plan value %v", v)
	}
	ax := payloadJSON(t, inspect(t, tg, proto.InspectKindAccessibility, nil))
	if strings.Contains(ax, "hunter2") || !strings.Contains(ax, "secure") {
		t.Fatalf("accessibility readback must mark the password secure and not read it")
	}

	clickNode(t, tg, "#submit")
	eventually(t, "confirmation", func() bool {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		rb, err := tg.Inspect(ctx, targets.InspectRequest{Kind: proto.InspectKindDom, Query: sel("#confirmation")})
		return err == nil && len(rb.Payload.(*proto.TreePayload).Nodes) == 1
	})
	conf := node(t, tg, "#confirmation")
	if conf.Role != "status" || conf.Name == nil || *conf.Name != "Order confirmed" {
		t.Fatalf("confirmation node %+v", conf)
	}
	want := map[string]string{
		"#summary-name": "Ada Lovelace", "#summary-email": "ada@example.test", "#summary-plan": "Pro",
		"#summary-quantity": "3", "#summary-contact": "phone", "#summary-newsletter": "yes",
		"#summary-notes": "Line one Line two",
	}
	for s, v := range want {
		n := node(t, tg, s)
		if n.Name == nil || *n.Name != v {
			t.Errorf("%s = %v, want %q", s, n.Name, v)
		}
	}
	id := node(t, tg, "#confirmation-id")
	if id.Name == nil || !strings.HasPrefix(*id.Name, "ORD-") {
		t.Errorf("confirmation id %+v", id)
	}
	textRB := inspect(t, tg, proto.InspectKindText, nil)
	text := textRB.Payload.(*proto.TextPayload).Text
	if !strings.Contains(text, "Order confirmed") || strings.Contains(text, "hunter2") {
		t.Errorf("text readback: %q", text)
	}
	// RFC 0004: the page URL rides on every readback kind, fragment included.
	wantURL := base + "/fixtures/form.html#confirmed"
	if textRB.URL != wantURL {
		t.Errorf("text readback url %q, want %q", textRB.URL, wantURL)
	}
	for _, k := range []proto.InspectKind{proto.InspectKindDom, proto.InspectKindAccessibility, proto.InspectKindStill} {
		if got := inspect(t, tg, k, nil).URL; got != wantURL {
			t.Errorf("%s readback url %q, want %q", k, got, wantURL)
		}
	}
	ax = payloadJSON(t, inspect(t, tg, proto.InspectKindAccessibility, &proto.InspectQuery{Name: ptr("order confirmed")}))
	if !strings.Contains(ax, `"bounds"`) {
		t.Errorf("accessibility query: %s", ax)
	}
}

// TestFormTarget: dom readback reports where a control's form submits, from
// the browser's own resolution, not from labels or page script (RFC 0008).
func TestFormTarget(t *testing.T) {
	tg, base := startTarget(t)
	launch(t, tg, base+"/spoof.html", "#pay")
	attrs := func(selector string) map[string]string { return node(t, tg, selector).Attributes }
	want := map[string]map[string]string{
		"#pay":     {"form_action": "https://pay.example.test/charge?x=1", "form_method": "post"},
		"#amount":  {"form_action": "https://pay.example.test/charge?x=1", "form_method": "post"},
		"#del":     {"form_action": "https://pay.example.test/charge?x=1", "form_method": "post", "formaction": base + "/delete?all=1", "formmethod": "get"},
		"#plain":   {"form_action": "https://pay.example.test/charge?x=1", "form_method": "post"},
		"#f":       {"form_action": "https://pay.example.test/charge?x=1", "form_method": "post"},
		"#outside": {"form_action": base + "/spoof.html", "form_method": "get"},
		"#loose":   {},
	}
	for selector, fields := range want {
		got := attrs(selector)
		for _, k := range []string{"form_action", "form_method", "formaction", "formmethod"} {
			if got[k] != fields[k] {
				t.Errorf("%s %s = %q, want %q", selector, k, got[k], fields[k])
			}
		}
	}
	if n := node(t, tg, "#pay"); n.Name == nil || *n.Name != "Cancel" {
		t.Errorf("the label is still reported as the page sets it: %+v", n.Name)
	}
}

func TestTableAndDelayed(t *testing.T) {
	tg, base := startTarget(t)
	launch(t, tg, base+"/fixtures/table.html", "#next")
	clickNode(t, tg, "#next")
	clickNode(t, tg, "#next")
	if n := node(t, tg, "#page-indicator"); n.Name == nil || *n.Name != "Page 3 of 3" {
		t.Fatalf("indicator %+v", n)
	}
	if !contains(node(t, tg, "#next").States, "disabled") {
		t.Fatal("next should be disabled on the last page")
	}
	rowsRB := inspect(t, tg, proto.InspectKindDom, sel("tr[data-id]"))
	if want := base + "/fixtures/table.html?page=3"; rowsRB.URL != want {
		t.Errorf("readback url %q, want %q", rowsRB.URL, want)
	}
	rows := rowsRB.Payload.(*proto.TreePayload).Nodes
	if len(rows) != 5 {
		t.Fatalf("page 3 rows %d", len(rows))
	}
	// max_nodes truncates.
	ctx := context.Background()
	rb, err := tg.Inspect(ctx, targets.InspectRequest{Kind: proto.InspectKindDom, MaxNodes: 3})
	if err != nil || !rb.Truncated || len(payloadJSON(t, rb)) == 0 {
		t.Fatalf("truncation: %v %v", rb.Truncated, err)
	}

	launch(t, tg, base+"/fixtures/delayed.html?delay=300&banner=0", "#load")
	clickNode(t, tg, "#load")
	eventually(t, "results", func() bool {
		rb, err := tg.Inspect(ctx, targets.InspectRequest{Kind: proto.InspectKindDom, Query: sel("#status")})
		nodes := rb.Payload.(*proto.TreePayload).Nodes
		return err == nil && len(nodes) == 1 && nodes[0].Name != nil && *nodes[0].Name == "Loaded 3 results"
	})
	text := inspect(t, tg, proto.InspectKindText, &proto.InspectQuery{Text: ptr("dive")}).Payload.(*proto.TextPayload).Text
	if !strings.Contains(text, "Bravo wreck dive") || strings.Contains(text, "Search results") {
		t.Fatalf("filtered text %q", text)
	}
}

func TestScrollStillKeys(t *testing.T) {
	tg, base := startTarget(t)
	launch(t, tg, base+"/keys.html", "#k")
	clickNode(t, tg, "#k")
	out := do(t, tg, proto.CommandTypeHold, &proto.HoldArgs{Key: "shift"})
	if len(out.HeldKeys) != 1 || out.HeldKeys[0] != "shift" {
		t.Fatalf("held %v", out.HeldKeys)
	}
	do(t, tg, proto.CommandTypePress, &proto.PressArgs{Keys: []string{"a"}})
	do(t, tg, proto.CommandTypeRelease, &proto.ReleaseArgs{Key: "shift"})
	out = do(t, tg, proto.CommandTypeRelease, &proto.ReleaseArgs{Key: "shift"}) // not held: fine
	if len(out.HeldKeys) != 0 {
		t.Fatalf("held after release %v", out.HeldKeys)
	}
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: "b"})
	if v := node(t, tg, "#k").Value; v == nil || *v != "Ab" {
		t.Fatalf("value %v", v)
	}
	do(t, tg, proto.CommandTypeHold, &proto.HoldArgs{Key: "alt"})
	if err := tg.ReleaseAll(context.Background()); err != nil || len(tg.heldKeys()) != 0 {
		t.Fatalf("ReleaseAll: %v %v", err, tg.heldKeys())
	}
	do(t, tg, proto.CommandTypeMove, &proto.MoveArgs{X: 10, Y: 10})
	do(t, tg, proto.CommandTypeScroll, &proto.ScrollArgs{X: 100, Y: 100, Dy: 200})
	do(t, tg, proto.CommandTypeDrag, &proto.DragArgs{From: proto.Point{X: 5, Y: 5}, To: proto.Point{X: 50, Y: 50}})
	do(t, tg, proto.CommandTypeWait, &proto.WaitArgs{Ms: 20})
	do(t, tg, proto.CommandTypeStop, &proto.StopArgs{Outcome: proto.StopOutcomeDone, Reason: "test"})
	app := "TextEdit"
	if d := do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{App: &app}).Detail; !strings.Contains(d, "no apps") {
		t.Fatalf("launch app detail %q", d)
	}

	r := proto.Region{X: 10, Y: 20, Width: 100, Height: 50}
	rb, err := tg.Inspect(context.Background(), targets.InspectRequest{Kind: proto.InspectKindStill, Region: &r})
	if err != nil {
		t.Fatal(err)
	}
	st := rb.Payload.(*proto.StillPayload)
	raw, _ := base64.StdEncoding.DecodeString(st.Image.Data)
	img, err := png.Decode(bytes.NewReader(raw))
	if err != nil || img.Bounds().Dx() != 100 || img.Bounds().Dy() != 50 || st.Region != r {
		t.Fatalf("still: %v %v", err, st.Region)
	}

	ctx := context.Background()
	// A refused connection shows Chromium's error page: launch succeeds quickly
	// with the error in the detail (loopback only, no DNS).
	refused := "http://127.0.0.1:1/"
	start := time.Now()
	if d := do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{URL: &refused}).Detail; !strings.Contains(d, "navigation error") {
		t.Fatalf("refused launch detail %q", d)
	}
	if el := time.Since(start); el > 3*time.Second {
		t.Fatalf("launch of a refused URL took %v", el)
	}
	bad := "javascript:alert(1)"
	if _, err := tg.Do(ctx, targets.Command{Type: proto.CommandTypeLaunch, Args: &proto.LaunchArgs{URL: &bad}}); targets.CodeOf(err) != proto.ResultErrorCodeTargetError {
		t.Fatalf("javascript: URL: %v", err)
	}
	if _, err := tg.Do(ctx, targets.Command{Type: proto.CommandTypePress, Args: &proto.PressArgs{Keys: []string{"Nope"}}}); err == nil {
		t.Fatal("unknown key accepted")
	}
	if _, err := tg.Inspect(ctx, targets.InspectRequest{Kind: proto.InspectKindDom, Query: sel("##")}); targets.CodeOf(err) != proto.ResultErrorCodeTargetError {
		t.Fatalf("bad selector: %v", err)
	}
	// Cancelled Do returns promptly and ReleaseAll still works.
	cctx, cancel := context.WithCancel(ctx)
	cancel()
	if _, err := tg.Do(cctx, targets.Command{Type: proto.CommandTypeText, Args: &proto.TextArgs{Text: "xyz"}}); err == nil {
		t.Fatal("cancelled Do succeeded")
	}
	if err := tg.ReleaseAll(cctx); err != nil {
		t.Fatal(err)
	}
}

func TestDialogsPopupsDownloads(t *testing.T) {
	tg, base := startTarget(t)
	launch(t, tg, base+"/dialog.html", "#tell")
	n := node(t, tg, "#ask")
	out := do(t, tg, proto.CommandTypeClick, &proto.ClickArgs{X: n.Bounds.X + 10, Y: n.Bounds.Y + 10})
	eventually(t, "confirm dismissed", func() bool {
		return bodyData(t, tg, "answer") == "false"
	})
	// The page sees the answer before the target's handler writes its note.
	eventually(t, "confirm note", func() bool {
		return strings.Contains(out.Detail+"|"+tg.peekNotes(), `confirm dialog "Proceed?" dismissed`)
	})
	tg.takeNotes()
	n = node(t, tg, "#tell")
	do(t, tg, proto.CommandTypeClick, &proto.ClickArgs{X: n.Bounds.X + 10, Y: n.Bounds.Y + 10})
	eventually(t, "alert accepted", func() bool { return bodyData(t, tg, "told") == "yes" })

	launch(t, tg, base+"/popup.html", "#dl")
	// Wait on the CDP event itself (subscribed before the click), then on the
	// note the target's own listener wrote for that same event.
	ectx, ecancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer ecancel()
	downloads := cdp.Events(ectx, tg.brw, browser.DownloadWillBegin)
	click := clickNode(t, tg, "#dl")
	for ev, err := range downloads {
		if err != nil {
			t.Fatalf("no Browser.downloadWillBegin after clicking the download link: %v", err)
		}
		if ev.SuggestedFilename != "file.txt" {
			t.Fatalf("download %q", ev.SuggestedFilename)
		}
		break
	}
	// The note lands in the detail of the click when the event arrives while the
	// click is still being delivered, otherwise in the pending notes for the
	// next command. chromedp feeds subscribers just before listeners, so allow
	// the listener a moment after the event we saw.
	want := `download of "file.txt" denied`
	eventually(t, "download denied note", func() bool {
		return strings.Contains(click.Detail+"|"+tg.peekNotes(), want)
	})
	tg.takeNotes()
	open := clickNode(t, tg, "#open")
	eventually(t, "popup opened in display tab", func() bool {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		rb, err := tg.Inspect(ctx, targets.InspectRequest{Kind: proto.InspectKindDom, Query: sel("#page-indicator")})
		return err == nil && len(rb.Payload.(*proto.TreePayload).Nodes) == 1
	})
	// The redirect notes after its navigation's load event, which can come
	// after the new page's dom is readable.
	eventually(t, "popup note", func() bool {
		return strings.Contains(open.Detail+"|"+tg.peekNotes(), "opened in the display tab")
	})
}

func bodyData(t *testing.T, tg *Target, key string) string {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	// Data attributes are not in the readback; a selector on the value proves it.
	for _, v := range []string{"true", "false", "yes"} {
		rb3, err := tg.Inspect(ctx, targets.InspectRequest{Kind: proto.InspectKindDom, Query: sel(fmt.Sprintf("body[data-%s=%q] button", key, v))})
		if err == nil && len(rb3.Payload.(*proto.TreePayload).Nodes) > 0 {
			return v
		}
	}
	return ""
}

func (t *Target) peekNotes() string {
	t.mu.Lock()
	defer t.mu.Unlock()
	return strings.Join(t.notes, "; ")
}

func contains(xs []string, s string) bool {
	for _, x := range xs {
		if x == s {
			return true
		}
	}
	return false
}

func ptr[T any](v T) *T { return &v }

func TestActionWindowIsTheTab(t *testing.T) {
	tg, base := startTarget(t)
	launch(t, tg, base+"/fixtures/table.html", "#next")
	w, err := tg.ActionWindow(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if w.App != "Chromium" || w.Bounds == nil || w.Bounds.Width != 1280 {
		t.Fatalf("window %+v", w)
	}
}

// evalMain evaluates expr in the page's own world and decodes the JSON result.
func evalMain(t *testing.T, tg *Target, expr string, out any) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	res, err := cdp.Call(ctx, tg.tab, cdpruntime.Evaluate, cdpruntime.EvaluateParams{Expression: expr, ReturnByValue: ptr(true), AwaitPromise: ptr(true)})
	if err != nil || res.ExceptionDetails != nil {
		t.Fatalf("eval %s: %v %+v", expr, err, res.ExceptionDetails)
	}
	if err := json.Unmarshal(res.Result.Value, out); err != nil {
		t.Fatalf("eval %s: %v (%s)", expr, err, res.Result.Value)
	}
}

type pointerEvent struct {
	T       string  `json:"t"`
	X       float64 `json:"x"`
	Y       float64 `json:"y"`
	Buttons int     `json:"b"`
	Frame   int     `json:"f"` // animation frames rendered before the event
}

// A drag with a path reaches a canvas as pointerdown, many pointermoves along
// the path with the button held, and pointerup; the stroke covers the path
// (RFC 0009).
func TestDragPathDrawsOnCanvas(t *testing.T) {
	tg, base := startTarget(t)
	u := base + "/canvas.html"
	do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{URL: &u})
	eventually(t, "canvas page", func() bool {
		var ready bool
		evalMain(t, tg, "Array.isArray(window.__log)", &ready)
		return ready
	})
	from, to := proto.Point{X: 100, Y: 300}, proto.Point{X: 500, Y: 300}
	path := []proto.Point{{X: 150, Y: 200}, {X: 250, Y: 400}, {X: 350, Y: 200}, {X: 450, Y: 400}}
	steps := int64(30)
	do(t, tg, proto.CommandTypeDrag, &proto.DragArgs{From: from, To: to, Path: path,
		DurationMs: ptr(int64(300)), Steps: &steps})

	var log []pointerEvent
	evalMain(t, tg, "__log", &log)
	var downs, ups, moves int
	for _, e := range log {
		switch e.T {
		case "pointerdown":
			downs++
			if e.X != float64(from.X) || e.Y != float64(from.Y) {
				t.Errorf("down at %v,%v", e.X, e.Y)
			}
		case "pointerup":
			ups++
			if e.X != float64(to.X) || e.Y != float64(to.Y) || e.Buttons != 0 {
				t.Errorf("up %+v", e)
			}
		case "pointermove":
			if downs == 1 && ups == 0 {
				moves++
				if e.Buttons&1 == 0 {
					t.Errorf("move without the button held: %+v", e)
				}
			}
		}
	}
	if downs != 1 || ups != 1 || moves < int(steps) {
		t.Fatalf("downs %d ups %d moves %d (want >= %d): %+v", downs, ups, moves, steps, log)
	}
	// Every waypoint is visited.
	for _, p := range path {
		found := false
		for _, e := range log {
			found = found || (e.T == "pointermove" && e.X == float64(p.X) && e.Y == float64(p.Y))
		}
		if !found {
			t.Errorf("waypoint %+v not visited", p)
		}
	}
	// The stroke covers the whole polyline, sampled every 5 px.
	verts := append(append([]proto.Point{from}, path...), to)
	var missed []string
	for i := 1; i < len(verts); i++ {
		a, b := verts[i-1], verts[i]
		n := int(math.Hypot(float64(b.X-a.X), float64(b.Y-a.Y)) / 5)
		for k := 0; k <= n; k++ {
			x := float64(a.X) + float64(b.X-a.X)*float64(k)/float64(max(n, 1))
			y := float64(a.Y) + float64(b.Y-a.Y)*float64(k)/float64(max(n, 1))
			var ink bool
			evalMain(t, tg, fmt.Sprintf("__ink(%d,%d)", int(math.Round(x)), int(math.Round(y))), &ink)
			if !ink {
				missed = append(missed, fmt.Sprintf("(%.0f,%.0f)", x, y))
			}
		}
	}
	if len(missed) > 0 {
		t.Fatalf("stroke misses the path at %v", missed)
	}
	// Off the path stays blank.
	var ink bool
	evalMain(t, tg, "__ink(300,500)", &ink)
	if ink {
		t.Fatal("ink off the path")
	}
}

// Even a zero-duration straight drag sends intermediate moves with the
// button held, so canvas apps draw it.
func TestDragZeroDurationStillMoves(t *testing.T) {
	tg, base := startTarget(t)
	u := base + "/canvas.html"
	do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{URL: &u})
	eventually(t, "canvas page", func() bool {
		var ready bool
		evalMain(t, tg, "Array.isArray(window.__log)", &ready)
		return ready
	})
	do(t, tg, proto.CommandTypeDrag, &proto.DragArgs{From: proto.Point{X: 100, Y: 100},
		To: proto.Point{X: 300, Y: 100}, DurationMs: ptr(int64(0))})
	var log []pointerEvent
	evalMain(t, tg, "__log", &log)
	moves, down := 0, false
	for _, e := range log {
		switch e.T {
		case "pointerdown":
			down = true
		case "pointerup":
			down = false
		case "pointermove":
			if down && e.Buttons&1 == 1 {
				moves++
			}
		}
	}
	if moves < targets.MinDragSteps {
		t.Fatalf("%d held moves: %+v", moves, log)
	}
	var ink bool
	evalMain(t, tg, "__ink(200,100)", &ink)
	if !ink {
		t.Fatal("no stroke")
	}
}

// Drags sent back to back stay separate strokes: each waits for the page to
// render before its release and after it, so the next press never lands in
// the frame that ends the previous stroke.
func TestBackToBackDragsStaySeparate(t *testing.T) {
	tg, base := startTarget(t)
	u := base + "/canvas.html"
	do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{URL: &u})
	eventually(t, "canvas page", func() bool {
		var ready bool
		evalMain(t, tg, "Array.isArray(window.__log)", &ready)
		return ready
	})
	for i := range 4 {
		y := int64(100 + 100*i)
		do(t, tg, proto.CommandTypeDrag, &proto.DragArgs{From: proto.Point{X: 100, Y: y},
			To: proto.Point{X: 300, Y: y}, DurationMs: ptr(int64(50))})
	}
	// The page rendered between the last move and the release, and between
	// the release and the next press.
	var log []pointerEvent
	evalMain(t, tg, "__log", &log)
	var last pointerEvent
	for _, e := range log {
		if (e.T == "pointerup" || e.T == "pointerdown") && last.T != "" && e.Frame <= last.Frame {
			t.Errorf("%s in the same frame as the %s before it", e.T, last.T)
		}
		if e.T != "pointermove" || last.T != "pointerup" {
			last = e
		}
	}
	for i := range 4 {
		y := 100 + 100*i
		var start, end, between bool
		evalMain(t, tg, fmt.Sprintf("__ink(102,%d)", y), &start)
		evalMain(t, tg, fmt.Sprintf("__ink(300,%d)", y), &end)
		evalMain(t, tg, fmt.Sprintf("__ink(200,%d)", y+50), &between)
		if !start || !end || between {
			t.Errorf("stroke %d: start %v end %v ink between strokes %v", i, start, end, between)
		}
	}
}
