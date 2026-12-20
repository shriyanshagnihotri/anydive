package session

import (
	"encoding/json"
	"fmt"
	"math/rand/v2"
	"net/http"
	"os"
	"slices"
	"strconv"
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// soakKeys are the keys the soak holds and releases.
var soakKeys = []string{"shift", "ctrl", "alt", "cmd", "a", "z"}

// TestSoak sends 10,000 commands (1,000 with -short, ANYDIVE_SOAK_COMMANDS
// overrides) in pipelined batches with random holds and releases, drops the
// connection every 1,000 commands while keys are held, and checks: results
// arrive in send order, every command succeeds, held_modifiers matches the
// model after every result, the target holds nothing after each disconnect
// and at the end, and the median core overhead per command is under 5 ms.
func TestSoak(t *testing.T) {
	total := 10000
	if testing.Short() {
		total = 1000
	}
	if v := os.Getenv("ANYDIVE_SOAK_COMMANDS"); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil {
			t.Fatal(err)
		}
		total = n
	}
	const perBatch, perSession = 50, 1000
	h := newHarness(t, fastScreen(), Config{}, nil)
	rng := rand.New(rand.NewPCG(1, 2))

	sent := 0
	var medians []float64
	for sent < total {
		b := h.connect(nil)
		var held []string
		for n := 0; n < perSession && sent < total; {
			batch := fmt.Sprintf("b%d", sent)
			var ids []string
			var want [][]string
			for i := 0; i < perBatch && sent < total; i++ {
				id := fmt.Sprintf("s%05d", sent)
				typ, args := soakCommand(rng, &held)
				frame := ""
				if typ == proto.CommandTypeClick || typ == proto.CommandTypeMove {
					frame = b.latestFrame()
				}
				b.command(id, batch, typ, args, frame)
				ids = append(ids, id)
				want = append(want, slices.Sorted(slices.Values(held)))
				sent++
				n++
			}
			for i, id := range ids {
				r := b.result(10 * time.Second)
				if r.ID != id {
					t.Fatalf("reordered: got %s, want %s", r.ID, id)
				}
				if r.Status != proto.ResultStatusSucceeded {
					t.Fatalf("%s: %s %v %v", id, r.Status, deref(r.ErrorCode), deref(r.Detail))
				}
				if got := slices.Sorted(slices.Values(r.HeldModifiers)); !slices.Equal(got, want[i]) {
					t.Fatalf("%s: held_modifiers %v, want %v", id, got, want[i])
				}
			}
		}
		medians = append(medians, h.overheadMedian(t))
		if len(held) == 0 {
			b.command("hold-before-drop-"+strconv.Itoa(sent), "bd", proto.CommandTypeHold, proto.HoldArgs{Key: "shift"}, "")
			b.result(10 * time.Second)
		}
		b.close()
		eventually(t, 5*time.Second, "no held key after disconnect", func() bool { return len(h.fake.Held()) == 0 })
	}
	worst := slices.Max(medians)
	t.Logf("soak: %d commands, %d sessions, median core overhead per session (ms): %v", sent, len(medians), medians)
	if worst >= 5 {
		t.Fatalf("median core overhead %.3f ms, want < 5 ms", worst)
	}
}

func soakCommand(rng *rand.Rand, held *[]string) (proto.CommandType, any) {
	switch k := rng.IntN(10); {
	case k < 3:
		var free []string
		for _, key := range soakKeys {
			if !slices.Contains(*held, key) {
				free = append(free, key)
			}
		}
		if len(free) > 0 {
			key := free[rng.IntN(len(free))]
			*held = append(*held, key)
			return proto.CommandTypeHold, proto.HoldArgs{Key: key}
		}
		fallthrough
	case k < 6 && len(*held) > 0:
		i := rng.IntN(len(*held))
		key := (*held)[i]
		*held = slices.Delete(*held, i, i+1)
		return proto.CommandTypeRelease, proto.ReleaseArgs{Key: key}
	case k < 7:
		return proto.CommandTypePress, proto.PressArgs{Keys: []string{"b"}}
	case k < 9:
		return proto.CommandTypeMove, proto.MoveArgs{X: rng.Int64N(1280), Y: rng.Int64N(800), DurationMs: i64(0)}
	default:
		return proto.CommandTypeClick, proto.ClickArgs{X: rng.Int64N(1280), Y: rng.Int64N(800)}
	}
}

func deref[T any](p *T) any {
	if p == nil {
		return nil
	}
	return *p
}

// overheadMedian reads the live session's median core overhead.
func (h *harness) overheadMedian(t *testing.T) float64 {
	t.Helper()
	resp, err := http.Get(h.http.URL + MetricsPath)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var s sessionSummary
	if err := json.NewDecoder(resp.Body).Decode(&s); err != nil {
		t.Fatal(err)
	}
	if s.Metrics.CoreOverheadMs.Count == 0 {
		t.Fatal("no core overhead samples")
	}
	return s.Metrics.CoreOverheadMs.Median
}

// TestRoundTrip measures send-to-result time for 1,000 unpipelined clicks
// with a zero-time fake target: an upper bound on core overhead that also
// includes the WebSocket client and JSON on both sides.
func TestRoundTrip(t *testing.T) {
	h := newHarness(t, fastScreen(), Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	const n = 1000
	rtts := make([]float64, 0, n)
	for i := range n {
		id := fmt.Sprintf("r%04d", i)
		t0 := time.Now()
		b.command(id, id, proto.CommandTypeClick, proto.ClickArgs{X: 5, Y: 5}, b.latestFrame())
		if r := b.result(5 * time.Second); r.Status != proto.ResultStatusSucceeded {
			t.Fatalf("%s: %s %v", id, r.Status, deref(r.ErrorCode))
		}
		rtts = append(rtts, float64(time.Since(t0).Microseconds())/1000)
	}
	slices.Sort(rtts)
	med, p90 := rtts[n/2], rtts[n*9/10]
	t.Logf("round trip over %d clicks (ms): median %.3f p90 %.3f max %.3f; core overhead median %.3f ms",
		n, med, p90, rtts[n-1], h.overheadMedian(t))
	if med >= 5 {
		t.Fatalf("median round trip %.3f ms, want < 5 ms", med)
	}
}
