// The action window (RFC 0002): which app is in front, since when, and its focused window, read
// through accessibility. Serves C-5 `window`, `window.activate` (RFC 0011) and the overlay's
// outline.

import AppKit
import ApplicationServices
import ShimKit

/// Tracks app activations and reads the focused window. Thread-safe.
final class WindowWatch: @unchecked Sendable {
  private let lock = NSLock()
  private var log = ActivationLog()
  private var observer: NSObjectProtocol?

  /// Starts listening for app activations. Must run on the main thread.
  func start() {
    guard observer == nil else { return }
    observer = NSWorkspace.shared.notificationCenter.addObserver(
      forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: nil
    ) { [weak self] note in
      guard
        let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
      else { return }
      self?.activated(pid: app.processIdentifier)
    }
  }

  private func activated(pid: Int32) {
    lock.lock()
    log.activated(pid: pid, atNs: DispatchTime.now().uptimeNanoseconds)
    lock.unlock()
  }

  /// The frontmost app and its focused window. Never blocks long: accessibility calls time out
  /// after 200 ms. Nil when no app is in front.
  func current() -> WindowResult? {
    guard let app = NSWorkspace.shared.frontmostApplication else { return nil }
    let pid = app.processIdentifier
    lock.lock()
    let ago = log.msAgo(pid: pid, nowNs: DispatchTime.now().uptimeNanoseconds)
    lock.unlock()
    var result = WindowResult(
      pid: pid, app: app.localizedName ?? app.bundleIdentifier ?? "pid \(pid)",
      activatedMsAgo: ago)
    let element = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(element, 0.2)
    var focused: CFTypeRef?
    guard
      AXUIElementCopyAttributeValue(element, kAXFocusedWindowAttribute as CFString, &focused)
        == .success, let window = focused, CFGetTypeID(window) == AXUIElementGetTypeID()
    else { return result }
    // swift-format-ignore: NeverForceUnwrap
    let node = window as! AXUIElement
    var title: CFTypeRef?
    if AXUIElementCopyAttributeValue(node, kAXTitleAttribute as CFString, &title) == .success,
      let text = title as? String, !text.isEmpty
    {
      result.title = text
    }
    result.bounds = LiveAXSource().frame(of: node)
    return result
  }

  /// Brings the app to the front and raises its main window (RFC 0011). Sends no input events:
  /// it asks through accessibility, then through AppKit, so it works while the helper is in the
  /// background.
  func activate(pid: Int32) throws {
    guard let app = NSRunningApplication(processIdentifier: pid), !app.isTerminated else {
      throw ShimError.target("no running app with pid \(pid)")
    }
    let element = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(element, 0.2)
    _ = AXUIElementSetAttributeValue(element, kAXFrontmostAttribute as CFString, kCFBooleanTrue)
    var main: CFTypeRef?
    if AXUIElementCopyAttributeValue(element, kAXMainWindowAttribute as CFString, &main)
      == .success, let window = main, CFGetTypeID(window) == AXUIElementGetTypeID()
    {
      // swift-format-ignore: NeverForceUnwrap
      _ = AXUIElementPerformAction(window as! AXUIElement, kAXRaiseAction as CFString)
    }
    if !app.isActive { _ = app.activate() }
  }
}
