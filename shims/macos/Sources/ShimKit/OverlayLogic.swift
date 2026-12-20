// Geometry and timing of the overlay's action animations (ADR-0013), kept free of AppKit so it
// can be tested.

import Foundation

/// Brand colours from assets/brand/README.md, as 0...1 RGB.
public enum BrandColor {
  /// Deep blue #1B3F62.
  public static let deepBlue = (red: 0x1B / 255.0, green: 0x3F / 255.0, blue: 0x62 / 255.0)
  /// Cyan glow #6FD9E9.
  public static let cyanGlow = (red: 0x6F / 255.0, green: 0xD9 / 255.0, blue: 0xE9 / 255.0)
}

/// Pure planning of one action animation.
public enum ActionPlan {
  /// Shortest and longest ghost pointer travel, in seconds.
  public static let minTravel = 0.15
  public static let maxTravel = 0.25
  /// How long a caption stays after the last action.
  public static let captionHold = 1.8
  /// How long the ghost pointer stays visible after the last action.
  public static let ghostHold = 2.5

  /// Travel time for the ghost pointer: longer for longer distances, within 150 to 250 ms.
  public static func travelTime(from: OverlayPoint, to: OverlayPoint) -> Double {
    let distance = hypot(to.x - from.x, to.y - from.y)
    return min(max(minTravel + distance / 8000, minTravel), maxTravel)
  }

  /// Rings to draw for a click: one per click, at most three.
  public static func ripples(for action: OverlayAction) -> Int {
    guard action.kind == "click" else { return 0 }
    return min(max(action.count ?? 1, 1), 3)
  }

  /// Unit direction of a scroll in flipped display coordinates (positive dy scrolls down).
  public static func scrollDirection(dx: Int64, dy: Int64) -> (x: Double, y: Double) {
    let length = hypot(Double(dx), Double(dy))
    guard length > 0 else { return (0, 1) }
    return (Double(dx) / length, Double(dy) / length)
  }

  /// Top-left corner of a caption of `size` placed below and right of `anchor`, kept inside
  /// `bounds` with a margin. Flips to the other side of the anchor near the right or bottom edge.
  public static func captionOrigin(
    anchor: OverlayPoint, width: Double, height: Double, boundsWidth: Double,
    boundsHeight: Double, margin: Double = 8
  ) -> OverlayPoint {
    var x = anchor.x + 20
    var y = anchor.y + 24
    if x + width + margin > boundsWidth { x = anchor.x - 16 - width }
    if y + height + margin > boundsHeight { y = anchor.y - 16 - height }
    x = min(max(x, margin), max(boundsWidth - width - margin, margin))
    y = min(max(y, margin), max(boundsHeight - height - margin, margin))
    return OverlayPoint(x: x, y: y)
  }

  /// Captions are short by contract; this keeps a misbehaving sender from covering the screen.
  public static func clippedCaption(_ caption: String?, limit: Int = 60) -> String {
    let text = (caption ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
      .replacingOccurrences(of: "\n", with: " ")
    guard text.count > limit else { return text }
    return String(text.prefix(limit)) + "…"
  }
}
