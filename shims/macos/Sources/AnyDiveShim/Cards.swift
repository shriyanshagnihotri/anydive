// Approval and hand-off cards (ADR-0013, UX 4): a small brand-coloured panel at the top of the
// display with the request, a countdown bar and two answers. The buttons take clicks; ⌥⏎ and ⌥⌫
// answer from the keyboard (EventTap consumes them while a card is shown). The panel never takes
// focus and is left out of frames.

import AppKit
import Foundation
import Proto
import ShimKit

private func brand(_ rgb: (red: Double, green: Double, blue: Double), _ alpha: Double = 1)
  -> NSColor
{
  NSColor(srgbRed: rgb.red, green: rgb.green, blue: rgb.blue, alpha: alpha)
}

/// One card. Calls `decide` once: on a click, a card key or the countdown running out (deny).
final class ApprovalPanel: NSPanel {
  let card: ApprovalCard
  let kind: CardKind
  private let total: Double
  private let deadline: Date
  private let decide: (ApprovalDecision, ApprovalBy) -> Void
  private let countdown = NSTextField(labelWithString: "")
  private let bar = CardBar()
  private var timer: Timer?
  private var answered = false

  init(
    card: ApprovalCard, screen: NSScreen, decide: @escaping (ApprovalDecision, ApprovalBy) -> Void
  ) {
    self.card = card
    kind = card.kind ?? .approval
    total = Double(max(card.timeoutMs, 0)) / 1000
    deadline = Date().addingTimeInterval(total)
    self.decide = decide
    let size = NSSize(width: 460, height: 168)
    let origin = NSPoint(
      x: screen.visibleFrame.midX - size.width / 2, y: screen.visibleFrame.maxY - size.height - 24)
    super.init(
      contentRect: NSRect(origin: origin, size: size),
      styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    title = kind == .handoff ? "AnyDive: your turn" : "AnyDive needs your approval"
    level = .screenSaver
    sharingType = .none
    isOpaque = false
    backgroundColor = .clear
    hasShadow = true
    isReleasedWhenClosed = false
    becomesKeyOnlyIfNeeded = true
    collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
    contentView = layout(size: size)
    tick()
    let timer = Timer(timeInterval: 0.2, repeats: true) { [weak self] _ in self?.tick() }
    RunLoop.main.add(timer, forMode: .common)
    self.timer = timer
  }

  func stop() {
    timer?.invalidate()
    timer = nil
  }

  /// Answers the card once, by the person (a click or a card key).
  func answer(_ decision: ApprovalDecision) {
    finish(decision, by: .overlay)
  }

  private func finish(_ decision: ApprovalDecision, by: ApprovalBy) {
    guard !answered else { return }
    answered = true
    stop()
    decide(decision, by)
  }

  private func layout(size: NSSize) -> NSView {
    let text = CardText(kind: kind, summary: card.summary)
    let view = CardBackground(frame: NSRect(origin: .zero, size: size))
    let heading = NSTextField(labelWithString: text.title)
    heading.font = .systemFont(ofSize: 13, weight: .semibold)
    heading.textColor = brand(BrandColor.cyanGlow)
    heading.frame = NSRect(x: 20, y: size.height - 36, width: size.width - 40, height: 18)
    let body = NSTextField(wrappingLabelWithString: text.body)
    body.font = .systemFont(ofSize: 15, weight: .medium)
    body.textColor = .white
    body.maximumNumberOfLines = 3
    body.lineBreakMode = .byWordWrapping
    body.cell?.truncatesLastVisibleLine = true
    body.frame = NSRect(x: 20, y: 66, width: size.width - 40, height: 62)
    countdown.font = .monospacedDigitSystemFont(ofSize: 11, weight: .regular)
    countdown.textColor = NSColor(white: 1, alpha: 0.7)
    countdown.frame = NSRect(x: 20, y: 22, width: 200, height: 16)
    bar.frame = NSRect(x: 20, y: 48, width: size.width - 40, height: 3)
    let allow = CardButton(
      title: text.allow, primary: true, target: self, action: #selector(allowClicked))
    allow.frame = NSRect(x: size.width - 250, y: 14, width: 120, height: 30)
    let deny = CardButton(
      title: text.deny, primary: false, target: self, action: #selector(denyClicked))
    deny.frame = NSRect(x: size.width - 122, y: 14, width: 102, height: 30)
    [heading, body, bar, countdown, allow, deny].forEach(view.addSubview)
    return view
  }

  private func tick() {
    let remaining = deadline.timeIntervalSinceNow
    if remaining <= 0 {
      finish(.deny, by: .timeout)
      return
    }
    countdown.stringValue = CardText.countdown(kind: kind, remaining: remaining)
    bar.fraction = CardText.fraction(remaining: remaining, total: total)
  }

  @objc private func allowClicked() { answer(.allow) }
  @objc private func denyClicked() { answer(.deny) }
}

/// Deep blue rounded body with a cyan rim.
private final class CardBackground: NSView {
  override func draw(_ dirtyRect: NSRect) {
    let body = NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 16, yRadius: 16)
    brand(BrandColor.deepBlue, 0.97).setFill()
    body.fill()
    brand(BrandColor.cyanGlow, 0.85).setStroke()
    body.lineWidth = 1.5
    body.stroke()
  }
}

/// The countdown bar: cyan, shrinking from the right.
private final class CardBar: NSView {
  var fraction = 1.0 {
    didSet { needsDisplay = true }
  }

  override func draw(_ dirtyRect: NSRect) {
    NSColor(white: 1, alpha: 0.12).setFill()
    NSBezierPath(roundedRect: bounds, xRadius: 1.5, yRadius: 1.5).fill()
    brand(BrandColor.cyanGlow).setFill()
    let filled = NSRect(x: 0, y: 0, width: bounds.width * fraction, height: bounds.height)
    NSBezierPath(roundedRect: filled, xRadius: 1.5, yRadius: 1.5).fill()
  }
}

/// A flat pill button: cyan for the primary answer, outlined for the other.
private final class CardButton: NSButton {
  private let primary: Bool

  init(title: String, primary: Bool, target: AnyObject, action: Selector) {
    self.primary = primary
    super.init(frame: .zero)
    self.title = title
    self.target = target
    self.action = action
    isBordered = false
    font = .systemFont(ofSize: 13, weight: .semibold)
  }

  required init?(coder: NSCoder) { nil }

  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

  override func draw(_ dirtyRect: NSRect) {
    let pill = NSBezierPath(
      roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: bounds.height / 2,
      yRadius: bounds.height / 2)
    if primary {
      brand(BrandColor.cyanGlow).setFill()
      pill.fill()
    } else {
      brand(BrandColor.cyanGlow, 0.7).setStroke()
      pill.lineWidth = 1
      pill.stroke()
    }
    let attributes: [NSAttributedString.Key: Any] = [
      .font: font as Any,
      .foregroundColor: primary ? brand(BrandColor.deepBlue) : NSColor.white,
    ]
    let text = NSAttributedString(string: title, attributes: attributes)
    let size = text.size()
    text.draw(at: NSPoint(x: (bounds.width - size.width) / 2, y: (bounds.height - size.height) / 2))
  }
}
