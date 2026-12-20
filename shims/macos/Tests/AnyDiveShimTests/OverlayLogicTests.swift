import Foundation
import Testing

@testable import ShimKit

@Test func travelTimeStaysWithinBounds() {
  let origin = OverlayPoint(x: 0, y: 0)
  #expect(ActionPlan.travelTime(from: origin, to: origin) == ActionPlan.minTravel)
  #expect(
    ActionPlan.travelTime(from: origin, to: OverlayPoint(x: 5000, y: 5000)) == ActionPlan.maxTravel)
  let mid = ActionPlan.travelTime(from: origin, to: OverlayPoint(x: 400, y: 0))
  #expect(mid > ActionPlan.minTravel && mid < ActionPlan.maxTravel)
}

@Test func ripplesFollowClickCount() {
  #expect(ActionPlan.ripples(for: OverlayAction(kind: "click")) == 1)
  #expect(ActionPlan.ripples(for: OverlayAction(kind: "click", count: 2)) == 2)
  #expect(ActionPlan.ripples(for: OverlayAction(kind: "click", count: 9)) == 3)
  #expect(ActionPlan.ripples(for: OverlayAction(kind: "move")) == 0)
}

@Test func scrollDirectionIsUnitAndDownForPositiveDy() {
  let down = ActionPlan.scrollDirection(dx: 0, dy: 5)
  #expect(down.x == 0 && down.y == 1)
  let left = ActionPlan.scrollDirection(dx: -3, dy: 0)
  #expect(left.x == -1 && left.y == 0)
  let none = ActionPlan.scrollDirection(dx: 0, dy: 0)
  #expect(none.y == 1)
}

@Test func captionStaysOnScreen() {
  let normal = ActionPlan.captionOrigin(
    anchor: OverlayPoint(x: 100, y: 100), width: 120, height: 28, boundsWidth: 1000,
    boundsHeight: 800)
  #expect(normal == OverlayPoint(x: 120, y: 124))
  let corner = ActionPlan.captionOrigin(
    anchor: OverlayPoint(x: 995, y: 795), width: 120, height: 28, boundsWidth: 1000,
    boundsHeight: 800)
  #expect(corner.x + 120 <= 1000 && corner.y + 28 <= 800)
  #expect(corner.x < 995 && corner.y < 795)
}

@Test func captionIsClipped() {
  #expect(ActionPlan.clippedCaption(" Typing (3 chars)\n") == "Typing (3 chars)")
  #expect(ActionPlan.clippedCaption(String(repeating: "x", count: 100)).count == 61)
  #expect(ActionPlan.clippedCaption(nil) == "")
}

@Test func overlayActionDecodesSnakeCaseParams() throws {
  let json = #"{"display":"3","action":{"kind":"click","points":[{"x":1,"y":2}],"count":2}}"#
  let params = try JSONDecoder().decode(OverlayParams.self, from: Data(json.utf8))
  #expect(params.action?.kind == "click")
  #expect(params.action?.points?.first == OverlayPoint(x: 1, y: 2))
  #expect(params.action?.count == 2)
}
