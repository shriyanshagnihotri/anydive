// Draws pointing and labelling marks (ADR-0013, UX 3) into the overlay view, in the brand
// colours: a cyan glow over deep blue. Geometry comes from ShimKit's MarkLayout.

import AppKit
import ShimKit

/// Paints marks in a flipped view of a display's size.
struct MarkPainter {
  let size: (width: Double, height: Double)

  private static let cyan = NSColor(
    srgbRed: BrandColor.cyanGlow.red, green: BrandColor.cyanGlow.green,
    blue: BrandColor.cyanGlow.blue, alpha: 1)
  private static let deepBlue = NSColor(
    srgbRed: BrandColor.deepBlue.red, green: BrandColor.deepBlue.green,
    blue: BrandColor.deepBlue.blue, alpha: 1)

  func draw(_ marks: [OverlayMark]) {
    for mark in marks {
      switch mark.kind {
      case .point: if let region = mark.region { point(region) }
      case .ring: if let region = mark.region { ring(region) }
      case .arrow: if let region = mark.region { arrow(region) }
      case .label: break
      case .strokes: strokes(mark.strokes ?? [])
      }
      if let region = mark.region, let text = MarkLayout.text(mark.text) { label(text, region) }
    }
  }

  private func glowing(_ path: NSBezierPath, width: CGFloat) {
    NSGraphicsContext.saveGraphicsState()
    let shadow = NSShadow()
    shadow.shadowColor = Self.cyan.withAlphaComponent(0.9)
    shadow.shadowBlurRadius = 10
    shadow.set()
    Self.cyan.setStroke()
    path.lineWidth = width
    path.lineCapStyle = .round
    path.lineJoinStyle = .round
    path.stroke()
    NSGraphicsContext.restoreGraphicsState()
  }

  private func point(_ region: Rect) {
    let centre = NSPoint(x: region.x + region.width / 2, y: region.y + region.height / 2)
    let dot = NSBezierPath(ovalIn: NSRect(x: centre.x - 7, y: centre.y - 7, width: 14, height: 14))
    Self.deepBlue.setFill()
    dot.fill()
    glowing(dot, width: 3)
  }

  private func ring(_ region: Rect) {
    let r = MarkLayout.ring(around: region)
    glowing(
      NSBezierPath(ovalIn: NSRect(x: r.x, y: r.y, width: r.width, height: r.height)), width: 4)
  }

  private func arrow(_ region: Rect) {
    let shape = MarkLayout.arrow(at: region, display: size)
    let path = NSBezierPath()
    path.move(to: NSPoint(x: shape.tail.x, y: shape.tail.y))
    path.line(to: NSPoint(x: shape.tip.x, y: shape.tip.y))
    path.move(to: NSPoint(x: shape.headLeft.x, y: shape.headLeft.y))
    path.line(to: NSPoint(x: shape.tip.x, y: shape.tip.y))
    path.line(to: NSPoint(x: shape.headRight.x, y: shape.headRight.y))
    glowing(path, width: 5)
  }

  private func strokes(_ strokes: [OverlayStroke]) {
    for stroke in strokes {
      guard let first = stroke.points.first else { continue }
      let path = NSBezierPath()
      path.move(to: NSPoint(x: first.x, y: first.y))
      for p in stroke.points.dropFirst() { path.line(to: NSPoint(x: p.x, y: p.y)) }
      glowing(path, width: 4)
    }
  }

  private func label(_ text: String, _ region: Rect) {
    let attributes: [NSAttributedString.Key: Any] = [
      .font: NSFont.systemFont(ofSize: 14, weight: .semibold), .foregroundColor: NSColor.white,
    ]
    let string = NSAttributedString(string: text, attributes: attributes)
    let textSize = string.size()
    let box = MarkLayout.label(
      size: (textSize.width + 24, textSize.height + 12), near: region, display: size)
    let rect = NSRect(x: box.x, y: box.y, width: box.width, height: box.height)
    let pill = NSBezierPath(roundedRect: rect, xRadius: rect.height / 2, yRadius: rect.height / 2)
    Self.deepBlue.withAlphaComponent(0.94).setFill()
    pill.fill()
    Self.cyan.withAlphaComponent(0.8).setStroke()
    pill.lineWidth = 1.5
    pill.stroke()
    string.draw(at: NSPoint(x: rect.minX + 12, y: rect.minY + 6))
  }
}
