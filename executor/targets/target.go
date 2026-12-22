// Package targets defines the C-4 target plugin interface and the registry
// that targets add themselves to by name.
//
// A target adapts one kind of device to the executor core. The core owns the
// queue, freshness, revisions, timing and the WebSocket; a target owns
// capture, input and readback. Stub written by A-1 (A-1.6); owned by A-2 from
// here on (ADR-0004).
package targets

import (
	"context"
	"errors"
	"fmt"
	"image"
	"sort"
	"sync"
	"time"

	"github.com/test-zeus-ai/anydive/executor/internal/proto"
)

// Target is the C-4 interface (contract C-4; see docs/contracts.md).
//
//   - StartCapture delivers raw frames at up to the requested rate. The core
//     does change detection, downscaling and encoding. Keep delivering at
//     about the requested rate while the screen is idle (repeat the last
//     image): the core treats a gap longer than the freshness window as a
//     stalled capture and rejects coordinate commands with stale_frame. A
//     target may also deliver a frame as soon as the screen changes. Frames
//     must not be modified after delivery. *image.RGBA and *image.NRGBA are
//     the fast paths; other image types are converted first. The channel is
//     closed, or ctx ends, when capture stops.
//   - Do blocks until the input is delivered or ctx ends. It must be safe to
//     cancel. The core performs wait and stop itself and calls Do once per
//     text chunk of at most 32 characters, so Do never sees those two
//     types and text is always short.
//   - HumanInput must not report the target's own synthetic events.
//   - ReleaseAll must succeed even after an error or a cancelled Do.
type Target interface {
	Describe(ctx context.Context) (Capabilities, error)
	StartCapture(ctx context.Context, opts CaptureOptions) (<-chan Frame, error)
	Do(ctx context.Context, cmd Command) (Outcome, error)
	Inspect(ctx context.Context, req InspectRequest) (Readback, error)
	HumanInput() <-chan Takeover
	Overlay(ctx context.Context, upd OverlayUpdate) error
	ReleaseAll(ctx context.Context) error
	Close() error
}

// Capabilities is what a target reports for the C-1 hello.
type Capabilities struct {
	// Target is the registered name, e.g. "macos".
	Target string
	// Displays in native pixels with their scale (pixels per point).
	Displays []proto.Display
	// Commands lists the C-2 command types the target can perform.
	Commands []proto.CommandType
	// InspectKinds lists the readback kinds the target supports.
	InspectKinds []proto.InspectKind
	// Overlay is true when the target can show labels, strokes and approval cards.
	Overlay bool
	// HumanInput is true when the target detects human input (takeover).
	HumanInput bool
}

// CaptureOptions configures StartCapture. Excluded apps and windows must
// never appear in delivered frames (C-8, DR-6).
type CaptureOptions struct {
	// Display id; empty means the primary display.
	Display string
	// MaxFPS is the highest rate at which frames may be delivered.
	MaxFPS float64
	// ExcludeApps and ExcludeWindows are removed at capture time.
	ExcludeApps    []string
	ExcludeWindows []string
}

// Frame is one raw capture, before change detection, scaling and encoding.
type Frame struct {
	// Display id the frame was captured from.
	Display string
	// CapturedAt is the capture time on the monotonic clock.
	CapturedAt time.Time
	// Image holds native pixels of the whole display. A target never changes an
	// image it has delivered: the core takes the same image for the same screen.
	Image image.Image
}

// Command is one C-2 command after the core accepted it. The core maps every
// coordinate from frame pixels to display points before calling Do (D-7).
type Command struct {
	// ID is the C-2 command id, for logs and the overlay.
	ID string
	// Type is the C-2 command type.
	Type proto.CommandType
	// Display is the display the coordinates refer to.
	Display string
	// Args is the decoded C-2 args type (*proto.ClickArgs, *proto.TextArgs, ...)
	// with every coordinate in display points.
	Args any
	// Interactive asks for animated pointer moves (C-1 ready).
	Interactive bool
}

// Outcome describes a delivered command.
type Outcome struct {
	// Detail is an optional human-readable note copied into the result.
	Detail string
	// HeldKeys lists every key the target holds down after the command.
	HeldKeys []string
}

// InspectRequest is one inspect command, in display points.
type InspectRequest struct {
	ID       string
	Kind     proto.InspectKind
	Display  string
	Region   *proto.Region
	Query    *proto.InspectQuery
	MaxNodes int
}

// Readback answers an InspectRequest. Payload is *proto.TreePayload for
// accessibility and dom, *proto.TextPayload for text, *proto.StillPayload for
// still. Bounds are in display points; the core maps them to frame pixels.
type Readback struct {
	Kind      proto.InspectKind
	Payload   any
	Truncated bool
	// URL is the top-level document URL when the readback was taken, for
	// targets that know it (RFC 0004); empty otherwise. Targets report it
	// with the fragment and without user name or password.
	URL string
}

// Takeover reports human input or the stop key.
type Takeover struct {
	Kind proto.TakeoverKind
	At   time.Time
}

// OverlayUpdate changes what the overlay shows. Points are display points.
type OverlayUpdate struct {
	Label    *string
	Strokes  []proto.Stroke
	Clear    bool
	Approval *ApprovalCard
	// Action, when set, shows the command the core is about to run: a ghost
	// pointer travelling to its points, a click ripple, a drag path, a scroll
	// mark or a caption (ADR-0013). Targets without it simply ignore it.
	Action *OverlayAction
}

// OverlayActionKind says how an OverlayAction is drawn.
type OverlayActionKind string

// Overlay action kinds (ADR-0013).
const (
	ActionMove   OverlayActionKind = "move"
	ActionClick  OverlayActionKind = "click"
	ActionDrag   OverlayActionKind = "drag"
	ActionScroll OverlayActionKind = "scroll"
	// ActionKey covers press, hold, release, text and launch: a caption only.
	ActionKey OverlayActionKind = "key"
)

// OverlayAction is the core's own visualisation of one command. Points are
// display points. Caption never contains typed text (ADR-0013).
type OverlayAction struct {
	Kind    OverlayActionKind
	Points  []proto.Point
	Button  proto.MouseButton
	Count   int
	Dx, Dy  int64
	Caption string
}

// ApprovalCard is an approval request shown on the overlay.
type ApprovalCard struct {
	CommandID string
	Summary   string
	Deadline  time.Time
	// Handoff asks the person to do something themselves and say when they
	// are done (approval.request class "handoff", RFC 0005): allow means
	// continue, deny means stop. The card reads "Your turn".
	Handoff bool
}

// HandoffClass is the approval.request class of a hand-off (RFC 0005).
const HandoffClass = "handoff"

// Optional interfaces (ADR-0007). The core checks for each with a type
// assertion; a target that does not implement one gets the behaviour
// described on it. None of them changes Target itself.

// Approver lets a target collect a human decision for an approval card
// (C-1 approval.request). The core first shows the card through Overlay, then
// calls Approve with a context that ends at the card's deadline. Approve
// returns allow or deny; an error or the context ending is a deny by timeout.
// A target with an overlay but without Approver shows the card and every
// request ends as a deny by timeout. A target without an overlay is never
// asked: the core denies at once (by unavailable).
type Approver interface {
	Approve(ctx context.Context, card ApprovalCard) (proto.ApprovalDecision, error)
}

// Phase is a point in a command's execution, reported to a PhaseObserver.
type Phase string

// Phases reported to a PhaseObserver.
const (
	// PhaseStart: the command passed every check and its input is about to begin.
	PhaseStart Phase = "start"
	// PhaseFinish: the input is done and the result is not yet sent.
	PhaseFinish Phase = "finish"
)

// PhaseObserver is told when every command, including the ones the core
// performs itself (wait, stop), reaches PhaseStart and PhaseFinish. An error
// at PhaseStart fails the command exactly like an error from Do; errors at
// PhaseFinish are logged and ignored. The context ends with the command's
// deadline or a takeover. Scripted targets use it to fire triggers; real
// targets do not need it.
type PhaseObserver interface {
	CommandPhase(ctx context.Context, id string, phase Phase) error
}

// WindowTracker is implemented by targets that know which app and window
// input lands in (RFC 0002). The core asks before and after each input
// command: before, to refuse a command when another app came to the front on
// its own; after, to report the action window on the result. Calls must be
// fast (the core bounds them to a few hundred milliseconds). Targets without
// it report no window and are never refused for a focus change.
type WindowTracker interface {
	ActionWindow(ctx context.Context) (Window, error)
}

// WindowActivator is implemented by targets that can bring an app back to the
// front (RFC 0011). The core calls it only when another app came forward on
// its own, with no command and no human input to explain it: a notification,
// a popup, a background app activating itself. It must not move the pointer
// or send keys. Returning nil means the request was made; the core checks
// the front window afterwards.
type WindowActivator interface {
	ActivateWindow(ctx context.Context, pid int64) error
}

// Window is the frontmost app and its focused window.
type Window struct {
	// App is the application name; PID identifies it.
	App string
	PID int64
	// Title of the focused window; empty when unknown.
	Title string
	// Display is the id of the display holding most of the window; empty
	// when unknown. Bounds are in display points of that display.
	Display string
	Bounds  *proto.Region
	// ActivatedAt is when App came to the front; zero when unknown.
	ActivatedAt time.Time
}

// ConnectionDropper is implemented by scripted targets that simulate a lost
// network. Whenever a value arrives on the channel the core ends the current
// session as on a disconnect (releasing all input) and drops the brain's
// connection without a close frame.
type ConnectionDropper interface {
	DropConnection() <-chan struct{}
}

// Error is how a target reports a C-3 failure from Do or Inspect. Code is
// permission_missing, unsupported or target_error. Any other error from a
// target is reported as target_error.
type Error struct {
	Code   proto.ResultErrorCode
	Detail string
}

func (e *Error) Error() string { return fmt.Sprintf("%s: %s", e.Code, e.Detail) }

// CodeOf returns the C-3 code for an error returned by a target.
func CodeOf(err error) proto.ResultErrorCode {
	var te *Error
	if errors.As(err, &te) {
		return te.Code
	}
	return proto.ResultErrorCodeTargetError
}

// Factory builds a target. Options come from the executor's command line.
type Factory func(ctx context.Context, options map[string]string) (Target, error)

var (
	mu       sync.RWMutex
	registry = map[string]Factory{}
)

// Register adds a target factory by name: macos, browser, fake, and later
// windows, linux, android, ios. It panics on a duplicate name, so it belongs
// in an init function.
func Register(name string, f Factory) {
	mu.Lock()
	defer mu.Unlock()
	if _, dup := registry[name]; dup {
		panic("targets: duplicate target " + name)
	}
	registry[name] = f
}

// Lookup returns the factory registered under name.
func Lookup(name string) (Factory, bool) {
	mu.RLock()
	defer mu.RUnlock()
	f, ok := registry[name]
	return f, ok
}

// Names lists the registered targets in sorted order.
func Names() []string {
	mu.RLock()
	defer mu.RUnlock()
	names := make([]string, 0, len(registry))
	for n := range registry {
		names = append(names, n)
	}
	sort.Strings(names)
	return names
}
