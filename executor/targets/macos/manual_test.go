//go:build darwin && needs_permission

package macos

// Manual checks on a real Mac (A-3 acceptance). They need Screen Recording,
// Accessibility and Input Monitoring for the process that runs them (the
// terminal app), so they are excluded unless built with -tags needs_permission:
//
//	make -C . build   # builds bin/anydive-shim
//	ANYDIVE_SHIM=$PWD/bin/anydive-shim go test -tags needs_permission -run Manual -v ./executor/targets/macos
//
// They type only a fixed test sentence, save into a temporary directory, and
// keep no screen content.

import (
	"context"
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
	if !tg.Permissions().InputMonitoring {
		t.Skip("Input Monitoring missing: see docs/targets/macos.md")
	}
	do(t, tg, proto.CommandTypeHold, &proto.HoldArgs{Key: "shift"})
	t.Log("move the mouse now")
	done := make(chan time.Time, 1)
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		_, err := tg.Do(ctx, targets.Command{ID: "slow", Type: proto.CommandTypeMove, Args: &proto.MoveArgs{X: 400, Y: 400, DurationMs: ptr[int64](15000)}})
		if err == nil {
			t.Error("the move finished without a takeover")
		}
		done <- time.Now()
	}()
	var at time.Time
	select {
	case tk := <-tg.HumanInput():
		at = tk.At
	case <-time.After(20 * time.Second):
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
