package session

import (
	"encoding/json"
	"fmt"

	"github.com/shriyanshagnihotri/anydive/executor/internal/geom"
	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// mapPayload checks a target's readback payload against the kind, maps
// bounds from display points to frame pixels (D-7) and cuts trees to
// maxNodes nodes (pre-order). It reports whether anything was cut.
func mapPayload(kind proto.InspectKind, payload any, m geom.Mapper, maxNodes int) (any, bool, error) {
	bad := func() (any, bool, error) {
		return nil, false, &targets.Error{Code: proto.ResultErrorCodeTargetError,
			Detail: fmt.Sprintf("target answered %s with %T", kind, payload)}
	}
	switch kind {
	case proto.InspectKindAccessibility, proto.InspectKindDom:
		p, ok := payload.(*proto.TreePayload)
		if !ok || p == nil {
			return bad()
		}
		budget := maxNodes
		nodes, cut := mapNodes(p.Nodes, m, &budget)
		return &proto.TreePayload{Nodes: nodes}, cut, nil
	case proto.InspectKindText:
		p, ok := payload.(*proto.TextPayload)
		if !ok || p == nil {
			return bad()
		}
		return p, false, nil
	case proto.InspectKindStill:
		p, ok := payload.(*proto.StillPayload)
		if !ok || p == nil {
			return bad()
		}
		out := *p
		out.Region = m.RegionToFrame(p.Region)
		return &out, false, nil
	}
	return bad()
}

// mapNodes copies nodes with mapped bounds while budget lasts.
func mapNodes(in []proto.UINode, m geom.Mapper, budget *int) ([]proto.UINode, bool) {
	out := make([]proto.UINode, 0, min(len(in), max(*budget, 0)))
	for _, n := range in {
		if *budget <= 0 {
			return out, true
		}
		*budget--
		c := n
		if n.Bounds != nil {
			b := m.RegionToFrame(*n.Bounds)
			c.Bounds = &b
		}
		var cut bool
		if len(n.Children) > 0 {
			c.Children, cut = mapNodes(n.Children, m, budget)
			if len(c.Children) == 0 {
				c.Children = nil
			}
		}
		out = append(out, c)
		if cut {
			return out, true
		}
	}
	return out, false
}

func marshalPayload(p any) (json.RawMessage, error) {
	raw, err := json.Marshal(p)
	if err != nil {
		return nil, &targets.Error{Code: proto.ResultErrorCodeTargetError, Detail: "readback: " + err.Error()}
	}
	return raw, nil
}
