package main

import (
	"sort"
	"sync"
	"time"

	"github.com/shriyanshagnihotri/anydive/mocks/executor/internal/proto"
)

// change is one scripted screen change, in display pixels.
type change struct {
	at     time.Time
	region proto.Region
}

// device is the fake machine. It outlives sessions, so keys held in one
// session stay held unless the executor releases them (C-1 rule 5).
type device struct {
	mu          sync.Mutex
	held        map[string]bool
	changes     []change
	stalled     bool
	lastCapture time.Time
	changed     chan struct{} // closed and replaced on every change
}

func newDevice() *device {
	return &device{held: map[string]bool{}, changed: make(chan struct{})}
}

func (d *device) hold(key string) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.held[key] = true
}

func (d *device) release(key string) {
	d.mu.Lock()
	defer d.mu.Unlock()
	delete(d.held, key)
}

func (d *device) releaseAll() {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.held = map[string]bool{}
}

// heldKeys returns the held keys, sorted and never nil.
func (d *device) heldKeys() []string {
	d.mu.Lock()
	defer d.mu.Unlock()
	keys := make([]string, 0, len(d.held))
	for k := range d.held {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

func (d *device) change(r proto.Region) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.changes = append(d.changes, change{at: time.Now(), region: r})
	close(d.changed)
	d.changed = make(chan struct{})
}

// changeState returns the number of changes so far and a channel closed on
// the next change.
func (d *device) changeState() (int, <-chan struct{}) {
	d.mu.Lock()
	defer d.mu.Unlock()
	return len(d.changes), d.changed
}

// changesSince returns the changes with index >= from.
func (d *device) changesSince(from int) []change {
	d.mu.Lock()
	defer d.mu.Unlock()
	if from >= len(d.changes) {
		return nil
	}
	return append([]change(nil), d.changes[from:]...)
}

func (d *device) setStalled(v bool) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.stalled = v
}

// capture records a capture unless capture is stalled; it reports whether
// it captured.
func (d *device) capture(now time.Time) bool {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.stalled {
		return false
	}
	d.lastCapture = now
	return true
}

func (d *device) captureAge(now time.Time) time.Duration {
	d.mu.Lock()
	defer d.mu.Unlock()
	return now.Sub(d.lastCapture)
}

func intersects(a, b proto.Region) bool {
	return a.X < b.X+b.Width && b.X < a.X+a.Width && a.Y < b.Y+b.Height && b.Y < a.Y+a.Height
}

func union(a, b proto.Region) proto.Region {
	x0, y0 := min(a.X, b.X), min(a.Y, b.Y)
	x1, y1 := max(a.X+a.Width, b.X+b.Width), max(a.Y+a.Height, b.Y+b.Height)
	return proto.Region{X: x0, Y: y0, Width: x1 - x0, Height: y1 - y0}
}
