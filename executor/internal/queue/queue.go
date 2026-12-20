// Package queue is the executor's command queue (A-2.2, C-1 rules 1 to 4,
// ADR-0002). It holds commands in the order their ids were first seen,
// waits for announced commands to become ready, halts batches, rejects after
// takeover, detects duplicate ids and expires deadlines. It is pure logic:
// the caller owns the lock, the clock and the target.
package queue

import (
	"fmt"
	"slices"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// Entry is one command id in the queue.
type Entry struct {
	Cmd proto.Command
	// Args is the decoded args of a ready command (nil while announced).
	Args any
	// ReceivedAt is when the message that made the entry ready arrived.
	ReceivedAt time.Time
	FirstSeen  time.Time
	// ReadyAt is when it became ready (zero while announced or withdrawn).
	ReadyAt  time.Time
	Deadline time.Time
}

// Verdict is a result decided without running the command.
type Verdict struct {
	Status proto.ResultStatus
	Code   proto.ResultErrorCode
	Detail string
}

// Reject builds a rejected verdict (skipped for batch_halted, failed for
// timeout, as result.schema.json pairs them).
func Reject(code proto.ResultErrorCode, detail string) *Verdict {
	st := proto.ResultStatusRejected
	switch code {
	case proto.ResultErrorCodeBatchHalted:
		st = proto.ResultStatusSkipped
	case proto.ResultErrorCodeTimeout, proto.ResultErrorCodePermissionMissing, proto.ResultErrorCodeTargetError:
		st = proto.ResultStatusFailed
	}
	return &Verdict{Status: st, Code: code, Detail: detail}
}

// AddResult says what Add did with a command message.
type AddResult int

// Outcomes of Add.
const (
	// Queued: a new id joined the end of the queue.
	Queued AddResult = iota
	// Updated: an announced id became ready or withdrawn in place.
	Updated
	// Duplicate: the id was already ready, running or finished, or announced
	// twice. Answer at once with rejected duplicate_id, outside queue order;
	// the original command is unaffected.
	Duplicate
	// Mismatch: an update changed the batch or type of an announced id. The
	// message is a bad_message and nothing changes.
	Mismatch
)

// Queue is the per-session command queue. It is not safe for concurrent
// use; the session serialises access.
type Queue struct {
	pending  []*Entry
	seen     map[string]*Entry
	halted   map[string]bool
	revision int64
	paused   bool
	// DefaultDeadline applies when a command has no deadline_ms.
	DefaultDeadline time.Duration
}

// New returns an empty queue at revision 0.
func New(defaultDeadline time.Duration) *Queue {
	return &Queue{seen: map[string]*Entry{}, halted: map[string]bool{}, DefaultDeadline: defaultDeadline}
}

// Revision is the current instruction revision.
func (q *Queue) Revision() int64 { return q.revision }

// Paused reports whether a takeover pause is in effect.
func (q *Queue) Paused() bool { return q.paused }

// Len is the number of commands waiting to be decided.
func (q *Queue) Len() int { return len(q.pending) }

// RaiseRevision makes rev current if it is above the current revision and
// reports whether it did. With resume it also lifts a takeover pause.
func (q *Queue) RaiseRevision(rev int64, resume bool) bool {
	if rev <= q.revision {
		return false
	}
	q.revision = rev
	if resume {
		q.paused = false
	}
	return true
}

// Pause starts a takeover pause: every command decided from now until a
// resume is rejected with takeover.
func (q *Queue) Pause() { q.paused = true }

// Add records one command message (already schema-checked). args is the
// decoded args when the message is ready.
func (q *Queue) Add(c proto.Command, args any, now time.Time) (AddResult, *Entry) {
	if c.Revision > q.revision {
		q.revision = c.Revision // a newer command raises the revision (ADR-0002)
	}
	old := q.seen[c.ID]
	if old == nil {
		e := &Entry{Cmd: c, Args: args, ReceivedAt: now, FirstSeen: now,
			Deadline: now.Add(q.deadline(c.DeadlineMs))}
		if c.State == proto.CommandStateReady {
			e.ReadyAt = now
		}
		q.seen[c.ID] = e
		q.pending = append(q.pending, e)
		return Queued, e
	}
	if old.Cmd.State != proto.CommandStateAnnounced || c.State == proto.CommandStateAnnounced ||
		!slices.Contains(q.pending, old) {
		return Duplicate, old
	}
	if c.Batch != old.Cmd.Batch || c.Type != old.Cmd.Type {
		return Mismatch, old
	}
	old.Cmd, old.Args, old.ReceivedAt = c, args, now
	if c.State == proto.CommandStateReady {
		old.ReadyAt = now
	}
	if c.DeadlineMs != nil {
		old.Deadline = old.FirstSeen.Add(q.deadline(c.DeadlineMs))
	}
	return Updated, old
}

func (q *Queue) deadline(ms *int64) time.Duration {
	if ms == nil {
		return q.DefaultDeadline
	}
	return time.Duration(*ms) * time.Millisecond
}

// decidable reports whether e can be decided now without waiting for ready.
func (q *Queue) decidable(e *Entry, now time.Time) bool {
	return e.Cmd.State != proto.CommandStateAnnounced || q.paused || q.halted[e.Cmd.Batch] ||
		!now.Before(e.Deadline)
}

// Next takes the head of the queue when it can be decided (C-1 rules 1, 2).
// It returns the entry and either a verdict (the entry is answered without
// running: checks 0 to 4 of ADR-0002, then check(e) for 5 to 9) or nil,
// meaning run it. With no decidable head it returns nil and how long until
// the head's deadline (or -1 when the queue is empty).
//
// The returned entry has left the queue. Call Finish with its final status
// so a failure halts its batch.
func (q *Queue) Next(now time.Time, check func(*Entry) *Verdict) (*Entry, *Verdict, time.Duration) {
	if len(q.pending) == 0 {
		return nil, nil, -1
	}
	e := q.pending[0]
	if !q.decidable(e, now) {
		return nil, nil, e.Deadline.Sub(now)
	}
	q.pending = q.pending[1:]
	v := q.precheck(e, now)
	if v == nil && check != nil {
		v = check(e)
	}
	if v != nil {
		q.Finish(e, v.Status)
	}
	return e, v, 0
}

// precheck is checks 0 to 4 of ADR-0002, in order.
func (q *Queue) precheck(e *Entry, now time.Time) *Verdict {
	c := e.Cmd
	switch {
	case q.paused:
		return Reject(proto.ResultErrorCodeTakeover, "paused by takeover; send resume")
	case q.halted[c.Batch]:
		return Reject(proto.ResultErrorCodeBatchHalted, "an earlier command of batch "+c.Batch+" did not succeed")
	case c.State == proto.CommandStateWithdrawn:
		return Reject(proto.ResultErrorCodeWithdrawn, "withdrawn by the brain")
	case !now.Before(e.Deadline):
		return Reject(proto.ResultErrorCodeTimeout, "deadline passed before the command started")
	case c.Revision < q.revision:
		return Reject(proto.ResultErrorCodeSuperseded, fmt.Sprintf("revision %d < current %d", c.Revision, q.revision))
	}
	return nil
}

// Finish records the final status of a decided or run command. Anything but
// succeeded or skipped halts the command's batch (C-1 rule 3).
func (q *Queue) Finish(e *Entry, st proto.ResultStatus) {
	if st != proto.ResultStatusSucceeded && st != proto.ResultStatusSkipped {
		q.halted[e.Cmd.Batch] = true
	}
}
