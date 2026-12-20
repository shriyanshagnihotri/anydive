// The action window (RFC 0002): the frontmost app and its focused window, as C-5 `window` reports
// it and the overlay outlines it.

import Foundation

/// Result of C-5 `window`. Bounds are global points (top-left origin of the primary display).
public struct WindowResult: Codable, Equatable, Sendable {
  public var pid: Int32
  public var app: String
  public var title: String?
  public var bounds: Rect?
  /// Milliseconds since this app came to the front, when the helper saw it happen.
  public var activatedMsAgo: Int64?

  /// Creates a result.
  public init(
    pid: Int32, app: String, title: String? = nil, bounds: Rect? = nil,
    activatedMsAgo: Int64? = nil
  ) {
    self.pid = pid
    self.app = app
    self.title = title
    self.bounds = bounds
    self.activatedMsAgo = activatedMsAgo
  }

  enum CodingKeys: String, CodingKey {
    case pid, app, title, bounds
    case activatedMsAgo = "activated_ms_ago"
  }

  /// The label people see next to the outline: "TextEdit — note.txt", clipped.
  public var label: String {
    let title = (title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    let text = title.isEmpty || title == app ? app : "\(app) — \(title)"
    return ActionPlan.clippedCaption(text, limit: 70)
  }
}

/// Remembers when each app came to the front (from NSWorkspace activation notices).
public struct ActivationLog: Sendable {
  private var lastPID: Int32?
  private var lastAtNs: UInt64 = 0

  /// Creates an empty log.
  public init() {}

  /// Records that `pid` came to the front at `atNs` (monotonic).
  public mutating func activated(pid: Int32, atNs: UInt64) {
    lastPID = pid
    lastAtNs = atNs
  }

  /// Milliseconds since `pid` came to the front, or nil when the helper did not see it.
  public func msAgo(pid: Int32, nowNs: UInt64) -> Int64? {
    guard pid == lastPID, nowNs >= lastAtNs else { return nil }
    return Int64((nowNs - lastAtNs) / 1_000_000)
  }
}
