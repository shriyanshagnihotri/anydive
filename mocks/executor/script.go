package main

import (
	"encoding/json"
	"fmt"
	"os"
	"slices"
	"sync"
	"time"

	"github.com/shriyanshagnihotri/anydive/mocks/executor/internal/proto"
)

// script is a FakeScreen with defaults applied (proto/schemas/testing).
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
	url          *string // readback.url (RFC 0004); nil: absent

	mu       sync.Mutex
	triggers []proto.Trigger
	fired    []bool
}

func allCommands() []proto.CommandType {
	return []proto.CommandType{
		proto.CommandTypeMove, proto.CommandTypeClick, proto.CommandTypeDrag, proto.CommandTypeScroll,
		proto.CommandTypePress, proto.CommandTypeHold, proto.CommandTypeRelease, proto.CommandTypeText,
		proto.CommandTypeWait, proto.CommandTypeInspect, proto.CommandTypeLaunch, proto.CommandTypeStop,
	}
}

func allInspectKinds() []proto.InspectKind {
	return []proto.InspectKind{
		proto.InspectKindAccessibility, proto.InspectKindDom, proto.InspectKindText, proto.InspectKindStill,
	}
}

const onePixelPNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

func defaultReadbacks() map[proto.InspectKind]json.RawMessage {
	tree := json.RawMessage(`{"nodes":[{"role":"window","name":"Fake screen","bounds":{"x":0,"y":0,"width":1280,"height":800}}]}`)
	return map[proto.InspectKind]json.RawMessage{
		proto.InspectKindAccessibility: tree,
		proto.InspectKindDom:           tree,
		proto.InspectKindText:          json.RawMessage(`{"text":"fake screen"}`),
		proto.InspectKindStill: json.RawMessage(`{"region":{"x":0,"y":0,"width":1,"height":1},"image":{"format":"png","data":"` +
			onePixelPNG + `"}}`),
	}
}

func ms(p *int64, def int64) time.Duration {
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
			return nil, fmt.Errorf("read script: %w", err)
		}
		if err := json.Unmarshal(data, &fs); err != nil {
			return nil, fmt.Errorf("parse script %s: %w", path, err)
		}
	}
	s := &script{
		display:      proto.Display{ID: "main", Width: 1280, Height: 800, Scale: 1, Primary: true},
		commands:     allCommands(),
		inspectKinds: allInspectKinds(),
		overlay:      boolOr(fs.Overlay, true),
		humanInput:   boolOr(fs.HumanInput, true),
		approval:     proto.ApprovalBehaviorTimeout,
		approvalWait: ms(fs.ApprovalDelayMs, 50),
		commandTime:  ms(fs.CommandMs, 5),
		chunkTime:    ms(fs.TextChunkMs, 2),
		readbacks:    defaultReadbacks(),
		triggers:     fs.Triggers,
		fired:        make([]bool, len(fs.Triggers)),
	}
	if fs.Display != nil {
		s.display = *fs.Display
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
	for k, v := range fs.Readbacks {
		s.readbacks[proto.InspectKind(k)] = v
	}
	s.url = fs.URL
	return s, nil
}

func (s *script) supports(t proto.CommandType) bool { return slices.Contains(s.commands, t) }

func (s *script) supportsKind(k proto.InspectKind) bool { return slices.Contains(s.inspectKinds, k) }

// take returns the actions of every unfired trigger matching match, marking
// them fired. Triggers fire at most once per process.
func (s *script) take(match func(on proto.TriggerOn) bool) []proto.Action {
	s.mu.Lock()
	defer s.mu.Unlock()
	var out []proto.Action
	for i, t := range s.triggers {
		if !s.fired[i] && match(t.On) {
			s.fired[i] = true
			out = append(out, t.Do...)
		}
	}
	return out
}

// commandActions returns the actions for command id reaching phase.
func (s *script) commandActions(id string, phase proto.TriggerPhase) []proto.Action {
	return s.take(func(on proto.TriggerOn) bool {
		p := proto.TriggerPhaseStart
		if on.Phase != nil {
			p = *on.Phase
		}
		return on.Command != nil && *on.Command == id && p == phase
	})
}

// timedTriggers returns the after_ms triggers, without marking them fired.
func (s *script) timedTriggers() []int {
	s.mu.Lock()
	defer s.mu.Unlock()
	var idx []int
	for i, t := range s.triggers {
		if !s.fired[i] && t.On.AfterMs != nil && t.On.Command == nil {
			idx = append(idx, i)
		}
	}
	return idx
}

// fire marks trigger i fired and returns its actions, or nil if already fired.
func (s *script) fire(i int) []proto.Action {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.fired[i] {
		return nil
	}
	s.fired[i] = true
	return s.triggers[i].Do
}

func (s *script) afterMs(i int) time.Duration {
	return time.Duration(*s.triggers[i].On.AfterMs) * time.Millisecond
}
