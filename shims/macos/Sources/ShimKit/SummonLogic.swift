// The summon prompt (ADR-0013, UX 1): a global key combination opens a small prompt near the
// pointer. Pure logic: the key combination, where the prompt goes, and what is sent.

import Foundation

/// A key combination such as `option+space` or `control+shift+k`.
public struct SummonKey: Equatable, Sendable {
  /// Quartz modifier flags (CGEventFlags raw values).
  public static let shift: UInt64 = 0x2_0000
  public static let control: UInt64 = 0x4_0000
  public static let option: UInt64 = 0x8_0000
  public static let command: UInt64 = 0x10_0000
  static let all = shift | control | option | command

  /// The default: option and space.
  public static let standard = SummonKey(keyCode: 49, modifiers: option)

  public let keyCode: Int64
  public let modifiers: UInt64

  public init(keyCode: Int64, modifiers: UInt64) {
    self.keyCode = keyCode
    self.modifiers = modifiers
  }

  /// Parses `modifier+...+key`. Needs control, option or command, so plain typing never
  /// matches. Nil for anything else.
  public init?(parsing text: String) {
    let parts = text.lowercased().split(separator: "+").map {
      $0.trimmingCharacters(in: .whitespaces)
    }
    guard let keyName = parts.last, let code = SummonKey.keyCodes[keyName] else { return nil }
    var modifiers: UInt64 = 0
    for name in parts.dropLast() {
      guard let flag = SummonKey.modifierNames[name], modifiers & flag == 0 else { return nil }
      modifiers |= flag
    }
    guard modifiers & (SummonKey.control | SummonKey.option | SummonKey.command) != 0 else {
      return nil
    }
    self.init(keyCode: code, modifiers: modifiers)
  }

  /// True when a key-down with these Quartz flags is this combination: the same key and exactly
  /// these modifiers. `ignoring` is a device-dependent mask (for example the right Option key,
  /// when it is the talk key); a press with it held never matches.
  public func matches(keyCode: Int64, flags: UInt64, ignoring: UInt64 = 0) -> Bool {
    guard keyCode == self.keyCode, flags & SummonKey.all == modifiers else { return false }
    return ignoring == 0 || flags & ignoring == 0
  }

  /// For people: `⌥Space`, `⌃⇧K`.
  public var label: String {
    var text = ""
    if modifiers & SummonKey.control != 0 { text += "⌃" }
    if modifiers & SummonKey.option != 0 { text += "⌥" }
    if modifiers & SummonKey.shift != 0 { text += "⇧" }
    if modifiers & SummonKey.command != 0 { text += "⌘" }
    let name = SummonKey.keyCodes.first { $0.value == keyCode }?.key ?? "?"
    return text + (name == "space" ? "Space" : name.uppercased())
  }

  static let modifierNames: [String: UInt64] = [
    "shift": shift, "control": control, "ctrl": control, "option": option, "alt": option,
    "command": command, "cmd": command,
  ]

  /// US-layout key codes.
  static let keyCodes: [String: Int64] = [
    "space": 49, "return": 36, "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7,
    "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18,
    "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31,
    "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
  ]
}

/// Where the prompt goes and what it sends.
public enum SummonLayout {
  /// Longest text sent, in characters.
  public static let maxText = 2000
  /// Gap between the pointer and the prompt, in points.
  public static let gap = 14.0

  /// The prompt's origin (bottom-left, Cocoa coordinates: y grows upwards) for a prompt of
  /// `size` near `pointer`, kept inside `visible` (the visible frame of the pointer's screen).
  /// Below and right of the pointer when it fits, else flipped above or left.
  public static func origin(
    pointer: (x: Double, y: Double), size: (width: Double, height: Double),
    visible: Rect
  ) -> (x: Double, y: Double) {
    var x = pointer.x + gap
    if x + size.width > visible.x + visible.width { x = pointer.x - gap - size.width }
    var y = pointer.y - gap - size.height
    if y < visible.y { y = pointer.y + gap }
    x = min(max(x, visible.x), visible.x + visible.width - size.width)
    y = min(max(y, visible.y), visible.y + visible.height - size.height)
    return (x, y)
  }

  /// The text to send, or nil when there is nothing to send: trimmed and cut to `maxText`.
  public static func text(_ typed: String) -> String? {
    let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return nil }
    return String(trimmed.prefix(maxText))
  }
}
