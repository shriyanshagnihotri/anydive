// The summon prompt (ADR-0013, UX 1): a global key combination (default ⌥Space) opens a small
// prompt near the pointer, on the pointer's display. Enter sends the text to the brain as a new
// task, or as a revision while a run is active; Esc dismisses it. The prompt never activates
// the helper (the front app stays in front, so the action window does not change) and is left
// out of frames like the mic pill.

import AppKit
import CoreGraphics
import ShimKit

/// Listens for the summon combination with an active HID-level tap and consumes it, so neither
/// apps nor the takeover tap see it.
final class SummonKeyTap: @unchecked Sendable {
  let key: SummonKey
  /// Device bit of a held talk key; a press with it held is not a summon.
  let ignoring: UInt64
  private var tap: CFMachPort?
  /// Called on the main queue.
  var onSummon: (() -> Void)?

  init(key: SummonKey, ignoring: UInt64) {
    self.key = key
    self.ignoring = ignoring
  }

  /// Installs the tap on the main run loop. False when Accessibility is missing.
  func start() -> Bool {
    if tap != nil { return true }
    let mask = CGEventMask(1) << CGEventType.keyDown.rawValue
    let info = Unmanaged.passUnretained(self).toOpaque()
    guard
      let tap = CGEvent.tapCreate(
        tap: .cghidEventTap, place: .headInsertEventTap, options: .defaultTap,
        eventsOfInterest: mask, callback: summonKeyCallback, userInfo: info)
    else { return false }
    CFRunLoopAddSource(
      CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(nil, tap, 0), .commonModes)
    CGEvent.tapEnable(tap: tap, enable: true)
    self.tap = tap
    return true
  }

  /// True when the event is the summon combination and must be consumed.
  fileprivate func handle(type: CGEventType, event: CGEvent) -> Bool {
    if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
      if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
      return false
    }
    guard type == .keyDown,
      event.getIntegerValueField(.eventSourceUserData) != syntheticEventTag,
      event.getIntegerValueField(.keyboardEventAutorepeat) == 0,
      key.matches(
        keyCode: event.getIntegerValueField(.keyboardEventKeycode), flags: event.flags.rawValue,
        ignoring: ignoring)
    else { return false }
    DispatchQueue.main.async { [weak self] in self?.onSummon?() }
    return true
  }
}

private func summonKeyCallback(
  proxy: CGEventTapProxy, type: CGEventType, event: CGEvent, userInfo: UnsafeMutableRawPointer?
) -> Unmanaged<CGEvent>? {
  if let userInfo,
    Unmanaged<SummonKeyTap>.fromOpaque(userInfo).takeUnretainedValue().handle(
      type: type, event: event)
  {
    return nil
  }
  return Unmanaged.passUnretained(event)
}

/// A panel that can take typing without activating the helper.
private final class PromptPanel: NSPanel {
  override var canBecomeKey: Bool { true }
  override var canBecomeMain: Bool { false }
}

/// The floating prompt. Main thread only.
@MainActor
final class SummonPrompt: NSObject, NSTextFieldDelegate {
  static let size = (width: 460.0, height: 56.0)

  private let panel: PromptPanel
  private let field = NSTextField()
  private let hint = NSTextField(labelWithString: "")
  /// Called with the text when the person presses Enter.
  var onSend: ((String) -> Void)?
  var isShown: Bool { panel.isVisible }

  override init() {
    let frame = NSRect(x: 0, y: 0, width: Self.size.width, height: Self.size.height)
    panel = PromptPanel(
      contentRect: frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered,
      defer: false)
    super.init()
    panel.title = "AnyDive Prompt"
    panel.level = .popUpMenu
    panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.hasShadow = true
    panel.sharingType = .none
    panel.hidesOnDeactivate = false
    panel.contentView = PromptBackground(frame: frame)

    field.frame = NSRect(x: 18, y: 16, width: frame.width - 120, height: 24)
    field.isBordered = false
    field.drawsBackground = false
    field.focusRingType = .none
    field.font = .systemFont(ofSize: 16)
    field.textColor = .white
    field.placeholderAttributedString = NSAttributedString(
      string: "Ask AnyDive to do something…",
      attributes: [.foregroundColor: NSColor(white: 1, alpha: 0.45), .font: field.font as Any])
    field.delegate = self
    field.cell?.usesSingleLineMode = true
    field.cell?.isScrollable = true
    panel.contentView?.addSubview(field)

    hint.frame = NSRect(x: frame.width - 96, y: 19, width: 84, height: 18)
    hint.alignment = .right
    hint.font = .systemFont(ofSize: 11, weight: .medium)
    hint.textColor = NSColor(
      srgbRed: BrandColor.cyanGlow.red, green: BrandColor.cyanGlow.green,
      blue: BrandColor.cyanGlow.blue, alpha: 0.85)
    panel.contentView?.addSubview(hint)
  }

  /// Opens the prompt near the pointer on the pointer's display. `running` changes the hint.
  func show(running: Bool) {
    let mouse = NSEvent.mouseLocation
    let screen =
      NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main
    if let area = screen?.visibleFrame {
      let origin = SummonLayout.origin(
        pointer: (mouse.x, mouse.y), size: Self.size,
        visible: Rect(
          x: area.minX, y: area.minY, width: area.width, height: area.height))
      panel.setFrameOrigin(NSPoint(x: origin.x, y: origin.y))
    }
    hint.stringValue = running ? "⏎ revise · esc" : "⏎ send · esc"
    field.stringValue = ""
    panel.makeKeyAndOrderFront(nil)
    panel.makeFirstResponder(field)
  }

  func dismiss() {
    panel.orderOut(nil)
    field.stringValue = ""
  }

  func control(
    _ control: NSControl, textView: NSTextView, doCommandBy selector: Selector
  ) -> Bool {
    switch selector {
    case #selector(NSResponder.insertNewline(_:)):
      let typed = field.stringValue
      dismiss()
      if let text = SummonLayout.text(typed) { onSend?(text) }
      return true
    case #selector(NSResponder.cancelOperation(_:)):
      dismiss()
      return true
    default:
      return false
    }
  }
}

/// Deep blue rounded body with a cyan rim, as the pill.
private final class PromptBackground: NSView {
  override func draw(_ dirtyRect: NSRect) {
    let body = NSBezierPath(
      roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 14, yRadius: 14)
    NSColor(
      srgbRed: BrandColor.deepBlue.red, green: BrandColor.deepBlue.green,
      blue: BrandColor.deepBlue.blue, alpha: 0.96
    ).setFill()
    body.fill()
    NSColor(
      srgbRed: BrandColor.cyanGlow.red, green: BrandColor.cyanGlow.green,
      blue: BrandColor.cyanGlow.blue, alpha: 0.8
    ).setStroke()
    body.lineWidth = 1.5
    body.stroke()
  }
}
