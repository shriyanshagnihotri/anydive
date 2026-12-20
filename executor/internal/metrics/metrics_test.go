package metrics

import (
	"testing"
	"time"
)

func TestBurstsAndCounters(t *testing.T) {
	m := New()
	t0 := time.Unix(0, 0)
	ms := func(v int) time.Time { return t0.Add(time.Duration(v) * time.Millisecond) }
	// Burst 1: 0, 100, 200. Burst 2: 1500, 1600. Burst 3: 3000.
	for _, v := range []int{0, 100, 200, 1500, 1600, 3000} {
		m.Ready(ms(v))
	}
	m.Result(Result{Type: "click", Status: "succeeded", Ran: true, Exec: 40 * time.Millisecond,
		QueueWait: 2 * time.Millisecond, Overhead: 300 * time.Microsecond, At: ms(3100)})
	m.Result(Result{Type: "click", Status: "rejected", Code: "stale_frame", At: ms(3101)})
	m.Result(Result{Type: "press", Status: "rejected", Code: "superseded", At: ms(3102)})
	m.FrameSent(ms(3200))
	m.FrameSent(ms(3300)) // no result in between: no settle sample
	m.Takeover()

	s := m.Snapshot()
	if s.BurstGapMs.Count != 2 || s.BurstGapMs.Median != 1500 {
		t.Errorf("burst gaps %+v", s.BurstGapMs)
	}
	if s.ActionsPerBurst.Count != 3 || s.ActionsPerBurst.Max != 3 || s.ActionsPerBurst.Median != 2 {
		t.Errorf("actions per burst %+v", s.ActionsPerBurst)
	}
	if s.StaleRejections != 1 || s.SupersededRejections != 1 || s.Takeovers != 1 || s.FramesSent != 2 {
		t.Errorf("counters %+v", s)
	}
	if s.ExecMs["click"].Median != 40 || s.ExecMs["click"].Count != 1 || s.CoreOverheadMs.Median != 0.3 {
		t.Errorf("exec %+v overhead %+v", s.ExecMs, s.CoreOverheadMs)
	}
	if s.SettleMs.Count != 1 || s.SettleMs.Median != 98 {
		t.Errorf("settle %+v", s.SettleMs)
	}
	if s.Results["rejected/stale_frame"] != 1 || s.Results["succeeded"] != 1 {
		t.Errorf("results %+v", s.Results)
	}
	if (series{}).dist(1) != (Dist{}) {
		t.Error("empty dist")
	}
}
