// The mic pill (ADR-0014): a small panel near the bottom centre of the main display. It takes
// clicks, never takes focus and is left out of frames (sharingType none, and the capture helper
// excludes every process running this binary).

import AppKit
import ShimKit

private func brand(_ rgb: (red: Double, green: Double, blue: Double), _ alpha: Double = 1)
  -> NSColor
{
  NSColor(srgbRed: rgb.red, green: rgb.green, blue: rgb.blue, alpha: alpha)
}

private let lightGrey = NSColor(srgbRed: 0xDB / 255, green: 0xE1 / 255, blue: 0xE6 / 255, alpha: 1)

/// The pill window.
@MainActor
final class VoicePill {
  private let panel: NSPanel
  private let view = PillView(frame: NSRect(x: 0, y: 0, width: 400, height: 54))
  var onClick: (() -> Void)? {
    get { view.onClick }
    set { view.onClick = newValue }
  }

  init() {
    panel = NSPanel(
      contentRect: view.frame, styleMask: [.borderless, .nonactivatingPanel],
      backing: .buffered, defer: false)
    panel.title = "AnyDive Voice"
    panel.level = .statusBar
    panel.collectionBehavior = [
      .canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle,
    ]
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.hasShadow = true
    panel.sharingType = .none
    panel.hidesOnDeactivate = false
    panel.becomesKeyOnlyIfNeeded = true
    panel.contentView = view
  }

  func show() {
    if let screen = NSScreen.main {
      let area = screen.visibleFrame
      panel.setFrameOrigin(
        NSPoint(x: area.midX - view.frame.width / 2, y: area.minY + 28))
    }
    panel.orderFrontRegardless()
  }

  func render(_ model: PillModel, level: Double) {
    view.model = model
    view.level = level
    view.needsDisplay = true
  }
}

/// Draws the pill from a `PillModel`.
private final class PillView: NSView {
  var model = PillModel()
  var level = 0.0
  var onClick: (() -> Void)?

  override var isFlipped: Bool { true }
  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
  override func mouseDown(with event: NSEvent) { onClick?() }

  override func draw(_ dirtyRect: NSRect) {
    let active = model.phase == .listening || model.phase == .transcribing
    let body = NSBezierPath(
      roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: bounds.height / 2,
      yRadius: bounds.height / 2)
    brand(BrandColor.deepBlue, 0.94).setFill()
    body.fill()
    brand(BrandColor.cyanGlow, active ? 0.9 : 0.35).setStroke()
    body.lineWidth = active ? 2 : 1
    body.stroke()
    drawMic(active: active)
    drawText()
  }

  private func drawMic(active: Bool) {
    let circle = NSRect(x: 9, y: 9, width: bounds.height - 18, height: bounds.height - 18)
    let disc = NSBezierPath(ovalIn: circle)
    if model.phase == .listening {
      brand(BrandColor.cyanGlow).setFill()
      disc.fill()
      // Level meter: five bars inside the disc.
      let bars = LevelMeter.bars(value: level)
      let width = 3.0
      let gap = 2.0
      let total = Double(bars.count) * width + Double(bars.count - 1) * gap
      var x = circle.midX - total / 2
      brand(BrandColor.deepBlue).setFill()
      for height in bars {
        let barHeight = (circle.height - 12) * height
        NSBezierPath(
          roundedRect: NSRect(
            x: x, y: circle.midY - barHeight / 2, width: width, height: barHeight),
          xRadius: 1.5, yRadius: 1.5
        ).fill()
        x += width + gap
      }
      return
    }
    brand(BrandColor.cyanGlow, active ? 0.9 : 0.6).setStroke()
    disc.lineWidth = 1.5
    disc.stroke()
    // A simple microphone glyph.
    brand(BrandColor.cyanGlow, model.phase == .unavailable ? 0.4 : 0.95).setFill()
    let capsule = NSRect(x: circle.midX - 4, y: circle.minY + 8, width: 8, height: 13)
    NSBezierPath(roundedRect: capsule, xRadius: 4, yRadius: 4).fill()
    let stand = NSBezierPath()
    stand.move(to: NSPoint(x: circle.midX - 7, y: circle.minY + 16))
    stand.curve(
      to: NSPoint(x: circle.midX + 7, y: circle.minY + 16),
      controlPoint1: NSPoint(x: circle.midX - 7, y: circle.minY + 26),
      controlPoint2: NSPoint(x: circle.midX + 7, y: circle.minY + 26))
    stand.move(to: NSPoint(x: circle.midX, y: circle.minY + 24))
    stand.line(to: NSPoint(x: circle.midX, y: circle.maxY - 6))
    stand.lineWidth = 1.5
    brand(BrandColor.cyanGlow, 0.95).setStroke()
    stand.stroke()
  }

  private func drawText() {
    let left = bounds.height + 2
    let width = bounds.width - left - 18
    let caption: [NSAttributedString.Key: Any] = [
      .font: NSFont.systemFont(ofSize: 10, weight: .semibold),
      .foregroundColor: model.phase == .sent ? brand(BrandColor.cyanGlow) : lightGrey,
    ]
    let line: [NSAttributedString.Key: Any] = [
      .font: NSFont.systemFont(ofSize: 13, weight: .medium),
      .foregroundColor: NSColor.white,
    ]
    NSString(string: model.caption.uppercased()).draw(
      with: NSRect(x: left, y: 9, width: width, height: 14),
      options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine], attributes: caption)
    NSString(string: model.line).draw(
      with: NSRect(x: left, y: 24, width: width, height: 20),
      options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine], attributes: line)
  }
}
