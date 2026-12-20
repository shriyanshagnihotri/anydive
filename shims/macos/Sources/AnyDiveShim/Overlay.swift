// Overlay (A-3.6): a transparent click-through window per display with the current label, a
// pointer trail and strokes, the animated action view and action-window outline (ActionLayer.swift), plus a clickable approval card with a countdown. The helper's own
// windows are always excluded from capture (Capture), and sharingType is .none as a second guard.

import AppKit
import Foundation
import Proto
import ShimKit

/// Owns the overlay windows. Every method must run on the main thread.
final class Overlay {
  private var windows: [String: (window: NSWindow, view: OverlayView, actions: ActionView)] = [:]
  private var card: ApprovalPanel?
  /// Called with the decision when a card is answered or times out.
  var onDecision: ((ApprovalNotice) -> Void)?
  /// Called when a card appears (true) or goes away (false).
  var onCardVisible: ((Bool) -> Void)?
  /// Reads the front window off the main thread and calls back on it (RFC 0002). During a run
  /// (from the first action until clear) the overlay outlines that window.
  var windowSource: ((@escaping (WindowResult?) -> Void) -> Void)?
  private var outlineTimer: Timer?
  private var refreshing = false

  /// Creates the primary display's window up front, so the helper owns a window before capture
  /// builds its first filter.
  func prepare() {
    if let primary = Displays.all().first { _ = surface(for: primary) }
  }

  /// Applies an `overlay.update`.
  func update(_ params: OverlayParams) throws {
    let display = try Displays.find(params.display)
    let entry = surface(for: display)
    let view = entry.view
    if params.clear == true {
      view.label = ""
      view.strokes = []
      view.trail = []
      view.marks = []
      entry.actions.clear()
      followWindow(false)
    }
    if let label = params.label { view.label = label }
    if let strokes = params.strokes { view.strokes = strokes }
    if let marks = params.marks { view.marks = MarkLayout.drawable(marks) }
    view.needsDisplay = true
    if let id = params.cancelApproval, card?.card.commandId == id { dismissCard() }
    if let approval = params.approval { show(approval, on: display) }
    if let action = params.action {
      entry.actions.show(action, pointer: Self.pointer(on: display))
      followWindow(true)
    }
  }

  /// Starts or stops outlining the front window, refreshed every 0.4 s.
  private func followWindow(_ on: Bool) {
    guard on else {
      outlineTimer?.invalidate()
      outlineTimer = nil
      for entry in windows.values { entry.actions.outline(nil, label: "") }
      return
    }
    guard outlineTimer == nil else { return }
    let timer = Timer(timeInterval: 0.4, repeats: true) { [weak self] _ in self?.refreshOutline() }
    RunLoop.main.add(timer, forMode: .common)
    outlineTimer = timer
    refreshOutline()
  }

  private func refreshOutline() {
    guard !refreshing, let source = windowSource else { return }
    refreshing = true
    source { [weak self] front in
      guard let self else { return }
      self.refreshing = false
      if self.outlineTimer != nil { self.drawOutline(front) }
    }
  }

  private func drawOutline(_ front: WindowResult?) {
    for display in Displays.all() {
      var local: CGRect?
      if let bounds = front?.bounds, display.globalBounds.intersects(bounds) {
        local = CGRect(
          x: bounds.x - display.x, y: bounds.y - display.y, width: bounds.width,
          height: bounds.height)
      }
      if local == nil && windows[display.id] == nil { continue }
      surface(for: display).actions.outline(local, label: front?.label ?? "")
    }
  }

  /// The real pointer in display points, if it is on this display.
  private static func pointer(on display: DisplayInfo) -> OverlayPoint? {
    guard let screen = screen(for: display) else { return nil }
    let location = NSEvent.mouseLocation
    guard screen.frame.contains(location) else { return nil }
    return OverlayPoint(x: location.x - screen.frame.minX, y: screen.frame.maxY - location.y)
  }

  /// Adds a pointer position (global points) to the trail of the display containing it.
  func addTrailPoint(x: Double, y: Double) {
    guard
      let display = Displays.all().first(where: {
        $0.globalBounds.intersects(Rect(x: x, y: y, width: 0.5, height: 0.5))
      }),
      let entry = windows[display.id]
    else { return }
    let now = Date()
    entry.view.trail.append((OverlayPoint(x: x - display.x, y: y - display.y), now))
    entry.view.trail.removeAll { now.timeIntervalSince($0.at) > 1 }
    entry.view.needsDisplay = true
  }

  private func show(_ approval: ApprovalCard, on display: DisplayInfo) {
    if let old = card {
      dismissCard()
      onDecision?(ApprovalNotice(commandId: old.card.commandId, decision: .deny, by: .timeout))
    }
    guard let screen = Self.screen(for: display) else { return }
    let panel = ApprovalPanel(card: approval, screen: screen) { [weak self] decision, by in
      guard let self, let current = self.card, current.card.commandId == approval.commandId
      else { return }
      self.dismissCard()
      self.onDecision?(
        ApprovalNotice(commandId: approval.commandId, decision: decision, by: by))
    }
    card = panel
    onCardVisible?(true)
    panel.orderFrontRegardless()
  }

  private func dismissCard() {
    card?.stop()
    card?.orderOut(nil)
    card = nil
    onCardVisible?(false)
  }

  private func surface(for display: DisplayInfo) -> (
    window: NSWindow, view: OverlayView, actions: ActionView
  ) {
    if let existing = windows[display.id] { return existing }
    let frame = Self.screen(for: display)?.frame ?? .zero
    let window = NSWindow(
      contentRect: frame, styleMask: .borderless, backing: .buffered, defer: false)
    window.isOpaque = false
    window.backgroundColor = .clear
    window.hasShadow = false
    window.level = .screenSaver
    window.ignoresMouseEvents = true
    window.sharingType = .none
    window.isReleasedWhenClosed = false
    window.collectionBehavior = [
      .canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle,
    ]
    let view = OverlayView(frame: NSRect(origin: .zero, size: frame.size))
    window.contentView = view
    let actions = ActionView(frame: view.bounds)
    actions.autoresizingMask = [.width, .height]
    actions.setScale(Self.screen(for: display)?.backingScaleFactor ?? 2)
    view.addSubview(actions)
    window.orderFrontRegardless()
    windows[display.id] = (window, view, actions)
    return (window, view, actions)
  }

  static func screen(for display: DisplayInfo) -> NSScreen? {
    NSScreen.screens.first {
      let number = $0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber
      return number.map { String($0.uint32Value) } == display.id
    }
  }
}

/// Draws label, strokes and trail. Flipped, so coordinates are display points from the top-left.
final class OverlayView: NSView {
  var label = ""
  var strokes: [OverlayStroke] = []
  var trail: [(point: OverlayPoint, at: Date)] = []
  var marks: [OverlayMark] = []

  override var isFlipped: Bool { true }

  override func draw(_ dirtyRect: NSRect) {
    NSColor.clear.set()
    dirtyRect.fill()
    for stroke in strokes { draw(stroke.points, kind: stroke.kind ?? .ink) }
    MarkPainter(size: (bounds.width, bounds.height)).draw(marks)
    if trail.count > 1 { draw(trail.map(\.point), kind: .trail) }
    drawLabel()
  }

  private func draw(_ points: [OverlayPoint], kind: StrokeKind) {
    guard let first = points.first else { return }
    let path = NSBezierPath()
    path.lineCapStyle = .round
    path.lineJoinStyle = .round
    path.move(to: NSPoint(x: first.x, y: first.y))
    for point in points.dropFirst() { path.line(to: NSPoint(x: point.x, y: point.y)) }
    switch kind {
    case .trail:
      NSColor(calibratedRed: 0.2, green: 0.85, blue: 1, alpha: 0.8).setStroke()
      path.lineWidth = 4
    case .ink:
      NSColor(calibratedRed: 0.05, green: 0.35, blue: 0.85, alpha: 0.9).setStroke()
      path.lineWidth = 3
    case .highlight:
      NSColor(calibratedRed: 1, green: 0.85, blue: 0.1, alpha: 0.35).setStroke()
      path.lineWidth = 18
    }
    path.stroke()
  }

  private func drawLabel() {
    guard !label.isEmpty else { return }
    let attributes: [NSAttributedString.Key: Any] = [
      .font: NSFont.systemFont(ofSize: 15, weight: .medium), .foregroundColor: NSColor.white,
    ]
    let text = NSAttributedString(string: label, attributes: attributes)
    let size = text.size()
    let box = NSRect(
      x: (bounds.width - size.width) / 2 - 14, y: 36, width: size.width + 28,
      height: size.height + 12)
    NSColor(calibratedRed: 0.03, green: 0.12, blue: 0.3, alpha: 0.85).setFill()
    NSBezierPath(roundedRect: box, xRadius: 10, yRadius: 10).fill()
    text.draw(at: NSPoint(x: box.minX + 14, y: box.minY + 6))
  }
}

/// A small clickable card: summary, countdown, Allow and Deny.
final class ApprovalPanel: NSPanel {
  let card: ApprovalCard
  private let deadline: Date
  private let decide: (ApprovalDecision, ApprovalBy) -> Void
  private let countdown = NSTextField(labelWithString: "")
  private var timer: Timer?

  init(
    card: ApprovalCard, screen: NSScreen, decide: @escaping (ApprovalDecision, ApprovalBy) -> Void
  ) {
    self.card = card
    self.deadline = Date().addingTimeInterval(Double(max(card.timeoutMs, 0)) / 1000)
    self.decide = decide
    let size = NSSize(width: 420, height: 150)
    let origin = NSPoint(
      x: screen.frame.midX - size.width / 2, y: screen.frame.maxY - size.height - 90)
    super.init(
      contentRect: NSRect(origin: origin, size: size),
      styleMask: [.nonactivatingPanel, .titled, .hudWindow, .utilityWindow], backing: .buffered,
      defer: false)
    title = "AnyDive needs your approval"
    level = .screenSaver
    sharingType = .none
    isReleasedWhenClosed = false
    becomesKeyOnlyIfNeeded = true
    collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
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

  private func layout(size: NSSize) -> NSView {
    let view = NSView(frame: NSRect(origin: .zero, size: size))
    let summary = NSTextField(wrappingLabelWithString: card.summary)
    summary.frame = NSRect(x: 16, y: 56, width: size.width - 32, height: 64)
    countdown.frame = NSRect(x: 16, y: 18, width: 150, height: 20)
    let allow = NSButton(title: "Allow", target: self, action: #selector(allowClicked))
    allow.frame = NSRect(x: size.width - 196, y: 12, width: 84, height: 30)
    allow.keyEquivalent = ""
    let deny = NSButton(title: "Deny", target: self, action: #selector(denyClicked))
    deny.frame = NSRect(x: size.width - 104, y: 12, width: 84, height: 30)
    [summary, countdown, allow, deny].forEach(view.addSubview)
    return view
  }

  private func tick() {
    let remaining = deadline.timeIntervalSinceNow
    if remaining <= 0 {
      stop()
      decide(.deny, .timeout)
      return
    }
    countdown.stringValue = "Denied in \(Int(remaining.rounded(.up))) s"
  }

  @objc private func allowClicked() {
    stop()
    decide(.allow, .overlay)
  }

  @objc private func denyClicked() {
    stop()
    decide(.deny, .overlay)
  }
}
