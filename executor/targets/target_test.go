package targets

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"sync"
	"testing"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
)

// nopTarget proves the interface is implementable with the declared types.
type nopTarget struct{ human chan Takeover }

func (n *nopTarget) Describe(context.Context) (Capabilities, error) {
	return Capabilities{Target: "nop"}, nil
}
func (n *nopTarget) StartCapture(context.Context, CaptureOptions) (<-chan Frame, error) {
	return make(chan Frame), nil
}
func (n *nopTarget) Do(context.Context, Command) (Outcome, error) {
	return Outcome{HeldKeys: []string{}}, nil
}
func (n *nopTarget) Inspect(context.Context, InspectRequest) (Readback, error) {
	return Readback{}, &Error{Code: proto.ResultErrorCodeUnsupported, Detail: "nop"}
}
func (n *nopTarget) HumanInput() <-chan Takeover                  { return n.human }
func (n *nopTarget) Overlay(context.Context, OverlayUpdate) error { return nil }
func (n *nopTarget) ReleaseAll(context.Context) error             { return nil }
func (n *nopTarget) Close() error                                 { return nil }

var _ Target = (*nopTarget)(nil)

// registerNop runs once per process so the test also passes with -count=N
// (Register panics on a duplicate name by design).
var registerNop, registerDup sync.Once

func TestRegistry(t *testing.T) {
	registerNop.Do(func() {
		Register("nop-test", func(context.Context, map[string]string) (Target, error) {
			return &nopTarget{}, nil
		})
	})
	f, ok := Lookup("nop-test")
	if !ok {
		t.Fatal("registered target not found")
	}
	tg, err := f(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	caps, _ := tg.Describe(context.Background())
	if caps.Target != "nop" {
		t.Errorf("Describe().Target = %q", caps.Target)
	}
	if !slices.Contains(Names(), "nop-test") {
		t.Errorf("Names() = %v", Names())
	}
	if _, ok := Lookup("missing"); ok {
		t.Error("Lookup(missing) found something")
	}
}

func TestRegisterDuplicatePanics(t *testing.T) {
	f := func(context.Context, map[string]string) (Target, error) { return nil, nil }
	registerDup.Do(func() { Register("dup-test", f) })
	defer func() {
		if recover() == nil {
			t.Error("duplicate Register did not panic")
		}
	}()
	Register("dup-test", f)
}

func TestCodeOf(t *testing.T) {
	tg := &nopTarget{}
	_, err := tg.Inspect(context.Background(), InspectRequest{})
	if got := CodeOf(fmt.Errorf("wrapped: %w", err)); got != proto.ResultErrorCodeUnsupported {
		t.Errorf("CodeOf(wrapped unsupported) = %q", got)
	}
	if got := CodeOf(errors.New("boom")); got != proto.ResultErrorCodeTargetError {
		t.Errorf("CodeOf(plain) = %q", got)
	}
}
