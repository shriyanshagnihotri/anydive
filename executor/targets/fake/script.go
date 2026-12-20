package fake

import (
	"encoding/json"
	"fmt"
	"os"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// script is a FakeScreen (proto/schemas/testing/fake_screen.schema.json)
// with every default applied (ADR-0005).
type script struct {
	display      proto.Display
	commands     []proto.CommandType
	inspectKinds []proto.InspectKind
	overlay      bool
	humanInput   bool
	approval     proto.ApprovalBehavior
	approvalWait time.Duration
	commandTime  time.Duration
	chunkTime    time.Duration
	readbacks    map[proto.InspectKind]json.RawMessage
	url          string // readback.url (RFC 0004); empty: absent
	triggers     []proto.Trigger
}

// AllCommands lists every C-2 command type.
func AllCommands() []proto.CommandType {
	return []proto.CommandType{
		proto.CommandTypeMove, proto.CommandTypeClick, proto.CommandTypeDrag, proto.CommandTypeScroll,
		proto.CommandTypePress, proto.CommandTypeHold, proto.CommandTypeRelease, proto.CommandTypeText,
		proto.CommandTypeWait, proto.CommandTypeInspect, proto.CommandTypeLaunch, proto.CommandTypeStop,
	}
}

// AllInspectKinds lists every inspect kind.
func AllInspectKinds() []proto.InspectKind {
	return []proto.InspectKind{
		proto.InspectKindAccessibility, proto.InspectKindDom, proto.InspectKindText, proto.InspectKindStill,
	}
}

const onePixelPNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

func defaultReadbacks(d proto.Display) map[proto.InspectKind]json.RawMessage {
	tree := json.RawMessage(fmt.Sprintf(
		`{"nodes":[{"role":"window","name":"Fake screen","bounds":{"x":0,"y":0,"width":%d,"height":%d}}]}`,
		d.Width, d.Height))
	return map[proto.InspectKind]json.RawMessage{
		proto.InspectKindAccessibility: tree,
		proto.InspectKindDom:           tree,
		proto.InspectKindText:          json.RawMessage(`{"text":"fake screen"}`),
		proto.InspectKindStill: json.RawMessage(`{"region":{"x":0,"y":0,"width":1,"height":1},` +
			`"image":{"format":"png","data":"` + onePixelPNG + `"}}`),
	}
}

func msOr(p *int64, def int64) time.Duration {
	if p == nil {
		return time.Duration(def) * time.Millisecond
	}
	return time.Duration(*p) * time.Millisecond
}

func boolOr(p *bool, def bool) bool {
	if p == nil {
		return def
	}
	return *p
}

// loadScript reads a FakeScreen file; an empty path gives the defaults.
func loadScript(path string) (*script, error) {
	var fs proto.FakeScreen
	if path != "" {
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, fmt.Errorf("fake: read script: %w", err)
		}
		if err := json.Unmarshal(data, &fs); err != nil {
			return nil, fmt.Errorf("fake: parse script %s: %w", path, err)
		}
	}
	return newScript(fs)
}

func newScript(fs proto.FakeScreen) (*script, error) {
	s := &script{
		display:      proto.Display{ID: "main", Width: 1280, Height: 800, Scale: 1, Primary: true},
		commands:     AllCommands(),
		inspectKinds: AllInspectKinds(),
		overlay:      boolOr(fs.Overlay, true),
		humanInput:   boolOr(fs.HumanInput, true),
		approval:     proto.ApprovalBehaviorTimeout,
		approvalWait: msOr(fs.ApprovalDelayMs, 50),
		commandTime:  msOr(fs.CommandMs, 5),
		chunkTime:    msOr(fs.TextChunkMs, 2),
		triggers:     fs.Triggers,
	}
	if fs.Display != nil {
		s.display = *fs.Display
	}
	if s.display.Width < 1 || s.display.Height < 1 || s.display.Scale <= 0 || s.display.ID == "" {
		return nil, fmt.Errorf("fake: bad display %+v", s.display)
	}
	if fs.Commands != nil {
		s.commands = fs.Commands
	}
	if fs.InspectKinds != nil {
		s.inspectKinds = fs.InspectKinds
	}
	if fs.Approval != nil {
		s.approval = *fs.Approval
	}
	s.readbacks = defaultReadbacks(s.display)
	for k, v := range fs.Readbacks {
		s.readbacks[proto.InspectKind(k)] = v
	}
	if fs.URL != nil {
		s.url = *fs.URL
	}
	for i, t := range s.triggers {
		if t.On.Command == nil && t.On.AfterMs == nil {
			return nil, fmt.Errorf("fake: trigger %d has neither command nor after_ms", i)
		}
		for _, a := range t.Do {
			if !a.Op.Valid() {
				return nil, fmt.Errorf("fake: trigger %d: unknown op %q", i, a.Op)
			}
		}
	}
	return s, nil
}
