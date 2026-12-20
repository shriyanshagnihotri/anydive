package session

import (
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"unicode/utf8"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// idPattern is common.schema.json Id.
var idPattern = regexp.MustCompile(`^[A-Za-z0-9._:-]{1,64}$`)

// coordinateTypes need based_on_frame when ready (command.schema.json).
var coordinateTypes = map[proto.CommandType]bool{
	proto.CommandTypeMove: true, proto.CommandTypeClick: true,
	proto.CommandTypeDrag: true, proto.CommandTypeScroll: true,
}

// validateCommand applies command.schema.json and args.schema.json. A
// failure is a bad_message: no result, id not registered (ADR-0002). It
// returns the decoded args for a ready command.
func validateCommand(c proto.Command) (any, error) {
	switch {
	case !idPattern.MatchString(c.ID):
		return nil, fmt.Errorf("bad id %q", c.ID)
	case !idPattern.MatchString(c.Batch):
		return nil, fmt.Errorf("bad batch %q", c.Batch)
	case c.Revision < 0:
		return nil, errors.New("revision must be >= 0")
	case !c.State.Valid():
		return nil, fmt.Errorf("bad state %q", c.State)
	case !c.Type.Valid():
		return nil, fmt.Errorf("unknown command type %q", c.Type)
	case c.DeadlineMs != nil && (*c.DeadlineMs < 1 || *c.DeadlineMs > 120000):
		return nil, errors.New("deadline_ms must be 1..120000")
	case c.BasedOnFrame != nil && !idPattern.MatchString(*c.BasedOnFrame):
		return nil, fmt.Errorf("bad based_on_frame %q", *c.BasedOnFrame)
	}
	if c.State != proto.CommandStateReady {
		return nil, nil // args optional; checked when it becomes ready
	}
	if len(c.Args) == 0 || string(c.Args) == "null" {
		return nil, errors.New("a ready command needs args")
	}
	if err := requireKeys(c.Type, c.Args); err != nil {
		return nil, fmt.Errorf("args: %w", err)
	}
	args, err := c.DecodeArgs()
	if err != nil {
		return nil, fmt.Errorf("args: %w", err)
	}
	if err := validateArgs(args); err != nil {
		return nil, fmt.Errorf("args: %w", err)
	}
	if c.BasedOnFrame == nil {
		if coordinateTypes[c.Type] {
			return nil, fmt.Errorf("a ready %s needs based_on_frame", c.Type)
		}
	}
	return args, nil
}

func validButton(b *proto.MouseButton) bool { return b == nil || b.Valid() }

func validKey(k string) bool { n := utf8.RuneCountInString(k); return n >= 1 && n <= 32 }

func validDuration(d *int64) bool { return d == nil || (*d >= 0 && *d <= 5000) }

func validArea(r *proto.Region) bool { return r == nil || (r.Width >= 1 && r.Height >= 1) }

func validateArgs(args any) error {
	switch a := args.(type) {
	case *proto.MoveArgs:
		if !validDuration(a.DurationMs) {
			return errors.New("duration_ms must be 0..5000")
		}
	case *proto.ClickArgs:
		if !validButton(a.Button) {
			return errors.New("bad button")
		}
		if a.Count != nil && (*a.Count < 1 || *a.Count > 3) {
			return errors.New("count must be 1..3")
		}
		if len(a.Modifiers) > 4 {
			return errors.New("at most 4 modifiers")
		}
		seen := map[proto.Modifier]bool{}
		for _, m := range a.Modifiers {
			if !m.Valid() || seen[m] {
				return fmt.Errorf("bad or repeated modifier %q", m)
			}
			seen[m] = true
		}
	case *proto.DragArgs:
		if !validButton(a.Button) || !validDuration(a.DurationMs) {
			return errors.New("bad button or duration_ms")
		}
		if a.Path != nil && (len(a.Path) < 1 || len(a.Path) > 500) {
			return errors.New("path must have 1..500 points")
		}
		if a.Steps != nil && (*a.Steps < 2 || *a.Steps > 2000) {
			return errors.New("steps must be 2..2000")
		}
		if a.Easing != nil && !a.Easing.Valid() {
			return errors.New("bad easing")
		}
	case *proto.ScrollArgs:
	case *proto.PressArgs:
		if len(a.Keys) < 1 || len(a.Keys) > 6 {
			return errors.New("keys must have 1..6 entries")
		}
		for _, k := range a.Keys {
			if !validKey(k) {
				return fmt.Errorf("bad key %q", k)
			}
		}
	case *proto.HoldArgs:
		if !validKey(a.Key) {
			return errors.New("bad key")
		}
	case *proto.ReleaseArgs:
		if !validKey(a.Key) {
			return errors.New("bad key")
		}
	case *proto.TextArgs:
		if n := utf8.RuneCountInString(a.Text); n < 1 || n > 10000 {
			return errors.New("text must be 1..10000 characters")
		}
	case *proto.WaitArgs:
		if a.Ms < 0 || a.Ms > 10000 {
			return errors.New("ms must be 0..10000")
		}
	case *proto.InspectArgs:
		if !a.Kind.Valid() || !validArea(a.Region) {
			return errors.New("bad kind or region")
		}
		if a.MaxNodes != nil && (*a.MaxNodes < 1 || *a.MaxNodes > 2000) {
			return errors.New("max_nodes must be 1..2000")
		}
	case *proto.LaunchArgs:
		if (a.App == nil) == (a.URL == nil) {
			return errors.New("exactly one of app or url")
		}
		if (a.App != nil && *a.App == "") || (a.URL != nil && *a.URL == "") {
			return errors.New("empty app or url")
		}
	case *proto.StopArgs:
		if !a.Outcome.Valid() || utf8.RuneCountInString(a.Reason) > 2000 {
			return errors.New("bad outcome or reason")
		}
	default:
		return fmt.Errorf("unexpected args %T", args)
	}
	return nil
}

// requiredKeys are the required properties of each args object; a zero
// value from a missing key must never reach the target (a click at 0,0).
var requiredKeys = map[proto.CommandType][]string{
	proto.CommandTypeMove:    {"x", "y"},
	proto.CommandTypeClick:   {"x", "y"},
	proto.CommandTypeDrag:    {"from", "to"},
	proto.CommandTypeScroll:  {"x", "y", "dx", "dy"},
	proto.CommandTypePress:   {"keys"},
	proto.CommandTypeHold:    {"key"},
	proto.CommandTypeRelease: {"key"},
	proto.CommandTypeText:    {"text"},
	proto.CommandTypeWait:    {"ms"},
	proto.CommandTypeInspect: {"kind"},
	proto.CommandTypeStop:    {"outcome", "reason"},
}

func requireKeys(t proto.CommandType, raw json.RawMessage) error {
	var m map[string]json.RawMessage
	if err := json.Unmarshal(raw, &m); err != nil {
		return errors.New("args must be an object")
	}
	for _, k := range requiredKeys[t] {
		if v, ok := m[k]; !ok || string(v) == "null" {
			return fmt.Errorf("missing %s", k)
		}
	}
	if t == proto.CommandTypeDrag {
		for _, k := range []string{"from", "to"} {
			var p map[string]json.RawMessage
			if json.Unmarshal(m[k], &p) != nil || p["x"] == nil || p["y"] == nil {
				return fmt.Errorf("%s needs x and y", k)
			}
		}
	}
	return nil
}
