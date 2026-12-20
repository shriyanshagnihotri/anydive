// Pass-through event tap for human input and the stop key (A-3.4). Synthetic events carry the
// "ANYD" tag and are ignored, so takeover reports only the human (C-4).
//
// The tap is a default (active) tap that returns every event unchanged. Unlike a listen-only tap,
// which needs Input Monitoring, an active tap is authorised by Accessibility, which the helper
// needs anyway to post input. So two permissions suffice. Because an active tap sits in the
// event path, the callback only copies a few fields and hands them to a queue; it never waits.

import CoreGraphics
import Foundation
import Proto
import ShimKit

/// Watches the session's input events on the main run loop.
final class EventTap: @unchecked Sendable {
  private var tap: CFMachPort?
  private let lock = NSLock()
  private var stopKey = StopKeyDetector()
  private var motion = MouseMotionFilter()
  private var suspended = false
  private let queue = DispatchQueue(label: "anydive.tap", qos: .userInteractive)
  /// Called for human mouse or keyboard input (not while suspended).
  var onHuman: ((TakeoverKindName) -> Void)?
  /// Called when Escape was pressed twice within one second.
  var onStopKey: (() -> Void)?
  /// Called on the main queue with the answer when a card key (⌥⏎, ⌥⌫) is pressed while a card
  /// is shown. The key is consumed.
  var onCardKey: ((ApprovalDecision) -> Void)?

  /// The kind of human input seen.
  enum TakeoverKindName: String {
    case mouse, keyboard
  }

  /// Installs the tap. Must run on the main thread. False when Accessibility is missing.
  @discardableResult
  func start() -> Bool {
    if tap != nil { return true }
    let types: [CGEventType] = [
      .mouseMoved, .leftMouseDown, .leftMouseUp, .rightMouseDown, .rightMouseUp,
      .otherMouseDown, .otherMouseUp, .leftMouseDragged, .rightMouseDragged,
      .otherMouseDragged, .scrollWheel, .keyDown, .keyUp, .flagsChanged,
    ]
    let mask = types.reduce(CGEventMask(0)) { $0 | (CGEventMask(1) << $1.rawValue) }
    let info = Unmanaged.passUnretained(self).toOpaque()
    guard
      let tap = CGEvent.tapCreate(
        tap: .cgSessionEventTap, place: .headInsertEventTap, options: .defaultTap,
        eventsOfInterest: mask, callback: eventTapCallback, userInfo: info)
    else { return false }
    let runLoopSource = CFMachPortCreateRunLoopSource(nil, tap, 0)
    CFRunLoopAddSource(CFRunLoopGetMain(), runLoopSource, .commonModes)
    CGEvent.tapEnable(tap: tap, enable: true)
    self.tap = tap
    return true
  }

  /// True once the tap is installed.
  var isRunning: Bool { tap != nil }

  /// While suspended (an approval card is shown) human input is not reported; the stop key is.
  func setSuspended(_ value: Bool) {
    lock.lock()
    suspended = value
    lock.unlock()
  }

  /// Called on the event path: re-enables a disabled tap, drops our own events and queues the
  /// rest. Must stay trivially fast. Returns true when the event is a card key to consume.
  fileprivate func observe(type: CGEventType, event: CGEvent) -> Bool {
    switch type {
    case .tapDisabledByTimeout, .tapDisabledByUserInput:
      if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
      return false
    default: break
    }
    if event.getIntegerValueField(.eventSourceUserData) == syntheticEventTag { return false }
    if type == .keyDown, let decision = cardKey(event) {
      DispatchQueue.main.async { [weak self] in self?.onCardKey?(decision) }
      return true
    }
    let seen = Seen(
      type: type,
      escape: type == .keyDown
        && event.getIntegerValueField(.keyboardEventKeycode) == 53
        && event.getIntegerValueField(.keyboardEventAutorepeat) == 0,
      x: event.location.x, y: event.location.y, atNs: DispatchTime.now().uptimeNanoseconds)
    queue.async { [self] in handle(seen) }
    return false
  }

  /// The answer a key-down gives while a card is shown (the tap is suspended), else nil.
  private func cardKey(_ event: CGEvent) -> ApprovalDecision? {
    lock.lock()
    let cardShown = suspended
    lock.unlock()
    guard cardShown, event.getIntegerValueField(.keyboardEventAutorepeat) == 0 else { return nil }
    return CardKeys.decision(
      keyCode: event.getIntegerValueField(.keyboardEventKeycode), flags: event.flags.rawValue)
  }

  /// The fields of one human event the tap needs.
  private struct Seen {
    let type: CGEventType
    let escape: Bool
    let x: Double
    let y: Double
    let atNs: UInt64
  }

  private func handle(_ seen: Seen) {
    let keyboard = seen.type == .keyDown || seen.type == .keyUp || seen.type == .flagsChanged
    if seen.escape {
      lock.lock()
      let stop = stopKey.escapePressed(atNs: seen.atNs)
      lock.unlock()
      if stop {
        onStopKey?()
        return
      }
    }
    lock.lock()
    let quiet = suspended
    // Plain moves are ignored until they add up to a deliberate move (sensor drift, R-3).
    let drift =
      seen.type == .mouseMoved && !motion.moved(x: seen.x, y: seen.y, atNs: seen.atNs)
    lock.unlock()
    if drift { return }
    if !quiet { onHuman?(keyboard ? .keyboard : .mouse) }
  }
}

private func eventTapCallback(
  proxy: CGEventTapProxy, type: CGEventType, event: CGEvent, userInfo: UnsafeMutableRawPointer?
) -> Unmanaged<CGEvent>? {
  if let userInfo,
    Unmanaged<EventTap>.fromOpaque(userInfo).takeUnretainedValue().observe(type: type, event: event)
  {
    return nil  // a card key: answered by the card, seen by no app
  }
  // Pass through: the event continues unchanged.
  return Unmanaged.passUnretained(event)
}
