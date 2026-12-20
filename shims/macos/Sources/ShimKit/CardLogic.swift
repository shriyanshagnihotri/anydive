// Approval and hand-off cards (ADR-0013, UX 4). An approval card asks the person to allow or deny
// one action; a hand-off card asks them to do something themselves (sign in, 2FA, a captcha) and
// say when they are done. Both answer with one key each, held with Option so that typing in an
// app never answers a card, and both end as a deny when the countdown runs out.

import Foundation
import Proto

/// What a card asks for. C-1 `approval.request` with `class: handoff` is a hand-off (RFC 0005).
public enum CardKind: String, Codable, Sendable {
  case approval
  case handoff
}

/// The keys that answer a visible card: ⌥⏎ allows (or continues), ⌥⌫ denies (or stops).
public enum CardKeys {
  static let option: UInt64 = 0x8_0000
  static let modifiers: UInt64 = 0x2_0000 | 0x4_0000 | 0x8_0000 | 0x10_0000
  static let returnKeys: Set<Int64> = [36, 76]  // Return, keypad Enter
  static let deleteKey: Int64 = 51

  /// The decision a key-down makes, or nil when it is not a card key. Option alone must be held.
  public static func decision(keyCode: Int64, flags: UInt64) -> ApprovalDecision? {
    guard flags & modifiers == option else { return nil }
    if returnKeys.contains(keyCode) { return .allow }
    if keyCode == deleteKey { return .deny }
    return nil
  }
}

/// The text of a card.
public struct CardText: Equatable, Sendable {
  public var title: String
  public var body: String
  public var allow: String
  public var deny: String

  /// Text for a card of `kind` with the request's summary.
  public init(kind: CardKind, summary: String) {
    let body = String(summary.trimmingCharacters(in: .whitespacesAndNewlines).prefix(500))
    switch kind {
    case .approval:
      title = "AnyDive needs your approval"
      self.body = body
      allow = "⌥⏎ Allow"
      deny = "⌥⌫ Deny"
    case .handoff:
      title = "Your turn"
      self.body = body
      allow = "⌥⏎ Continue"
      deny = "⌥⌫ Stop"
    }
  }

  /// The countdown line for `remaining` seconds.
  public static func countdown(kind: CardKind, remaining: Double) -> String {
    let seconds = max(Int(remaining.rounded(.up)), 0)
    switch kind {
    case .approval:
      return "Denied in \(seconds) s"
    case .handoff:
      return "Waiting for you · \(seconds / 60):" + String(format: "%02d", seconds % 60) + " left"
    }
  }

  /// The share of the countdown left, from 1 down to 0, for the bar.
  public static func fraction(remaining: Double, total: Double) -> Double {
    guard total > 0 else { return 0 }
    return min(max(remaining / total, 0), 1)
  }
}
