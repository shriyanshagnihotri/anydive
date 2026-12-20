import Foundation
import ShimKit
import Testing

@Suite struct MarkLogicTests {
  let display = (width: 1280.0, height: 800.0)

  @Test func overlayParamsCarryMarks() throws {
    let json = """
      {"display":"5","marks":[{"kind":"ring","region":{"x":1,"y":2,"width":3,"height":4},
      "text":"Save"},{"kind":"strokes","strokes":[{"points":[{"x":0,"y":0},{"x":5,"y":5}]}]}]}
      """
    let params = try JSONDecoder().decode(OverlayParams.self, from: Data(json.utf8))
    #expect(params.marks?.count == 2)
    #expect(
      params.marks?.first
        == OverlayMark(kind: .ring, region: Rect(x: 1, y: 2, width: 3, height: 4), text: "Save"))
    let again = try JSONDecoder().decode(
      OverlayParams.self, from: try JSONEncoder().encode(params))
    #expect(again == params)
  }

  @Test func ringPadsAndKeepsAMinimumSize() {
    #expect(
      MarkLayout.ring(around: Rect(x: 100, y: 100, width: 60, height: 20))
        == Rect(x: 92, y: 92, width: 76, height: 36))
    #expect(
      MarkLayout.ring(around: Rect(x: 50, y: 50, width: 0, height: 0))
        == Rect(x: 36, y: 36, width: 28, height: 28))
  }

  @Test func arrowComesFromTheCentreSideAndStopsOutsideTheRing() {
    // A region near the top-left: the arrow comes from the lower right, towards it.
    let region = Rect(x: 100, y: 80, width: 40, height: 40)
    let arrow = MarkLayout.arrow(at: region, display: display)
    let ring = MarkLayout.ring(around: region)
    #expect(arrow.tail.x > arrow.tip.x && arrow.tail.y > arrow.tip.y)
    let dx = arrow.tip.x - 120
    let dy = arrow.tip.y - 100
    #expect((dx * dx + dy * dy).squareRoot() > ring.width / 2)
    let length =
      ((arrow.tail.x - arrow.tip.x) * (arrow.tail.x - arrow.tip.x)
      + (arrow.tail.y - arrow.tip.y) * (arrow.tail.y - arrow.tip.y)).squareRoot()
    #expect(abs(length - MarkLayout.arrowLength) < 0.001)
  }

  @Test func arrowHeadIsSymmetricAboutTheShaft() {
    let arrow = MarkLayout.arrow(at: Rect(x: 1000, y: 600, width: 10, height: 10), display: display)
    func distance(_ a: OverlayPoint, _ b: OverlayPoint) -> Double {
      ((a.x - b.x) * (a.x - b.x) + (a.y - b.y) * (a.y - b.y)).squareRoot()
    }
    #expect(
      abs(distance(arrow.headLeft, arrow.tail) - distance(arrow.headRight, arrow.tail)) < 0.001)
    #expect(abs(distance(arrow.headLeft, arrow.tip) - MarkLayout.headLength) < 0.001)
  }

  @Test func arrowAtTheExactCentreStillPoints() {
    let arrow = MarkLayout.arrow(at: Rect(x: 640, y: 400, width: 0, height: 0), display: display)
    #expect(arrow.tail != arrow.tip)
  }

  @Test func labelGoesAboveElseBelowAndStaysOnTheDisplay() {
    let above = MarkLayout.label(
      size: (100, 30), near: Rect(x: 500, y: 300, width: 60, height: 20), display: display)
    #expect(above.y + above.height <= 292 && above.x == 480)
    let below = MarkLayout.label(
      size: (100, 30), near: Rect(x: 1250, y: 5, width: 20, height: 20), display: display)
    #expect(below.y > 25 && below.x + below.width <= 1280)
  }

  @Test func labelTextIsOneLineAndCut() {
    #expect(MarkLayout.text(" Save\nbutton ") == "Save button")
    #expect(MarkLayout.text("  ") == nil)
    #expect(MarkLayout.text(String(repeating: "x", count: 200))?.count == MarkLayout.maxText)
  }

  @Test func drawableDropsIncompleteMarksAndCaps() {
    let region = Rect(x: 0, y: 0, width: 1, height: 1)
    let marks = [
      OverlayMark(kind: .ring), OverlayMark(kind: .label, region: region),
      OverlayMark(kind: .strokes, strokes: []), OverlayMark(kind: .point, region: region),
    ]
    #expect(MarkLayout.drawable(marks) == [OverlayMark(kind: .point, region: region)])
    let many = Array(repeating: OverlayMark(kind: .ring, region: region), count: 40)
    #expect(MarkLayout.drawable(many).count == MarkLayout.maxMarks)
  }
}
