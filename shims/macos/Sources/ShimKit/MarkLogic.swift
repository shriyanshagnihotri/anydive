// Pointing and labelling (ADR-0013, UX 3): marks the overlay draws at a screen region without
// acting, so the agent can say "it's here". Driven by C-5 `overlay.update` `marks` (ADR-0006)
// and the `--draw` harness; not wired to the planner (that needs a contract RFC).

import Foundation

/// What a mark draws.
public enum MarkKind: String, Codable, Sendable {
  /// A dot at the centre of `region`.
  case point
  /// A glowing ring around `region`.
  case ring
  /// An arrow pointing at `region`, coming from the side with the most room.
  case arrow
  /// `text` in a pill next to `region`.
  case label
  /// Freehand `strokes`.
  case strokes
}

/// One mark, in display points from the top-left of its display.
public struct OverlayMark: Codable, Equatable, Sendable {
  public var kind: MarkKind
  /// The thing pointed at. Zero size is fine (a point).
  public var region: Rect?
  /// The label text (label marks; others may carry one too, drawn as a label next to them).
  public var text: String?
  public var strokes: [OverlayStroke]?

  public init(
    kind: MarkKind, region: Rect? = nil, text: String? = nil, strokes: [OverlayStroke]? = nil
  ) {
    self.kind = kind
    self.region = region
    self.text = text
    self.strokes = strokes
  }
}

/// An arrow: a shaft from `tail` to `tip` and a head at `tip`.
public struct ArrowShape: Equatable, Sendable {
  public var tail: OverlayPoint
  public var tip: OverlayPoint
  public var headLeft: OverlayPoint
  public var headRight: OverlayPoint
}

/// Geometry for marks. Coordinates are display points, y down.
public enum MarkLayout {
  /// Most marks drawn at once; the rest are dropped.
  public static let maxMarks = 16
  /// Longest label, in characters.
  public static let maxText = 80
  /// Space between a ring and its region, and the smallest ring.
  public static let ringPadding = 8.0
  public static let minRing = 28.0
  /// Arrow shaft length, gap before the region, and head size.
  public static let arrowLength = 110.0
  public static let arrowGap = 6.0
  public static let headLength = 16.0
  /// Gap between a region and its label.
  public static let labelGap = 10.0

  /// The ring around `region`: padded, at least `minRing` across, same centre.
  public static func ring(around region: Rect) -> Rect {
    let width = max(region.width + 2 * ringPadding, minRing)
    let height = max(region.height + 2 * ringPadding, minRing)
    return Rect(
      x: region.x + region.width / 2 - width / 2, y: region.y + region.height / 2 - height / 2,
      width: width, height: height)
  }

  /// An arrow at `region` on a display of `size`: it comes from the direction of the display's
  /// centre (where there is most room) and stops just outside the ring.
  public static func arrow(
    at region: Rect, display size: (width: Double, height: Double)
  ) -> ArrowShape {
    let ring = ring(around: region)
    let centre = (x: region.x + region.width / 2, y: region.y + region.height / 2)
    var dx = size.width / 2 - centre.x
    var dy = size.height / 2 - centre.y
    let length = (dx * dx + dy * dy).squareRoot()
    if length < 1 {  // the region is at the display's centre: come from the lower left
      dx = -0.6
      dy = 0.8
    } else {
      dx /= length
      dy /= length
    }
    // Distance from the centre to the ring's edge along (dx, dy), as for an ellipse.
    let a = ring.width / 2
    let b = ring.height / 2
    let edge = (a * b) / ((b * dx) * (b * dx) + (a * dy) * (a * dy)).squareRoot()
    let tip = OverlayPoint(
      x: centre.x + dx * (edge + arrowGap), y: centre.y + dy * (edge + arrowGap))
    let tail = OverlayPoint(x: tip.x + dx * arrowLength, y: tip.y + dy * arrowLength)
    // Head: two lines back from the tip at ±30 degrees.
    let cosA = 0.866
    let sinA = 0.5
    let left = OverlayPoint(
      x: tip.x + headLength * (dx * cosA - dy * sinA),
      y: tip.y + headLength * (dy * cosA + dx * sinA))
    let right = OverlayPoint(
      x: tip.x + headLength * (dx * cosA + dy * sinA),
      y: tip.y + headLength * (dy * cosA - dx * sinA))
    return ArrowShape(tail: tail, tip: tip, headLeft: left, headRight: right)
  }

  /// Where a label of `size` goes: centred above the ring, else below it, kept on the display.
  public static func label(
    size: (width: Double, height: Double), near region: Rect,
    display: (width: Double, height: Double)
  ) -> Rect {
    let ring = ring(around: region)
    var y = ring.y - labelGap - size.height
    if y < 0 { y = ring.y + ring.height + labelGap }
    y = min(max(y, 0), max(display.height - size.height, 0))
    let x = min(
      max(ring.x + ring.width / 2 - size.width / 2, 0), max(display.width - size.width, 0))
    return Rect(x: x, y: y, width: size.width, height: size.height)
  }

  /// The label text to draw: one line, trimmed and cut; nil when empty.
  public static func text(_ raw: String?) -> String? {
    guard let raw else { return nil }
    let line = raw.split(whereSeparator: \.isNewline).joined(separator: " ")
      .trimmingCharacters(in: .whitespaces)
    guard !line.isEmpty else { return nil }
    return line.count <= maxText ? line : String(line.prefix(maxText - 1)) + "…"
  }

  /// The marks that can be drawn: at most `maxMarks`, each with what its kind needs.
  public static func drawable(_ marks: [OverlayMark]) -> [OverlayMark] {
    Array(
      marks.filter { mark in
        switch mark.kind {
        case .point, .ring, .arrow: return mark.region != nil
        case .label: return mark.region != nil && text(mark.text) != nil
        case .strokes: return !(mark.strokes ?? []).isEmpty
        }
      }.prefix(maxMarks))
  }
}
