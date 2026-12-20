package browser

import (
	"context"
	_ "embed"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"math"
	"net/url"
	"strings"

	"github.com/chromedp/cdproto/accessibility"
	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/dom"
	"github.com/chromedp/cdproto/page"
	"github.com/chromedp/cdproto/runtime"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

//go:embed dom.js
var domJS string

const (
	defaultMaxNodes = 200
	maxMaxNodes     = 2000
	// axVisitLimit bounds the accessibility nodes examined per inspect.
	axVisitLimit = 5000
)

// Inspect answers dom, text, accessibility and still readbacks. It never
// changes the page. Bounds are CSS pixels of the viewport, which are display
// points (scale 1). Password inputs are reported with the state "secure" and
// their values are never read.
func (t *Target) Inspect(ctx context.Context, req targets.InspectRequest) (targets.Readback, error) {
	maxNodes := req.MaxNodes
	if maxNodes <= 0 {
		maxNodes = defaultMaxNodes
	}
	maxNodes = min(maxNodes, maxMaxNodes)
	var (
		rb  targets.Readback
		err error
	)
	switch req.Kind {
	case proto.InspectKindDom, proto.InspectKindText:
		rb, err = t.inspectPage(ctx, req, maxNodes)
	case proto.InspectKindAccessibility:
		rb, err = t.inspectAX(ctx, req, maxNodes)
	case proto.InspectKindStill:
		rb, err = t.inspectStill(ctx, req.Region)
	default:
		return targets.Readback{}, &targets.Error{Code: proto.ResultErrorCodeUnsupported, Detail: fmt.Sprintf("browser: inspect kind %q", req.Kind)}
	}
	if err == nil {
		rb.URL = t.pageURL(ctx)
	}
	return rb, wrapErr("inspect "+string(req.Kind), err)
}

// pageURL is the top-level frame's URL for readback.url (RFC 0004), read from
// the browser's frame tree rather than from page script. It keeps the
// fragment (pages such as form.html mark state with it) and drops a user name
// and password. Empty when the browser does not answer: the brain then treats
// the URL as unknown.
func (t *Target) pageURL(ctx context.Context) string {
	res, err := cdp.Call(ctx, t.tab, page.GetFrameTree, cdp.Empty{})
	if err != nil || res.FrameTree == nil || res.FrameTree.Frame == nil {
		return ""
	}
	f := res.FrameTree.Frame
	return normalizeURL(f.URL + f.URLFragment)
}

// normalizeURL drops user info from a URL and otherwise keeps the browser's
// serialisation as is, including the fragment. A URL Go cannot parse is
// dropped, since its user info could not be removed.
func normalizeURL(raw string) string {
	u, err := url.Parse(raw)
	if err != nil {
		return ""
	}
	if u.User == nil {
		return raw
	}
	u.User = nil
	return u.String()
}

type pageOpts struct {
	Kind     string        `json:"kind"`
	Region   *proto.Region `json:"region"`
	Role     string        `json:"role,omitempty"`
	Name     string        `json:"name,omitempty"`
	Selector string        `json:"selector,omitempty"`
	Text     string        `json:"text,omitempty"`
	Max      int           `json:"max"`
}

func (t *Target) inspectPage(ctx context.Context, req targets.InspectRequest, maxNodes int) (targets.Readback, error) {
	o := pageOpts{Kind: string(req.Kind), Region: req.Region, Max: maxNodes}
	if q := req.Query; q != nil {
		o.Role, o.Name, o.Selector, o.Text = deref(q.Role), deref(q.Name), deref(q.Selector), deref(q.Text)
	}
	arg, err := json.Marshal(o)
	if err != nil {
		return targets.Readback{}, err
	}
	res, err := t.evalIsolated(ctx, "("+domJS+")("+string(arg)+")")
	if err != nil {
		return targets.Readback{}, err
	}
	if res.ExceptionDetails != nil {
		msg := res.ExceptionDetails.Text
		if res.ExceptionDetails.Exception != nil && res.ExceptionDetails.Exception.Description != "" {
			msg = strings.SplitN(res.ExceptionDetails.Exception.Description, "\n", 2)[0]
		}
		return targets.Readback{}, fmt.Errorf("page script: %s", msg)
	}
	if res.Result == nil {
		return targets.Readback{}, fmt.Errorf("page script returned nothing")
	}
	raw := []byte(res.Result.Value)
	if req.Kind == proto.InspectKindText {
		var p proto.TextPayload
		if err := json.Unmarshal(raw, &p); err != nil {
			return targets.Readback{}, fmt.Errorf("decode text: %w", err)
		}
		return targets.Readback{Kind: req.Kind, Payload: &p}, nil
	}
	var out struct {
		Nodes     []proto.UINode `json:"nodes"`
		Truncated bool           `json:"truncated"`
	}
	if err := json.Unmarshal(raw, &out); err != nil {
		return targets.Readback{}, fmt.Errorf("decode dom: %w", err)
	}
	if out.Nodes == nil {
		out.Nodes = []proto.UINode{}
	}
	return targets.Readback{Kind: req.Kind, Payload: &proto.TreePayload{Nodes: out.Nodes}, Truncated: out.Truncated}, nil
}

// evalIsolated evaluates expr in an isolated world of the top-level frame:
// it shares the page's DOM but not its JavaScript, so a page cannot change
// what readback reports by patching prototypes or globals (RFC 0008). The
// world is made once per document and made again if it has gone.
func (t *Target) evalIsolated(ctx context.Context, expr string) (runtime.EvaluateResult, error) {
	return t.evalIsolatedWith(ctx, expr, false)
}

// evalIsolatedWith is evalIsolated; await waits for a returned promise.
func (t *Target) evalIsolatedWith(ctx context.Context, expr string, await bool) (runtime.EvaluateResult, error) {
	yes := true
	for attempt := 0; ; attempt++ {
		id, err := t.isolatedWorld(ctx, attempt > 0)
		if err != nil {
			return runtime.EvaluateResult{}, err
		}
		res, err := cdp.Call(ctx, t.tab, runtime.Evaluate, runtime.EvaluateParams{
			Expression: expr, ContextID: id, ReturnByValue: &yes, Silent: &yes, AwaitPromise: &await,
		})
		if err != nil && attempt == 0 && ctx.Err() == nil {
			continue // the world went with a navigation between the two calls
		}
		return res, err
	}
}

func (t *Target) isolatedWorld(ctx context.Context, fresh bool) (runtime.ExecutionContextID, error) {
	tree, err := cdp.Call(ctx, t.tab, page.GetFrameTree, cdp.Empty{})
	if err != nil {
		return 0, err
	}
	if tree.FrameTree == nil || tree.FrameTree.Frame == nil {
		return 0, fmt.Errorf("no top-level frame")
	}
	f := tree.FrameTree.Frame
	t.mu.Lock()
	id, doc := t.world, t.worldDoc
	t.mu.Unlock()
	if !fresh && id != 0 && doc == f.LoaderID {
		return id, nil
	}
	w, err := cdp.Call(ctx, t.tab, page.CreateIsolatedWorld, page.CreateIsolatedWorldParams{
		FrameID: f.ID, WorldName: "anydive-readback",
	})
	if err != nil {
		return 0, err
	}
	t.mu.Lock()
	t.world, t.worldDoc = w.ExecutionContextID, f.LoaderID
	t.mu.Unlock()
	return w.ExecutionContextID, nil
}

func (t *Target) inspectStill(ctx context.Context, r *proto.Region) (targets.Readback, error) {
	region := proto.Region{X: 0, Y: 0, Width: int64(t.opts.Width), Height: int64(t.opts.Height)}
	if r != nil {
		region = *r
	}
	if region.Width <= 0 || region.Height <= 0 {
		return targets.Readback{}, &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: "browser: still region is empty"}
	}
	clip := &page.Viewport{X: float64(region.X), Y: float64(region.Y), Width: float64(region.Width), Height: float64(region.Height), Scale: 1}
	b, err := t.screenshot(ctx, clip)
	if err != nil {
		return targets.Readback{}, err
	}
	return targets.Readback{Kind: proto.InspectKindStill, Payload: &proto.StillPayload{
		Region: region,
		Image:  proto.Image{Format: proto.ImageFormatPng, Data: base64.StdEncoding.EncodeToString(b)},
	}}, nil
}

// axSkip are Chrome roles that only add noise to a trimmed tree.
var axSkip = map[string]bool{"InlineTextBox": true, "LineBreak": true}

// axStates are the boolean AX properties reported as states.
var axStates = map[accessibility.PropertyName]string{
	"focused": "focused", "disabled": "disabled", "checked": "checked", "selected": "selected",
	"required": "required", "readonly": "readonly", "expanded": "expanded", "busy": "busy",
	"invalid": "invalid", "modal": "modal", "pressed": "pressed",
}

type axBuilder struct {
	t        *Target
	ctx      context.Context
	byID     map[accessibility.NodeID]*accessibility.Node
	secure   map[cdp.BackendNodeID]bool
	region   *proto.Region
	role     string
	name     string
	max      int
	count    int
	visited  int
	trunc    bool
	viewport proto.Region
}

func (t *Target) inspectAX(ctx context.Context, req targets.InspectRequest, maxNodes int) (targets.Readback, error) {
	tree, err := cdp.Call(ctx, t.tab, accessibility.GetFullAXTree, accessibility.GetFullAXTreeParams{})
	if err != nil {
		return targets.Readback{}, err
	}
	secure, err := t.passwordNodes(ctx)
	if err != nil {
		return targets.Readback{}, err
	}
	b := &axBuilder{
		t: t, ctx: ctx, byID: map[accessibility.NodeID]*accessibility.Node{}, secure: secure,
		region: req.Region, max: maxNodes,
		viewport: proto.Region{Width: int64(t.opts.Width), Height: int64(t.opts.Height)},
	}
	if q := req.Query; q != nil {
		b.role, b.name = strings.ToLower(deref(q.Role)), strings.ToLower(deref(q.Name))
	}
	var roots []*accessibility.Node
	for _, n := range tree.Nodes {
		b.byID[n.NodeID] = n
	}
	for _, n := range tree.Nodes {
		if _, ok := b.byID[n.ParentID]; !ok {
			roots = append(roots, n)
		}
	}
	nodes := []proto.UINode{}
	for _, r := range roots {
		nodes = append(nodes, b.build(r, false)...)
	}
	return targets.Readback{Kind: proto.InspectKindAccessibility, Payload: &proto.TreePayload{Nodes: nodes}, Truncated: b.trunc}, nil
}

// passwordNodes returns the backend ids of password inputs, whose values must
// never be read back.
func (t *Target) passwordNodes(ctx context.Context) (map[cdp.BackendNodeID]bool, error) {
	depth := int64(0)
	doc, err := cdp.Call(ctx, t.tab, dom.GetDocument, dom.GetDocumentParams{Depth: &depth})
	if err != nil {
		return nil, err
	}
	q, err := cdp.Call(ctx, t.tab, dom.QuerySelectorAll, dom.QuerySelectorAllParams{NodeID: doc.Root.NodeID, Selector: `input[type="password" i]`})
	if err != nil {
		return nil, err
	}
	out := map[cdp.BackendNodeID]bool{}
	for _, id := range q.NodeIDs {
		d, err := cdp.Call(ctx, t.tab, dom.DescribeNode, dom.DescribeNodeParams{NodeID: id})
		if err != nil {
			return nil, err
		}
		out[d.Node.BackendNodeID] = true
	}
	return out, nil
}

func axString(v *accessibility.Value) string {
	if v == nil || len(v.Value) == 0 {
		return ""
	}
	var s string
	if json.Unmarshal([]byte(v.Value), &s) == nil {
		return s
	}
	return strings.Trim(string(v.Value), `"`)
}

func axTrue(v *accessibility.Value) bool {
	if v == nil {
		return false
	}
	s := string(v.Value)
	return s == "true" || s == `"true"` || s == `"mixed"`
}

func (b *axBuilder) build(n *accessibility.Node, inMatch bool) []proto.UINode {
	if b.trunc || b.visited >= axVisitLimit {
		b.trunc = true
		return nil
	}
	b.visited++
	role := axString(n.Role)
	name := strings.TrimSpace(axString(n.Name))
	keep := !n.Ignored && !axSkip[role] && !((role == "generic" || role == "none" || role == "") && name == "")
	var node *proto.UINode
	if keep {
		node = &proto.UINode{Role: role}
		if name != "" {
			nm := truncate(name, 200)
			node.Name = &nm
		}
		if n.BackendDOMNodeID != 0 {
			node.Bounds = b.bounds(n.BackendDOMNodeID)
		}
		if b.region != nil && (node.Bounds == nil || !rectsIntersect(*node.Bounds, *b.region)) {
			node = nil
		}
	}
	want := node != nil && (inMatch || b.matches(node))
	if want {
		if b.count >= b.max {
			b.trunc = true
			return nil
		}
		b.count++
		b.decorate(n, node)
	}
	var kids []proto.UINode
	for _, c := range n.ChildIDs {
		if cn, ok := b.byID[c]; ok {
			kids = append(kids, b.build(cn, inMatch || want)...)
		}
	}
	if want {
		node.Children = kids
		return []proto.UINode{*node}
	}
	return kids
}

func (b *axBuilder) matches(node *proto.UINode) bool {
	if b.role != "" && strings.ToLower(node.Role) != b.role {
		return false
	}
	if b.name != "" && (node.Name == nil || !strings.Contains(strings.ToLower(*node.Name), b.name)) {
		return false
	}
	return true
}

func (b *axBuilder) decorate(n *accessibility.Node, node *proto.UINode) {
	var states []string
	for _, p := range n.Properties {
		if s, ok := axStates[p.Name]; ok && axTrue(p.Value) {
			states = append(states, s)
		}
	}
	if b.secure[n.BackendDOMNodeID] {
		states = append(states, "secure")
	} else if v := axString(n.Value); v != "" {
		v = truncate(v, 2000)
		node.Value = &v
	}
	if node.Bounds != nil && !rectsIntersect(*node.Bounds, b.viewport) {
		states = append(states, "offscreen")
	}
	node.States = states
	if n.BackendDOMNodeID != 0 {
		ref := fmt.Sprintf("backend:%d", n.BackendDOMNodeID)
		node.Ref = &ref
	}
}

func (b *axBuilder) bounds(id cdp.BackendNodeID) *proto.Region {
	bm, err := cdp.Call(b.ctx, b.t.tab, dom.GetBoxModel, dom.GetBoxModelParams{BackendNodeID: id})
	if err != nil || len(bm.Model.Border) < 8 {
		return nil
	}
	q := bm.Model.Border
	minX, minY, maxX, maxY := q[0], q[1], q[0], q[1]
	for i := 2; i+1 < len(q); i += 2 {
		minX, maxX = math.Min(minX, q[i]), math.Max(maxX, q[i])
		minY, maxY = math.Min(minY, q[i+1]), math.Max(maxY, q[i+1])
	}
	return &proto.Region{
		X: int64(math.Round(minX)), Y: int64(math.Round(minY)),
		Width: int64(math.Round(maxX - minX)), Height: int64(math.Round(maxY - minY)),
	}
}

func rectsIntersect(a, b proto.Region) bool {
	return a.Width > 0 && a.Height > 0 && b.Width > 0 && b.Height > 0 &&
		a.X < b.X+b.Width && b.X < a.X+a.Width && a.Y < b.Y+b.Height && b.Y < a.Y+a.Height
}

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}
