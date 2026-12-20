package session

import (
	"testing"
	"time"

	"github.com/shriyanshagnihotri/anydive/executor/internal/proto"
	"github.com/shriyanshagnihotri/anydive/executor/targets"
)

// A hand-off is an approval.request with class "handoff" (RFC 0005): the
// target is asked to show a "Your turn" card; any other class is a normal card.
func TestHandoffClassShowsAHandoffCard(t *testing.T) {
	fs := fastScreen()
	allow := proto.ApprovalBehaviorAllow
	fs.Approval = &allow
	h := newHarness(t, fs, Config{}, nil)
	b := h.connect(nil)
	defer b.close()
	handoff, submit := targets.HandoffClass, "submit_form"
	b.send(proto.MessageTypeApprovalRequest, proto.ApprovalRequestBody{CommandID: "handoff-1", Summary: "Sign in, then press ⌥⏎", TimeoutS: 60, Class: &handoff})
	b.next(proto.MessageTypeApprovalReply, 5*time.Second)
	b.send(proto.MessageTypeApprovalRequest, proto.ApprovalRequestBody{CommandID: "c9", Summary: "Send the form", TimeoutS: 60, Class: &submit})
	b.next(proto.MessageTypeApprovalReply, 5*time.Second)
	kinds := map[string]bool{}
	for _, u := range h.fake.Overlays() {
		if u.Approval != nil {
			kinds[u.Approval.CommandID] = u.Approval.Handoff
		}
	}
	if !kinds["handoff-1"] || kinds["c9"] {
		t.Fatalf("handoff flags %v", kinds)
	}
}
