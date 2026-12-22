package macos

import (
	"encoding/json"

	"github.com/test-zeus-ai/anydive/executor/internal/proto"
)

// C-5 message shapes (ADR-0006). Every coordinate is in display points
// relative to the top-left corner of the display named in the message.

// DisplayGeometry is one display in points and pixels. Retina displays have
// twice as many pixels as points, so both are kept.
type DisplayGeometry struct {
	ID           string  `json:"id"`
	X            float64 `json:"x"`
	Y            float64 `json:"y"`
	WidthPoints  float64 `json:"width_points"`
	HeightPoints float64 `json:"height_points"`
	WidthPixels  int64   `json:"width_pixels"`
	HeightPixels int64   `json:"height_pixels"`
	Scale        float64 `json:"scale"`
	Primary      bool    `json:"primary"`
}

// Permissions is the helper's macOS permission state from preflight calls.
type Permissions struct {
	ScreenRecording bool `json:"screen_recording"`
	Accessibility   bool `json:"accessibility"`
	InputMonitoring bool `json:"input_monitoring"`
	PostEvents      bool `json:"post_events"`
}

type describeResult struct {
	ShimVersion  string              `json:"shim_version"`
	Protocol     string              `json:"protocol"`
	Displays     []DisplayGeometry   `json:"displays"`
	Permissions  Permissions         `json:"permissions"`
	Commands     []proto.CommandType `json:"commands"`
	InspectKinds []proto.InspectKind `json:"inspect_kinds"`
	// FrameFormats is absent from helpers older than ADR-0022, which send png.
	FrameFormats []string `json:"frame_formats"`
}

// Frame formats of capture.start. A formatBinary frame has no data field: its
// pixels follow the notification line as raw bytes (ADR-0022).
const (
	formatPNG    = "png"
	formatRaw    = "raw"
	formatBinary = "binary"
)

type captureStartParams struct {
	Display        string   `json:"display,omitempty"`
	MaxFPS         float64  `json:"max_fps"`
	Format         string   `json:"format,omitempty"`
	ExcludeApps    []string `json:"exclude_apps,omitempty"`
	ExcludeWindows []string `json:"exclude_windows,omitempty"`
}

type captureStartResult struct {
	Display string  `json:"display"`
	Width   int     `json:"width"`
	Height  int     `json:"height"`
	Scale   float64 `json:"scale"`
}

type inputParams struct {
	ID          string            `json:"id"`
	Display     string            `json:"display,omitempty"`
	Type        proto.CommandType `json:"type"`
	Args        json.RawMessage   `json:"args"`
	Interactive bool              `json:"interactive"`
}

type inputResult struct {
	HeldKeys []string `json:"held_keys"`
	Detail   string   `json:"detail,omitempty"`
}

type cancelParams struct {
	Request int64 `json:"request"`
}

type rect struct {
	X      float64 `json:"x"`
	Y      float64 `json:"y"`
	Width  float64 `json:"width"`
	Height float64 `json:"height"`
}

type inspectParams struct {
	ID       string              `json:"id"`
	Kind     proto.InspectKind   `json:"kind"`
	Display  string              `json:"display,omitempty"`
	Region   *rect               `json:"region,omitempty"`
	Query    *proto.InspectQuery `json:"query,omitempty"`
	MaxNodes int                 `json:"max_nodes,omitempty"`
}

type inspectResult struct {
	Kind      proto.InspectKind `json:"kind"`
	Payload   json.RawMessage   `json:"payload"`
	Truncated bool              `json:"truncated"`
}

type overlayPoint struct {
	X float64 `json:"x"`
	Y float64 `json:"y"`
}

type overlayStroke struct {
	Points []overlayPoint    `json:"points"`
	Kind   *proto.StrokeKind `json:"kind,omitempty"`
}

type approvalCard struct {
	CommandID string `json:"command_id"`
	Summary   string `json:"summary"`
	TimeoutMs int64  `json:"timeout_ms"`
	Kind      string `json:"kind,omitempty"` // "handoff"; absent for approval (ADR-0013)
}

type overlayParams struct {
	Display        string          `json:"display,omitempty"`
	Label          *string         `json:"label,omitempty"`
	Strokes        []overlayStroke `json:"strokes,omitempty"`
	Clear          bool            `json:"clear,omitempty"`
	Approval       *approvalCard   `json:"approval,omitempty"`
	CancelApproval string          `json:"cancel_approval,omitempty"`
	Action         *overlayAction  `json:"action,omitempty"`
}

// overlayAction is the command about to run (ADR-0013): points are display
// points, like strokes. The caption never contains typed text.
type overlayAction struct {
	Kind    string         `json:"kind"`
	Points  []overlayPoint `json:"points,omitempty"`
	Button  string         `json:"button,omitempty"`
	Count   int            `json:"count,omitempty"`
	Dx      int64          `json:"dx,omitempty"`
	Dy      int64          `json:"dy,omitempty"`
	Caption string         `json:"caption,omitempty"`
}

type releaseAllParams struct {
	Keys []string `json:"keys,omitempty"`
}

type releaseAllResult struct {
	Released []string `json:"released"`
}

type frameNotice struct {
	Display      string `json:"display"`
	CapturedAtNs uint64 `json:"captured_at_ns"`
	Width        int    `json:"width"`
	Height       int    `json:"height"`
	Format       string `json:"format"`
	// AgeNs is how long ago the screen looked like this when the helper sent
	// the frame. The two processes share no clock, so an age is what they can
	// exchange; helpers older than ADR-0022 leave it out.
	AgeNs uint64 `json:"age_ns"`
	Data  []byte `json:"data"` // base64 on the wire; absent when binary
}

type takeoverNotice struct {
	Kind proto.TakeoverKind `json:"kind"`
}

type approvalNotice struct {
	CommandID string                 `json:"command_id"`
	Decision  proto.ApprovalDecision `json:"decision"`
	By        proto.ApprovalBy       `json:"by"`
}

type codeNotice struct {
	Code   string `json:"code"`
	Detail string `json:"detail"`
}

type logNotice struct {
	Level   string `json:"level"`
	Message string `json:"message"`
}
