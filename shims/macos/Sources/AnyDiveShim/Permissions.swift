// macOS permission (TCC) state. Preflight calls never prompt; only --request-permissions does.

import ApplicationServices
import CoreGraphics
import ShimKit

/// Reads and requests the permissions the helper needs.
enum PermissionCheck {
  /// Current state, without prompting.
  static func current() -> Permissions {
    Permissions(
      screenRecording: CGPreflightScreenCaptureAccess(),
      accessibility: AXIsProcessTrusted(),
      inputMonitoring: CGPreflightListenEventAccess(),
      postEvents: CGPreflightPostEventAccess())
  }

  /// Shows the system prompts for every missing permission. Development aid only.
  static func request() -> Permissions {
    let state = current()
    if !state.screenRecording { _ = CGRequestScreenCaptureAccess() }
    if !state.accessibility {
      let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
      _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
    }
    if !state.inputMonitoring { _ = CGRequestListenEventAccess() }
    if !state.postEvents { _ = CGRequestPostEventAccess() }
    return current()
  }
}
