// Package frames is the executor's frame pipeline (A-2.3, C-1 frame,
// ADR-0002). It takes raw captures from a target, hashes every 8x8-pixel
// tile, keeps per-tile change history for freshness checks (A-2.4), and sends
// a downscaled, encoded frame only when the screen changed, never closer than
// 1/max_fps apart (judged on capture times).
package frames

import (
	"context"
	"fmt"
	"image"
	"sync"
	"time"

	"github.com/test-zeus-ai/anydive/executor/internal/geom"
	"github.com/test-zeus-ai/anydive/executor/internal/proto"
	"github.com/test-zeus-ai/anydive/executor/targets"
)

// KeepFrames is how many sent frames stay known for freshness (ADR-0002: >= 64).
const KeepFrames = 64

// DefaultTolerance is the largest per-channel change of a tile mean that
// still counts as unchanged.
const DefaultTolerance = 2

// Config sets up a pipeline for one session.
type Config struct {
	// Display is the captured display (native pixels and scale).
	Display proto.Display
	// MaxFPS, MaxWidth and Format come from ready.capture.
	MaxFPS   float64
	MaxWidth int
	Format   proto.ImageFormat
	// Tolerance per tile channel; 0 means DefaultTolerance.
	Tolerance int
	// Start is the session clock origin for captured_at_us.
	Start time.Time
	// Send delivers a frame to the brain. An error stops the pipeline.
	Send func(proto.FrameBody) error
	// FirstFrame numbers the first frame FirstFrame+1, so frame ids stay
	// unique when a session moves to another display with a new pipeline.
	FirstFrame int
}

// Info describes a sent frame.
type Info struct {
	ID string
	// Seq is the capture sequence number the frame shows.
	Seq        uint64
	CapturedAt time.Time
	Mapper     geom.Mapper
}

// Pipeline processes the captures of one session. Its query methods are safe
// for concurrent use with Run.
type Pipeline struct {
	cfg      Config
	grid     grid
	mapper   geom.Mapper
	interval time.Duration
	tol      int

	mu          sync.Mutex
	seq         uint64
	lastCapture time.Time
	ref         []uint8  // per-tile reference means for the change log
	lastChange  []uint64 // capture seq of each tile's latest change
	changeCh    chan struct{}
	sentMeans   []uint8
	sentHash    uint64
	sentAt      time.Time
	sent        bool
	n           int
	frames      map[string]Info
	order       []string
	scratch     []uint8     // tile means of lastImage
	lastImage   image.Image // the capture before this one
	dropped     int
	// synced is the capture time of the newest capture the brain has seen:
	// either it was sent, or it equals the last sent frame. syncCh is closed
	// and replaced when synced moves.
	synced time.Time
	syncCh chan struct{}
}

// New builds a pipeline for cfg.
func New(cfg Config) *Pipeline {
	if cfg.Tolerance <= 0 {
		cfg.Tolerance = DefaultTolerance
	}
	nw, nh := int(cfg.Display.Width), int(cfg.Display.Height)
	fw, fh := geom.FrameSize(nw, nh, cfg.MaxWidth)
	g := newGrid(nw, nh)
	return &Pipeline{
		cfg:        cfg,
		grid:       g,
		mapper:     geom.NewMapper(cfg.Display, fw, fh),
		interval:   time.Duration(float64(time.Second) / cfg.MaxFPS),
		tol:        cfg.Tolerance,
		lastChange: make([]uint64, g.tiles()),
		changeCh:   make(chan struct{}),
		syncCh:     make(chan struct{}),
		frames:     map[string]Info{},
		n:          cfg.FirstFrame,
	}
}

// Mapper is the coordinate mapping of this session's frames.
func (p *Pipeline) Mapper() geom.Mapper { return p.mapper }

// Run consumes captures until in closes or ctx ends. It returns the error
// from Send, if any.
func (p *Pipeline) Run(ctx context.Context, in <-chan targets.Frame) error {
	for {
		select {
		case <-ctx.Done():
			return nil
		case f, ok := <-in:
			if !ok {
				return nil
			}
			if err := p.Process(f); err != nil {
				return err
			}
		}
	}
}

// Process handles one capture: change log, then maybe a frame to the brain.
func (p *Pipeline) Process(f targets.Frame) error {
	if f.Image == nil {
		return nil
	}
	b := f.Image.Bounds()
	if b.Dx() != p.grid.w || b.Dy() != p.grid.h {
		p.mu.Lock()
		p.dropped++
		p.mu.Unlock()
		return nil // not this display's size; never guess a mapping
	}
	at := f.CapturedAt
	if at.IsZero() {
		at = time.Now()
	}
	img := toRGBA(f.Image)
	// Targets repeat the same image while the screen is idle; its means are known.
	if f.Image != p.lastImage {
		p.scratch = tileMeans(img, p.grid, p.scratch)
		p.lastImage = f.Image
	}
	means := p.scratch

	p.mu.Lock()
	p.seq++
	if at.After(p.lastCapture) {
		p.lastCapture = at
	}
	changed := false
	if p.ref == nil {
		p.ref = append([]uint8(nil), means...)
	} else {
		for t := range p.lastChange {
			if tileDiffers(means, p.ref, t, p.tol) {
				copy(p.ref[3*t:3*t+3], means[3*t:3*t+3])
				p.lastChange[t] = p.seq
				changed = true
			}
		}
	}
	if changed {
		close(p.changeCh)
		p.changeCh = make(chan struct{})
	}
	send, same, region := p.decideLocked(means, at)
	var info Info
	if send {
		info = p.registerLocked(means, at)
	} else if same {
		p.syncLocked(at)
	}
	p.mu.Unlock()
	if !send {
		return nil
	}
	if err := p.emit(info, img, region); err != nil {
		return err
	}
	// Only now is the frame on the wire, ahead of anything sent later.
	p.mu.Lock()
	p.syncLocked(at)
	p.mu.Unlock()
	return nil
}

func (p *Pipeline) syncLocked(at time.Time) {
	if at.After(p.synced) {
		p.synced = at
		close(p.syncCh)
		p.syncCh = make(chan struct{})
	}
}

// WaitShown blocks until the brain has been sent a frame that shows the
// screen as captured at or after t: a frame captured then was sent, or a
// capture from then equalled the last sent frame. It returns false when
// within passes or ctx ends first.
func (p *Pipeline) WaitShown(ctx context.Context, t time.Time, within time.Duration) bool {
	timer := time.NewTimer(within)
	defer timer.Stop()
	for {
		p.mu.Lock()
		ok, ch := !p.synced.Before(t), p.syncCh
		p.mu.Unlock()
		if ok {
			return true
		}
		select {
		case <-ch:
		case <-timer.C:
			return false
		case <-ctx.Done():
			return false
		}
	}
}

// decideLocked reports whether the capture is sent, whether it equals the
// last sent frame, and its changed region (nil for the first frame).
func (p *Pipeline) decideLocked(means []uint8, at time.Time) (send, same bool, region *proto.Region) {
	if !p.sent {
		return true, false, nil
	}
	var box geom.Rect
	for t := 0; t < p.grid.tiles(); t++ {
		if tileDiffers(means, p.sentMeans, t, p.tol) {
			x, y := (t%p.grid.tx)*TileSize, (t/p.grid.tx)*TileSize
			box = box.Union(geom.Rect{X0: x, Y0: y, X1: min(x+TileSize, p.grid.w), Y1: min(y+TileSize, p.grid.h)})
		}
	}
	if box.Empty() {
		return false, true, nil
	}
	if at.Sub(p.sentAt) < p.interval {
		return false, false, nil
	}
	r := p.mapper.NativeToFrame(box).Region()
	return true, false, &r
}

func (p *Pipeline) registerLocked(means []uint8, at time.Time) Info {
	p.sent, p.sentAt = true, at
	p.sentMeans = append(p.sentMeans[:0], means...)
	p.sentHash = frameHash(means)
	p.n++
	info := Info{ID: fmt.Sprintf("f-%06d", p.n), Seq: p.seq, CapturedAt: at, Mapper: p.mapper}
	p.frames[info.ID] = info
	p.order = append(p.order, info.ID)
	if len(p.order) > KeepFrames {
		delete(p.frames, p.order[0])
		p.order = p.order[1:]
	}
	return info
}

func (p *Pipeline) emit(info Info, img *image.RGBA, region *proto.Region) error {
	small := downscale(img, p.mapper.FrameW, p.mapper.FrameH)
	enc, err := encode(small, p.cfg.Format)
	if err != nil {
		return err
	}
	p.mu.Lock()
	hash := p.sentHash
	p.mu.Unlock()
	body := proto.FrameBody{
		FrameID:       info.ID,
		CapturedAtUs:  max(0, info.CapturedAt.Sub(p.cfg.Start).Microseconds()),
		Display:       p.cfg.Display.ID,
		Width:         int64(p.mapper.FrameW),
		Height:        int64(p.mapper.FrameH),
		Hash:          fmt.Sprintf("%016x", hash),
		ChangedRegion: region,
		Image:         enc,
	}
	return p.cfg.Send(body)
}

// Lookup returns a sent frame that is still remembered.
func (p *Pipeline) Lookup(id string) (Info, bool) {
	p.mu.Lock()
	defer p.mu.Unlock()
	i, ok := p.frames[id]
	return i, ok
}

// Latest returns the most recent sent frame.
func (p *Pipeline) Latest() (Info, bool) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if len(p.order) == 0 {
		return Info{}, false
	}
	return p.frames[p.order[len(p.order)-1]], true
}

// LastCapture is the capture time of the newest processed capture (zero
// before the first).
func (p *Pipeline) LastCapture() time.Time {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.lastCapture
}

// ChangedSince reports whether any tile overlapping r (native pixels)
// changed in a capture after seq.
func (p *Pipeline) ChangedSince(seq uint64, r geom.Rect) bool {
	r = r.Intersect(geom.Rect{X1: p.grid.w, Y1: p.grid.h})
	if r.Empty() {
		return false
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	for ty := r.Y0 / TileSize; ty <= (r.Y1-1)/TileSize; ty++ {
		for tx := r.X0 / TileSize; tx <= (r.X1-1)/TileSize; tx++ {
			if p.lastChange[ty*p.grid.tx+tx] > seq {
				return true
			}
		}
	}
	return false
}

// Mark is a copy of the per-tile change log at one moment: which capture
// last changed each tile up to then. The session takes one when a batch
// starts, so later checks of that batch can ignore the batch's own changes.
type Mark struct {
	p    *Pipeline
	seq  uint64
	last []uint64
}

// Mark copies the change log as of the newest processed capture.
func (p *Pipeline) Mark() Mark {
	p.mu.Lock()
	defer p.mu.Unlock()
	return Mark{p: p, seq: p.seq, last: append([]uint64(nil), p.lastChange...)}
}

// Seq is the newest capture included in the mark.
func (m Mark) Seq() uint64 { return m.seq }

// Of reports whether m was taken from p.
func (m Mark) Of(p *Pipeline) bool { return m.p == p && p != nil }

// ChangedBefore reports whether any tile overlapping r (native pixels)
// changed in a capture after seq and no later than the mark m. Changes after
// the mark are not seen. m must come from p.
func (p *Pipeline) ChangedBefore(m Mark, seq uint64, r geom.Rect) bool {
	if !m.Of(p) {
		return p.ChangedSince(seq, r)
	}
	r = r.Intersect(geom.Rect{X1: p.grid.w, Y1: p.grid.h})
	if r.Empty() || seq >= m.seq {
		return false
	}
	for ty := r.Y0 / TileSize; ty <= (r.Y1-1)/TileSize; ty++ {
		for tx := r.X0 / TileSize; tx <= (r.X1-1)/TileSize; tx++ {
			if m.last[ty*p.grid.tx+tx] > seq {
				return true
			}
		}
	}
	return false
}

// Changes returns a channel closed at the next detected screen change.
func (p *Pipeline) Changes() <-chan struct{} {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.changeCh
}

// Stats are pipeline counters for C-11 and logs.
type Stats struct {
	Captures uint64
	Sent     int
	Dropped  int
}

// Stats returns the counters so far.
func (p *Pipeline) Stats() Stats {
	p.mu.Lock()
	defer p.mu.Unlock()
	return Stats{Captures: p.seq, Sent: p.n, Dropped: p.dropped}
}
