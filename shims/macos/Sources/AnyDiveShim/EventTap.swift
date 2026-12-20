// Listen-only event tap for human input and the stop key (A-3.4). Synthetic events carry the
// "ANYD" tag and are ignored, so takeover reports only the human (C-4).

import CoreGraphics
import Foundation
import ShimKit

/// Watches the session's input events on the main run loop.
final class EventTap: @unchecked Sendable {
  private var tap: CFMachPort?
  private let lock = NSLock()
  private var stopKey = StopKeyDetector()
  private var motion = MouseMotionFilter()
  private var suspended = false
  /// Called for human mouse or keyboard input (not while suspended).
  var onHuman: ((TakeoverKindName) -> Void)?
  /// Called when Escape was pressed twice within one second.
  var onStopKey: (() -> Void)?

  /// The kind of human input seen.
  enum TakeoverKindName: String {
    case mouse, keyboard
  }

  /// Installs the tap. Must run on the main thread. False when Input Monitoring is missing.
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
        tap: .cgSessionEventTap, place: .headInsertEventTap, options: .listenOnly,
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

  fileprivate func handle(type: CGEventType, event: CGEvent) {
    switch type {
    case .tapDisabledByTimeout, .tapDisabledByUserInput:
      if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
      return
    default: break
    }
    if event.getIntegerValueField(.eventSourceUserData) == syntheticEventTag { return }
    let keyboard = type == .keyDown || type == .keyUp || type == .flagsChanged
    if type == .keyDown, event.getIntegerValueField(.keyboardEventKeycode) == 53,
      event.getIntegerValueField(.keyboardEventAutorepeat) == 0
    {
      lock.lock()
      let stop = stopKey.escapePressed(atNs: DispatchTime.now().uptimeNanoseconds)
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
      type == .mouseMoved
      && !motion.moved(
        x: event.location.x, y: event.location.y, atNs: DispatchTime.now().uptimeNanoseconds)
    lock.unlock()
    if drift { return }
    if !quiet { onHuman?(keyboard ? .keyboard : .mouse) }
  }
}

private func eventTapCallback(
  proxy: CGEventTapProxy, type: CGEventType, event: CGEvent, userInfo: UnsafeMutableRawPointer?
) -> Unmanaged<CGEvent>? {
  if let userInfo {
    Unmanaged<EventTap>.fromOpaque(userInfo).takeUnretainedValue().handle(type: type, event: event)
  }
  return Unmanaged.passUnretained(event)
}
