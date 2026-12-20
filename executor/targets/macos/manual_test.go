//go:build darwin && needs_permission

package macos

// Manual checks on a real Mac (A-3 acceptance). They need Accessibility and
// Screen Recording for the app that runs them (the terminal app; see
// bin/anydive-shim --setup), so they are excluded unless built with -tags needs_permission:
//
//	make -C . build   # builds bin/anydive-shim
//	ANYDIVE_SHIM=$PWD/bin/anydive-shim go test -tags needs_permission -run Manual -v ./executor/targets/macos
//
// They type only a fixed test sentence, save into a temporary directory, and
// keep no screen content.

import (
	"context"
	"crypto/sha256"
	"image"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

const sentence = "AnyDive TextEdit check 42"

func realTarget(t *testing.T) *Target {
	t.Helper()
	path, err := findShim("")
	if err != nil {
		t.Skip(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	tg, err := New(ctx, helperConfig{Path: path})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { tg.Close() })
	p := tg.Permissions()
	if !p.Accessibility || !p.PostEvents {
		t.Skipf("missing permission %+v: see docs/targets/macos.md", p)
	}
	return tg
}

func do(t *testing.T, tg *Target, typ proto.CommandType, args any) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if _, err := tg.Do(ctx, targets.Command{ID: string(typ), Type: typ, Args: args, Interactive: true}); err != nil {
		t.Fatalf("%s: %v", typ, err)
	}
}

func press(t *testing.T, tg *Target, keys ...string) {
	do(t, tg, proto.CommandTypePress, &proto.PressArgs{Keys: keys})
}

// TestManualTextEdit opens TextEdit, types a sentence, saves it to a temporary
// file and reads the text back through accessibility.
func TestManualTextEdit(t *testing.T) {
	tg := realTarget(t)
	file := filepath.Join(t.TempDir(), "anydive-check.rtf")
	app := "TextEdit"
	do(t, tg, proto.CommandTypeLaunch, &proto.LaunchArgs{App: &app})
	time.Sleep(2 * time.Second)
	press(t, tg, "cmd", "n")
	time.Sleep(time.Second)
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: sentence})

	// Read back through accessibility before saving.
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	role := "AXTextArea"
	rb, err := tg.Inspect(ctx, targets.InspectRequest{ID: "rb", Kind: proto.InspectKindAccessibility, Query: &proto.InspectQuery{Role: &role}})
	if err != nil {
		t.Fatal(err)
	}
	tree := rb.Payload.(*proto.TreePayload)
	if len(tree.Nodes) == 0 || tree.Nodes[0].Value == nil || !strings.Contains(*tree.Nodes[0].Value, sentence) {
		t.Fatalf("readback did not contain the sentence: %+v", tree.Nodes)
	}

	// Save: the save sheet, Go to Folder with the full path, then Save.
	press(t, tg, "cmd", "s")
	time.Sleep(1500 * time.Millisecond)
	press(t, tg, "cmd", "shift", "g")
	time.Sleep(time.Second)
	do(t, tg, proto.CommandTypeText, &proto.TextArgs{Text: file})
	press(t, tg, "Enter")
	time.Sleep(time.Second)
	press(t, tg, "Enter")
	deadline := time.Now().Add(5 * time.Second)
	for {
		data, err := os.ReadFile(file)
		if err == nil && strings.Contains(string(data), sentence) {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("saved file missing or without the sentence: %v", err)
		}
		time.Sleep(200 * time.Millisecond)
	}
	press(t, tg, "cmd", "w")
}

// TestManualTakeover holds shift and starts a slow pointer move; move the
// mouse yourself while it runs. The move must stop within 100 ms of the
// takeover and no key may stay held.
func TestManualTakeover(t *testing.T) {
	tg := realTarget(t)
	wait := takeoverWait(t)
	do(t, tg, proto.CommandTypeHold, &proto.HoldArgs{Key: "shift"})
	t.Logf("move the mouse now (on any display, within %v)", wait)
	done := make(chan time.Time, 1)
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), wait)
		defer cancel()
		_, err := tg.Do(ctx, targets.Command{ID: "slow", Type: proto.CommandTypeMove, Args: &proto.MoveArgs{X: 400, Y: 400, DurationMs: ptr(wait.Milliseconds() - 1000)}})
		if err == nil {
			t.Error("the move finished without a takeover")
		}
		done <- time.Now()
	}()
	var at time.Time
	select {
	case tk := <-tg.HumanInput():
		at = tk.At
	case <-time.After(wait):
		t.Fatal("no takeover seen")
	}
	stopped := <-done
	if lag := stopped.Sub(at); lag > 100*time.Millisecond {
		t.Errorf("input stopped %v after the takeover", lag)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	out, err := tg.Do(ctx, targets.Command{ID: "check", Type: proto.CommandTypeStop})
	if err != nil || len(out.HeldKeys) != 0 {
		t.Errorf("keys still held after takeover: %v %v", out.HeldKeys, err)
	}
}

// TestManualOverlayNotCaptured animates the overlay (ghost pointer, ripples,
// caption, label) over one region of the primary display and checks that no
// captured frame differs there from before. Frames stay in memory; only
// hashes of one region are compared. It needs Screen Recording and a region
// that is otherwise still (it skips when the region changes without overlay).
func TestManualOverlayNotCaptured(t *testing.T) {
	tg := realTarget(t)
	if !tg.Permissions().ScreenRecording {
		t.Skip("Screen Recording missing: see docs/targets/macos.md")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	caps, err := tg.Describe(ctx)
	if err != nil {
		t.Fatal(err)
	}
	scale := 1.0
	for _, d := range caps.Displays {
		if d.Primary {
			scale = d.Scale
		}
	}
	frames, err := tg.StartCapture(ctx, targets.CaptureOptions{MaxFPS: 10})
	if err != nil {
		t.Fatal(err)
	}
	var region image.Rectangle
	var anchorX, anchorY int64
	hash := func(f targets.Frame) [32]byte {
		if region.Empty() {
			b := f.Image.Bounds()
			cx, cy := b.Dx()/2, b.Dy()*3/5
			half := int(160 * scale)
			region = image.Rect(cx-half, cy-half, cx+half, cy+half).Intersect(b)
			anchorX, anchorY = int64(float64(cx)/scale), int64(float64(cy)/scale)
		}
		h := sha256.New()
		for y := region.Min.Y; y < region.Max.Y; y++ {
			for x := region.Min.X; x < region.Max.X; x++ {
				r, g, b, _ := f.Image.At(x, y).RGBA()
				h.Write([]byte{byte(r >> 8), byte(g >> 8), byte(b >> 8)})
			}
		}
		return [32]byte(h.Sum(nil))
	}
	collect := func(d time.Duration) [][32]byte {
		var out [][32]byte
		end := time.After(d)
		for {
			select {
			case f := <-frames:
				out = append(out, hash(f))
			case <-end:
				return out
			}
		}
	}
	before := collect(1500 * time.Millisecond)
	if len(before) < 3 {
		t.Fatalf("only %d frames before", len(before))
	}
	for _, h := range before[1:] {
		if h != before[0] {
			t.Skip("the test region changes on its own; clear the middle of the screen and rerun")
		}
	}
	label := "Overlay capture check"
	stop := make(chan struct{})
	go func() {
		pts := [][2]int64{{anchorX - 80, anchorY - 40}, {anchorX + 60, anchorY + 30}, {anchorX, anchorY}}
		for i := 0; ; i++ {
			select {
			case <-stop:
				return
			default:
			}
			p := pts[i%len(pts)]
			_ = tg.Overlay(ctx, targets.OverlayUpdate{Label: &label, Action: &targets.OverlayAction{
				Kind: targets.ActionClick, Points: []proto.Point{{X: p[0], Y: p[1]}}, Count: 2, Caption: "Double-click"}})
			time.Sleep(250 * time.Millisecond)
		}
	}()
	during := collect(2500 * time.Millisecond)
	close(stop)
	_ = tg.Overlay(ctx, targets.OverlayUpdate{Clear: true})
	if len(during) < 3 {
		t.Fatalf("only %d frames during the overlay", len(during))
	}
	for i, h := range during {
		if h != before[0] {
			t.Fatalf("frame %d of %d differs in the overlay region: the overlay was captured", i+1, len(during))
		}
	}
	t.Logf("%d frames before and %d during overlay activity, region unchanged", len(before), len(during))
}

// takeoverWait is how long TestManualTakeover waits for the human: 20 s, or
// ANYDIVE_TAKEOVER_WAIT (a Go duration, at most 2m) when the person is told
// to move through a relay that takes a while.
func takeoverWait(t *testing.T) time.Duration {
	v := os.Getenv("ANYDIVE_TAKEOVER_WAIT")
	if v == "" {
		return 20 * time.Second
	}
	d, err := time.ParseDuration(v)
	if err != nil || d < 5*time.Second || d > 2*time.Minute {
		t.Fatalf("ANYDIVE_TAKEOVER_WAIT %q: want a duration from 5s to 2m", v)
	}
	return d
}
