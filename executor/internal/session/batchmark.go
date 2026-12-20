package session

import "github.com/shriyanshagnihotri/anydive/executor/internal/frames"

// keepMarks is how many recent batches keep their start mark. Commands run in
// first-seen order across batches (D-8), so only the newest one or two
// batches are ever running; an evicted batch falls back to the plain check,
// which only rejects more.
const keepMarks = 8

// batchMarks records, per batch, the frame pipeline's change log at the
// moment the batch's first command started (RFC 0010). A screen change
// captured after that is attributed to the batch itself: the brain planned
// the batch knowing its earlier commands would change the screen, so those
// changes do not make its later commands stale. A change captured between
// based_on_frame and the batch start (an app event, or input before the
// batch) still does. Takeover clears every mark, so after human input the
// plain check applies again. Guarded by session.mu.
type batchMarks struct {
	m     map[string]frames.Mark
	order []string
}

// start marks batch as started now on pipe, unless it already is.
func (b *batchMarks) start(batch string, pipe *frames.Pipeline) {
	if pipe == nil {
		return
	}
	if mk, ok := b.m[batch]; ok && mk.Of(pipe) {
		return
	}
	if b.m == nil {
		b.m = map[string]frames.Mark{}
	}
	if _, ok := b.m[batch]; !ok {
		b.order = append(b.order, batch)
	}
	b.m[batch] = pipe.Mark()
	for len(b.order) > keepMarks {
		delete(b.m, b.order[0])
		b.order = b.order[1:]
	}
}

// get returns the start mark of batch on pipe; false when the batch has not
// started, was evicted or cleared, or started on another pipeline.
func (b *batchMarks) get(batch string, pipe *frames.Pipeline) (frames.Mark, bool) {
	mk, ok := b.m[batch]
	if !ok || !mk.Of(pipe) {
		return frames.Mark{}, false
	}
	return mk, true
}

// clear drops every mark (takeover).
func (b *batchMarks) clear() { b.m, b.order = nil, nil }
