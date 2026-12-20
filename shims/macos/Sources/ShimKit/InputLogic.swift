// Permission-free parts of input (A-3.3) and human-input detection (A-3.4): key names, motion
// paths, text segmentation, stop-key and takeover timing.

import CoreGraphics
import Foundation

/// A modifier key. Names follow C-2: cmd, ctrl, alt, shift.
public enum ModifierKey: String, CaseIterable, Sendable {
  case cmd, ctrl, alt, shift

  /// The virtual key code of the left-hand key.
  public var keyCode: CGKeyCode {
    switch self {
    case .cmd: return 55
    case .shift: return 56
    case .alt: return 58
    case .ctrl: return 59
    }
  }

  /// The event flag the modifier sets.
  public var flag: CGEventFlags {
    switch self {
    case .cmd: return .maskCommand
    case .shift: return .maskShift
    case .alt: return .maskAlternate
    case .ctrl: return .maskControl
    }
  }
}

/// One key to press: a virtual key code, or a character typed as Unicode.
public enum KeyStroke: Equatable, Sendable {
  case modifier(ModifierKey)
  case code(CGKeyCode)
  case unicode(String)

  /// The key code posted for this stroke (0 for Unicode strokes, which carry their text).
  public var keyCode: CGKeyCode {
    switch self {
    case .modifier(let modifier): return modifier.keyCode
    case .code(let code): return code
    case .unicode: return 0
    }
  }
}

/// Maps C-2 key names (W3C UI Events `key` values plus cmd, ctrl, alt, shift) to strokes.
public enum KeyMap {
  static let modifiers: [String: ModifierKey] = [
    "cmd": .cmd, "command": .cmd, "meta": .cmd, "super": .cmd,
    "ctrl": .ctrl, "control": .ctrl,
    "alt": .alt, "option": .alt,
    "shift": .shift,
  ]

  static let named: [String: CGKeyCode] = [
    "enter": 36, "return": 36, "tab": 48, " ": 49, "space": 49, "spacebar": 49,
    "backspace": 51, "escape": 53, "esc": 53, "delete": 117, "del": 117,
    "capslock": 57, "fn": 63, "help": 114,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "arrowleft": 123, "left": 123, "arrowright": 124, "right": 124,
    "arrowdown": 125, "down": 125, "arrowup": 126, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113,
  ]

  /// US-layout key codes for single characters.
  static let characters: [Character: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
    "`": 50,
  ]

  /// Resolves one key name. Unknown single characters are typed as Unicode.
  public static func stroke(for name: String) -> KeyStroke? {
    if name.count == 1, let character = name.first {
      if name == " " { return .code(49) }
      if let code = characters[Character(character.lowercased())] { return .code(code) }
      return .unicode(name)
    }
    let lower = name.lowercased()
    if let modifier = modifiers[lower] { return .modifier(modifier) }
    if let code = named[lower] { return .code(code) }
    return nil
  }

  /// The modifier named `name`, if it is one.
  public static func modifier(_ name: String) -> ModifierKey? {
    modifiers[name.lowercased()]
  }
}

/// A piece of `text` input: a key to press or characters to type as Unicode.
public enum TextSegment: Equatable, Sendable {
  case key(CGKeyCode)
  case characters(String)
}

/// Splits text into Unicode characters, with newline as Return and tab as Tab.
public func segmentText(_ text: String) -> [TextSegment] {
  text.map { character in
    switch character {
    case "\n", "\r\n", "\r": return .key(36)
    case "\t": return .key(48)
    default: return .characters(String(character))
    }
  }
}

/// Points along a straight pointer path, one per step, ending exactly at the target.
public func motionPath(
  from start: (x: Double, y: Double), to end: (x: Double, y: Double), durationMs: Int,
  stepMs: Int = 8
) -> [(x: Double, y: Double)] {
  let steps = max(1, durationMs / max(stepMs, 1))
  return (1...steps).map { index in
    let t = Double(index) / Double(steps)
    // Ease in and out so a person can follow the pointer.
    let eased = t * t * (3 - 2 * t)
    return (start.x + (end.x - start.x) * eased, start.y + (end.y - start.y) * eased)
  }
}

/// Detects the stop key: Escape pressed twice within one second.
public struct StopKeyDetector: Sendable {
  public let windowNs: UInt64
  private var lastNs: UInt64?

  /// Creates a detector with a window in nanoseconds.
  public init(windowNs: UInt64 = 1_000_000_000) {
    self.windowNs = windowNs
  }

  /// Records an Escape press; true when it completes the stop key.
  public mutating func escapePressed(atNs now: UInt64) -> Bool {
    if let lastNs, now >= lastNs, now - lastNs <= windowNs {
      self.lastNs = nil
      return true
    }
    lastNs = now
    return false
  }
}

/// Limits takeover reports to one per interval while human input continues.
public struct TakeoverThrottle: Sendable {
  public let intervalNs: UInt64
  private var lastNs: UInt64?

  /// Creates a throttle with an interval in nanoseconds.
  public init(intervalNs: UInt64 = 1_000_000_000) {
    self.intervalNs = intervalNs
  }

  /// True when a takeover at `now` should be reported; records it if so.
  public mutating func shouldReport(atNs now: UInt64) -> Bool {
    if let lastNs, now >= lastNs, now - lastNs < intervalNs { return false }
    lastNs = now
    return true
  }
}

/// Tells a deliberate mouse move from sensor drift (A-3.4). Clicks, scrolls and keys are human
/// input at once; a plain move counts only once the pointer has travelled `thresholdPoints`
/// within `windowNs`. A hand moving the mouse crosses this within a few milliseconds; a resting
/// or jittery sensor moving fractions of a point per event never does.
public struct MouseMotionFilter: Sendable {
  public let thresholdPoints: Double
  public let windowNs: UInt64
  private var windowStartNs: UInt64?
  private var travelled = 0.0
  private var last: (x: Double, y: Double)?

  /// Creates a filter; defaults are 6 points within 250 ms.
  public init(thresholdPoints: Double = 6, windowNs: UInt64 = 250_000_000) {
    self.thresholdPoints = thresholdPoints
    self.windowNs = windowNs
  }

  /// Records a mouse-moved event at a location in points; true when it completes a deliberate move.
  public mutating func moved(x: Double, y: Double, atNs now: UInt64) -> Bool {
    defer { last = (x, y) }
    guard let last else {
      windowStartNs = now
      return false
    }
    if let start = windowStartNs, now >= start, now - start <= windowNs {
      travelled += abs(x - last.x) + abs(y - last.y)
    } else {
      windowStartNs = now
      travelled = abs(x - last.x) + abs(y - last.y)
    }
    if travelled >= thresholdPoints {
      windowStartNs = nil
      travelled = 0
      return true
    }
    return false
  }
}
