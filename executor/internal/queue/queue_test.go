package queue

import (
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

var t0 = time.Unix(1000, 0)

func at(ms int) time.Time { return t0.Add(time.Duration(ms) * time.Millisecond) }

func cmd(id, batch string, state proto.CommandState) proto.Command {
	return proto.Command{ID: id, Batch: batch, Revision: 1, State: state, Type: proto.CommandTypePress}
}

func ready(id, batch string) proto.Command { return cmd(id, batch, proto.CommandStateReady) }

// drain decides every decidable head at now; run commands succeed unless
// fail lists them.
func drain(q *Queue, now time.Time, fail ...string) []string {
	var out []string
	for {
		e, v, _ := q.Next(now, nil)
		if e == nil {
			return out
		}
		if v != nil {
			out = append(out, e.Cmd.ID+":"+string(v.Code))
			continue
		}
		st := proto.ResultStatusSucceeded
		for _, f := range fail {
			if f == e.Cmd.ID {
				st = proto.ResultStatusFailed
			}
		}
		q.Finish(e, st)
		out = append(out, e.Cmd.ID+":"+string(st))
	}
}

func eq(t *testing.T, got []string, want ...string) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("got %v want %v", got, want)
	}
	for i := range got {
		if got[i] != want[i] {
			t.Fatalf("got %v want %v", got, want)
		}
	}
}

func TestAnnouncedBlocksUntilReady(t *testing.T) {
	q := New(30 * time.Second)
	q.Add(cmd("c1", "b1", proto.CommandStateAnnounced), nil, at(0))
	q.Add(ready("c2", "b1"), nil, at(1))
	eq(t, drain(q, at(2)))
	if _, _, wait := q.Next(at(2), nil); wait != 30*time.Second-2*time.Millisecond {
		t.Errorf("wait = %v", wait)
	}
	if r, _ := q.Add(ready("c1", "b1"), nil, at(5)); r != Updated {
		t.Fatalf("upgrade = %v", r)
	}
	eq(t, drain(q, at(6)), "c1:succeeded", "c2:succeeded")
}

func TestFirstSeenOrder(t *testing.T) {
	q := New(time.Minute)
	q.Add(cmd("c1", "b1", proto.CommandStateAnnounced), nil, at(0))
	q.Add(cmd("c2", "b2", proto.CommandStateAnnounced), nil, at(0))
	q.Add(ready("c2", "b2"), nil, at(1))
	eq(t, drain(q, at(2)))
	q.Add(ready("c1", "b1"), nil, at(3))
	eq(t, drain(q, at(3)), "c1:succeeded", "c2:succeeded")
}

func TestBatchHaltsIncludingLateArrivals(t *testing.T) {
	q := New(time.Minute)
	q.Add(ready("c1", "b1"), nil, at(0))
	q.Add(ready("c2", "b1"), nil, at(0))
	q.Add(ready("c3", "b2"), nil, at(0))
	eq(t, drain(q, at(1), "c1"), "c1:failed", "c2:batch_halted", "c3:succeeded")
	q.Add(cmd("c4", "b1", proto.CommandStateAnnounced), nil, at(2))
	eq(t, drain(q, at(2)), "c4:batch_halted")
}

func TestWithdrawnHaltsBatch(t *testing.T) {
	q := New(time.Minute)
	q.Add(cmd("c1", "b1", proto.CommandStateAnnounced), nil, at(0))
	q.Add(cmd("c2", "b1", proto.CommandStateAnnounced), nil, at(0))
	q.Add(ready("c3", "b2"), nil, at(0))
	q.Add(ready("c2", "b1"), nil, at(1))
	q.Add(cmd("c1", "b1", proto.CommandStateWithdrawn), nil, at(1))
	eq(t, drain(q, at(1)), "c1:withdrawn", "c2:batch_halted", "c3:succeeded")
}

func TestDeadlines(t *testing.T) {
	q := New(time.Minute)
	c1 := cmd("c1", "b1", proto.CommandStateAnnounced)
	ms := int64(300)
	c1.DeadlineMs = &ms
	q.Add(c1, nil, at(0))
	q.Add(ready("c2", "b2"), nil, at(0))
	eq(t, drain(q, at(299)))
	eq(t, drain(q, at(300)), "c1:timeout", "c2:succeeded")
	// A ready update re-bases its deadline on first sight, not on the update.
	q.Add(cmd("c3", "b3", proto.CommandStateAnnounced), nil, at(1000))
	c3 := ready("c3", "b3")
	ms2 := int64(100)
	c3.DeadlineMs = &ms2
	q.Add(c3, nil, at(1200))
	eq(t, drain(q, at(1200)), "c3:timeout")
}

func TestDuplicates(t *testing.T) {
	q := New(time.Minute)
	q.Add(ready("c1", "b1"), nil, at(0))
	if r, _ := q.Add(ready("c1", "b1"), nil, at(0)); r != Duplicate {
		t.Errorf("ready twice = %v", r)
	}
	eq(t, drain(q, at(0)), "c1:succeeded")
	if r, _ := q.Add(ready("c1", "b2"), nil, at(1)); r != Duplicate {
		t.Errorf("reuse after run = %v", r)
	}
	q.Add(cmd("c2", "b1", proto.CommandStateAnnounced), nil, at(1))
	if r, _ := q.Add(cmd("c2", "b1", proto.CommandStateAnnounced), nil, at(1)); r != Duplicate {
		t.Errorf("announced twice = %v", r)
	}
	bad := ready("c2", "b9")
	if r, _ := q.Add(bad, nil, at(1)); r != Mismatch {
		t.Errorf("batch change = %v", r)
	}
}

func TestRevisions(t *testing.T) {
	q := New(time.Minute)
	if !q.RaiseRevision(2, false) || q.RaiseRevision(2, false) || q.Revision() != 2 {
		t.Fatal("RaiseRevision")
	}
	q.Add(ready("c1", "b1"), nil, at(0)) // revision 1 < 2
	c2 := ready("c2", "b2")
	c2.Revision = 3
	q.Add(c2, nil, at(0)) // raises to 3
	if q.Revision() != 3 {
		t.Errorf("revision = %d", q.Revision())
	}
	eq(t, drain(q, at(0)), "c1:superseded", "c2:succeeded")
}

func TestTakeoverPause(t *testing.T) {
	q := New(time.Minute)
	q.Add(cmd("c1", "b1", proto.CommandStateAnnounced), nil, at(0))
	q.Add(ready("c2", "b2"), nil, at(0))
	q.Pause()
	eq(t, drain(q, at(0)), "c1:takeover", "c2:takeover")
	q.Add(ready("c3", "b3"), nil, at(1))
	eq(t, drain(q, at(1)), "c3:takeover")
	if q.RaiseRevision(1, true) || !q.Paused() {
		t.Error("resume without a new revision lifted the pause")
	}
	q.RaiseRevision(2, true)
	c4 := ready("c4", "b4")
	c4.Revision = 2
	q.Add(c4, nil, at(2))
	eq(t, drain(q, at(2)), "c4:succeeded")
}

func TestCheckHookHalts(t *testing.T) {
	q := New(time.Minute)
	q.Add(ready("c1", "b1"), nil, at(0))
	q.Add(ready("c2", "b1"), nil, at(0))
	e, v, _ := q.Next(at(0), func(*Entry) *Verdict { return Reject(proto.ResultErrorCodeOutOfBounds, "x") })
	if e.Cmd.ID != "c1" || v.Status != proto.ResultStatusRejected {
		t.Fatalf("%v %v", e, v)
	}
	eq(t, drain(q, at(0)), "c2:batch_halted")
	if _, _, w := q.Next(at(0), nil); w != -1 || q.Len() != 0 {
		t.Error("empty queue")
	}
}

func TestRejectPairs(t *testing.T) {
	cases := map[proto.ResultErrorCode]proto.ResultStatus{
		proto.ResultErrorCodeBatchHalted: proto.ResultStatusSkipped,
		proto.ResultErrorCodeTimeout:     proto.ResultStatusFailed,
		proto.ResultErrorCodeStaleFrame:  proto.ResultStatusRejected,
	}
	for c, st := range cases {
		if Reject(c, "").Status != st {
			t.Errorf("%s -> %s", c, Reject(c, "").Status)
		}
	}
}
