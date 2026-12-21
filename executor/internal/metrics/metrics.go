// Package metrics keeps the C-11 numbers the executor can see for one
// session (A-2.7): exec_ms per command type, queue_wait_ms, settle_ms,
// burst_gap_ms and actions_per_burst (from ready times), stale and
// superseded rejections, plus the core's own overhead per command.
package metrics

import (
	"slices"
	"sync"
	"time"
)

// BurstGap is the largest gap between commands of one burst (C-11).
const BurstGap = 500 * time.Millisecond

// maxSamples bounds memory per series; later samples are dropped.
const maxSamples = 200_000

type series []int64

func (s *series) add(v int64) {
	if len(*s) < maxSamples {
		*s = append(*s, v)
	}
}

// Dist summarises a series in milliseconds.
type Dist struct {
	Count  int     `json:"count"`
	Median float64 `json:"median"`
	P90    float64 `json:"p90"`
	Max    float64 `json:"max"`
}

func (s series) dist(unit float64) Dist {
	if len(s) == 0 {
		return Dist{}
	}
	v := slices.Clone(s)
	slices.Sort(v)
	at := func(q float64) float64 { return float64(v[int(q*float64(len(v)-1))]) / unit }
	return Dist{Count: len(v), Median: at(0.5), P90: at(0.9), Max: float64(v[len(v)-1]) / unit}
}

// Session collects one session's numbers. It is safe for concurrent use.
type Session struct {
	mu            sync.Mutex
	results       map[string]int
	stale         int
	superseded    int
	takeovers     int
	focusRestored int
	frames        int
	exec          map[string]*series
	queueWait     series
	overhead      series
	settle        series
	burstGap      series
	burstSize     series
	lastReady     time.Time
	burstStart    time.Time
	burstN        int64
	lastResult    time.Time
	pendingSettle bool
}

// New returns an empty collector.
func New() *Session {
	return &Session{results: map[string]int{}, exec: map[string]*series{}}
}

// Ready records a command becoming ready, for bursts.
func (m *Session) Ready(at time.Time) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.lastReady.IsZero() || at.Sub(m.lastReady) > BurstGap {
		if !m.burstStart.IsZero() {
			m.burstGap.add(at.Sub(m.burstStart).Microseconds())
			m.burstSize.add(m.burstN)
		}
		m.burstStart, m.burstN = at, 0
	}
	m.burstN++
	if at.After(m.lastReady) {
		m.lastReady = at
	}
}

// Result is one command's result as the executor sent it.
type Result struct {
	Type   string
	Status string
	Code   string
	// Ran is true when execution started; the durations are then set.
	Ran       bool
	Exec      time.Duration
	QueueWait time.Duration
	// Overhead is the core's own time for the command, excluding queue wait
	// and the target's work.
	Overhead time.Duration
	At       time.Time
}

// Result records one result.
func (m *Session) Result(r Result) {
	m.mu.Lock()
	defer m.mu.Unlock()
	key := r.Status
	if r.Code != "" {
		key += "/" + r.Code
	}
	m.results[key]++
	switch r.Code {
	case "stale_frame":
		m.stale++
	case "superseded":
		m.superseded++
	}
	if r.Ran {
		s := m.exec[r.Type]
		if s == nil {
			s = &series{}
			m.exec[r.Type] = s
		}
		s.add(r.Exec.Microseconds())
		m.queueWait.add(r.QueueWait.Microseconds())
		m.overhead.add(r.Overhead.Microseconds())
	}
	m.lastResult, m.pendingSettle = r.At, true
}

// FrameSent records a frame going out; the first frame after results gives
// one settle_ms sample.
func (m *Session) FrameSent(at time.Time) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.frames++
	if m.pendingSettle {
		m.settle.add(at.Sub(m.lastResult).Microseconds())
		m.pendingSettle = false
	}
}

// Takeover counts one takeover.
func (m *Session) Takeover() {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.takeovers++
}

// FocusRestored counts one time the action window was brought back to the
// front after another app took it on its own (RFC 0011).
func (m *Session) FocusRestored() {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.focusRestored++
}

// Summary is a JSON-ready snapshot. Durations are milliseconds.
type Summary struct {
	Results              map[string]int  `json:"results"`
	StaleRejections      int             `json:"stale_rejections"`
	SupersededRejections int             `json:"superseded_rejections"`
	Takeovers            int             `json:"takeovers"`
	FocusRestored        int             `json:"focus_restored"`
	FramesSent           int             `json:"frames_sent"`
	ExecMs               map[string]Dist `json:"exec_ms"`
	QueueWaitMs          Dist            `json:"queue_wait_ms"`
	SettleMs             Dist            `json:"settle_ms"`
	BurstGapMs           Dist            `json:"burst_gap_ms"`
	ActionsPerBurst      Dist            `json:"actions_per_burst"`
	CoreOverheadMs       Dist            `json:"core_overhead_ms"`
}

// Snapshot summarises the session so far. The burst in progress counts as
// finished for actions_per_burst.
func (m *Session) Snapshot() Summary {
	m.mu.Lock()
	defer m.mu.Unlock()
	exec := map[string]Dist{}
	for k, s := range m.exec {
		exec[k] = s.dist(1000)
	}
	sizes := slices.Clone(m.burstSize)
	if m.burstN > 0 {
		sizes = append(sizes, m.burstN)
	}
	results := map[string]int{}
	for k, v := range m.results {
		results[k] = v
	}
	return Summary{
		Results: results, StaleRejections: m.stale, SupersededRejections: m.superseded,
		Takeovers: m.takeovers, FocusRestored: m.focusRestored, FramesSent: m.frames, ExecMs: exec,
		QueueWaitMs: m.queueWait.dist(1000), SettleMs: m.settle.dist(1000),
		BurstGapMs: m.burstGap.dist(1000), ActionsPerBurst: sizes.dist(1),
		CoreOverheadMs: m.overhead.dist(1000),
	}
}
