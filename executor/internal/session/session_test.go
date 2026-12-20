package session

import (
	"context"
	"encoding/json"
	"net/http"
	"sync/atomic"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
	"github.com/shriyanshagnihotri/anydive/executor/targets/fake"
)

// fastScreen is a fake screen with no artificial command time.
func fastScreen() proto.FakeScreen {
	return proto.FakeScreen{CommandMs: i64(0), TextChunkMs: i64(0)}
}

func TestClickSucceedsWithTimings(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypeClick, proto.ClickArgs{X: 10, Y: 10}, b.latestFrame())
	r := b.result(5 * time.Second)
	if r.ID != "c1" || r.Status != proto.ResultStatusSucceeded {
		t.Fatalf("result %+v", r)
	}
	if r.StartedUs == nil || r.FinishedUs == nil || r.QueueWaitUs == nil || *r.StartedUs > *r.FinishedUs {
		t.Fatalf("timings missing or out of order: %+v", r)
	}
	if r.HeldModifiers == nil {
		t.Fatal("held_modifiers must always be present")
	}
}

func TestHeldKeysReleasedOnDisconnect(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	b := h.connect(nil)
	b.command("h1", "b1", proto.CommandTypeHold, proto.HoldArgs{Key: "shift"}, "")
	if r := b.result(5 * time.Second); len(r.HeldModifiers) != 1 || r.HeldModifiers[0] != "shift" {
		t.Fatalf("held after hold: %+v", r)
	}
	if got := h.fake.Held(); len(got) != 1 {
		t.Fatalf("fake holds %v", got)
	}
	b.close()
	eventually(t, 5*time.Second, "release on disconnect", func() bool { return len(h.fake.Held()) == 0 })
	// The slot is free again at once.
	b2 := h.connect(nil)
	b2.close()
}

func TestShutdownReleasesAndSendsStop(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	b.command("h1", "b1", proto.CommandTypeHold, proto.HoldArgs{Key: "a"}, "")
	b.result(5 * time.Second)
	h.cancel()
	env := b.next(proto.MessageTypeStop, 5*time.Second)
	var sb proto.StopBody
	if err := json.Unmarshal(env.Body, &sb); err != nil {
		t.Fatal(err)
	}
	if sb.Reason != proto.StopReasonShutdown {
		t.Fatalf("stop reason %q", sb.Reason)
	}
	eventually(t, 5*time.Second, "release on shutdown", func() bool { return len(h.fake.Held()) == 0 })
}

// panicky panics in Do and counts ReleaseAll calls.
type panicky struct {
	*fake.Target
	releases atomic.Int64
}

func (p *panicky) Do(context.Context, targets.Command) (targets.Outcome, error) { panic("boom") }

func (p *panicky) ReleaseAll(ctx context.Context) error {
	p.releases.Add(1)
	return p.Target.ReleaseAll(ctx)
}

func TestTargetPanicBecomesTargetErrorAndReleases(t *testing.T) {
	var p *panicky
	h := newHarness(t, fastScreen(), Config{}, func(ft *fake.Target) targets.Target {
		p = &panicky{Target: ft}
		return p
	})
	b := h.connect(nil)
	defer b.close()
	b.command("c1", "b1", proto.CommandTypePress, proto.PressArgs{Keys: []string{"a"}}, "")
	r := b.result(5 * time.Second)
	if r.Status != proto.ResultStatusFailed || r.ErrorCode == nil || *r.ErrorCode != proto.ResultErrorCodeTargetError {
		t.Fatalf("result %+v", r)
	}
	eventually(t, 5*time.Second, "release after panic", func() bool { return p.releases.Load() > 0 })
	// The session survives: the next command still gets an answer.
	b.command("c2", "b2", proto.CommandTypeWait, map[string]any{"ms": 1}, "")
	if r := b.result(5 * time.Second); r.ID != "c2" {
		t.Fatalf("result %+v", r)
	}
}

func TestTokenRequired(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{Token: "test-token", RequireToken: true}, nil)
	c, _, err := dial(t, h.url(), nil)
	if err != nil {
		t.Fatal(err)
	}
	var env proto.Envelope
	if err := c.ReadJSON(&env); err != nil {
		t.Fatal(err)
	}
	var eb proto.ErrorBody
	_ = json.Unmarshal(env.Body, &eb)
	if env.Type != proto.MessageTypeError || eb.Code != proto.ProtocolErrorCodeUnauthorized {
		t.Fatalf("got %s %s", env.Type, env.Body)
	}
	c.Close()

	hdr := http.Header{"Authorization": {"Bearer test-token"}}
	b := h.connect(hdr)
	b.close()
}

func TestForeignOriginRefused(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	_, resp, err := dial(t, h.url(), http.Header{"Origin": {"https://evil.example"}})
	if err == nil {
		t.Fatal("dial with a foreign Origin succeeded")
	}
	if resp == nil || resp.StatusCode != http.StatusForbidden {
		t.Fatalf("response %v", resp)
	}
}

func TestSessionBusy(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	c, _, err := dial(t, h.url(), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	var env proto.Envelope
	if err := c.ReadJSON(&env); err != nil {
		t.Fatal(err)
	}
	var eb proto.ErrorBody
	_ = json.Unmarshal(env.Body, &eb)
	if eb.Code != proto.ProtocolErrorCodeSessionBusy || env.Session != "" {
		t.Fatalf("got %+v %s", env, env.Body)
	}
}
