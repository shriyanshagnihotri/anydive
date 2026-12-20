// The action window (RFC 0002): which app is in front, since when, and its focused window, read
// through accessibility. Serves C-5 `window` and the overlay's outline.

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
}
