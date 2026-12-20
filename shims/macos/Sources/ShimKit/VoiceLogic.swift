// Pure logic of the voice helper (`anydive-shim --voice`, ADR-0014): speech detection, the
// level meter, the push-to-talk key and the pill's display state. No AppKit, no audio APIs, so
// it is tested in CI with synthetic audio.

import Foundation

/// Root mean square level of `samples` in dBFS, floored at -100.
public func rmsDecibels(_ samples: UnsafeBufferPointer<Float>) -> Double {
  guard !samples.isEmpty else { return -100 }
  var sum: Double = 0
  for sample in samples { sum += Double(sample) * Double(sample) }
  let rms = (sum / Double(samples.count)).squareRoot()
  return rms > 0 ? max(20 * log10(rms), -100) : -100
}

/// Convenience overload for arrays.
public func rmsDecibels(_ samples: [Float]) -> Double {
  samples.withUnsafeBufferPointer { rmsDecibels($0) }
}

/// What the speech detector saw in one audio block.
public enum SpeechEdge: Equatable, Sendable {
  case started
  case ended
}

/// Energy speech detector with an adaptive noise floor and hysteresis. Speech starts when the
/// level stays `startMargin` dB above the floor for `attackMs`, and ends after `hangoverMs` below
/// `stopMargin` dB above the floor.
public struct SpeechDetector: Sendable {
  public var startMargin: Double = 15
  public var stopMargin: Double = 9
  public var attackMs: Double = 60
  public var hangoverMs: Double = 800
  /// Levels quieter than this never count as speech, however quiet the room.
  public var absoluteFloor: Double = -55
  public private(set) var noiseFloor: Double = -60
  public private(set) var inSpeech = false
  /// The first `calibrationMs` after the mic opens only learn the noise floor.
  public var calibrationMs: Double = 200
  private var heardMs: Double = 0
  private var aboveMs: Double = 0
  private var belowMs: Double = 0

  public init() {}

  /// Feeds one block of `durationMs` at `level` dBFS. Returns an edge when speech starts or ends.
  public mutating func process(level: Double, durationMs: Double) -> SpeechEdge? {
    heardMs += durationMs
    if heardMs <= calibrationMs {
      noiseFloor += (level - noiseFloor) * 0.5
      noiseFloor = min(max(noiseFloor, -90), -25)
      return nil
    }
    if !inSpeech {
      // The floor follows quiet input quickly and loud input slowly.
      let rate = level < noiseFloor ? 0.3 : 0.02
      noiseFloor += (level - noiseFloor) * rate
      noiseFloor = min(max(noiseFloor, -90), -25)
    }
    let start = max(noiseFloor + startMargin, absoluteFloor)
    let stop = max(noiseFloor + stopMargin, absoluteFloor - 5)
    if inSpeech {
      belowMs = level < stop ? belowMs + durationMs : 0
      if belowMs >= hangoverMs {
        inSpeech = false
        belowMs = 0
        aboveMs = 0
        return .ended
      }
    } else {
      aboveMs = level >= start ? aboveMs + durationMs : 0
      if aboveMs >= attackMs {
        inSpeech = true
        aboveMs = 0
        belowMs = 0
        return .started
      }
    }
    return nil
  }

  /// Forgets the current utterance but keeps the learned noise floor.
  public mutating func reset() {
    inSpeech = false
    aboveMs = 0
    belowMs = 0
  }
}

/// Smoothed 0...1 level for the meter: fast attack, slow release.
public struct LevelMeter: Sendable {
  public private(set) var value: Double = 0
  public init() {}

  /// Maps -60...-10 dBFS to 0...1 and smooths it.
  public mutating func update(level: Double) -> Double {
    let target = min(max((level + 60) / 50, 0), 1)
    value += (target - value) * (target > value ? 0.6 : 0.15)
    return value
  }

  /// Heights of `count` bars for `value`, centre tallest, each 0.15...1.
  public static func bars(value: Double, count: Int = 5) -> [Double] {
    guard count > 0 else { return [] }
    let mid = Double(count - 1) / 2
    return (0..<count).map { index in
      let shape = 1 - 0.45 * abs(Double(index) - mid) / max(mid, 1)
      return max(0.15, min(1, value * shape * 1.3))
    }
  }
}

/// A key that can be held to talk. Right-hand modifiers only: they are rare in shortcuts.
public enum TalkKey: String, CaseIterable, Sendable {
  case rightOption = "right_option"
  case rightCommand = "right_command"
  case rightControl = "right_control"
  case rightShift = "right_shift"

  /// Virtual key code in `flagsChanged` events.
  public var keyCode: Int64 {
    switch self {
    case .rightOption: 61
    case .rightCommand: 54
    case .rightControl: 62
    case .rightShift: 60
    }
  }

  /// Device-dependent flag bit that is set while this exact key is down (IOLLEvent.h).
  public var deviceMask: UInt64 {
    switch self {
    case .rightOption: 0x40
    case .rightCommand: 0x10
    case .rightControl: 0x2000
    case .rightShift: 0x04
    }
  }

  /// Label for the pill, for example "right ⌥".
  public var label: String {
    switch self {
    case .rightOption: "right ⌥"
    case .rightCommand: "right ⌘"
    case .rightControl: "right ⌃"
    case .rightShift: "right ⇧"
    }
  }

  /// True when a `flagsChanged` event for `keyCode` with `flags` means the key went down.
  public func isDown(keyCode code: Int64, flags: UInt64) -> Bool? {
    guard code == keyCode else { return nil }
    return flags & deviceMask != 0
  }
}

/// What a push-to-talk key press means.
public enum TalkKeyAction: Equatable, Sendable {
  /// Start listening (key went down).
  case begin
  /// The key was held and released: finish the utterance.
  case end
  /// The key was only tapped: drop what was heard.
  case cancel
  /// Second tap of a double tap: switch hands-free mode.
  case toggleHandsFree
}

/// Turns key down and up times into push-to-talk actions. A press shorter than `tapMs` is a tap;
/// two taps within `doubleTapMs` toggle hands-free.
public struct TalkKeyGesture: Sendable {
  public var tapMs: Double = 250
  public var doubleTapMs: Double = 450
  private var downAt: Double?
  private var lastTapAt: Double?
  private var swallowNextUp = false

  public init() {}

  public mutating func keyDown(atMs: Double) -> TalkKeyAction? {
    guard downAt == nil else { return nil }  // auto-repeat or duplicate
    downAt = atMs
    if let last = lastTapAt, atMs - last <= doubleTapMs {
      lastTapAt = nil
      swallowNextUp = true
      return .toggleHandsFree
    }
    return .begin
  }

  public mutating func keyUp(atMs: Double) -> TalkKeyAction? {
    guard let start = downAt else { return nil }
    downAt = nil
    if swallowNextUp {
      swallowNextUp = false
      return nil
    }
    if atMs - start < tapMs {
      lastTapAt = atMs
      return .cancel
    }
    lastTapAt = nil
    return .end
  }
}

/// What the pill shows.
public enum PillPhase: String, Sendable {
  case idle, listening, transcribing, sent, unavailable
}

/// Display state of the mic pill. The view only draws what this says.
public struct PillModel: Equatable, Sendable {
  public var phase: PillPhase = .idle
  public var handsFree = false
  public var running = false
  public var runLabel = ""
  public var text = ""
  public var sentAsRevision = false
  public var key: TalkKey = .rightOption

  public init(key: TalkKey = .rightOption) { self.key = key }

  /// Main line of the pill.
  public var line: String {
    switch phase {
    case .idle:
      if handsFree { return "Hands-free: just speak" }
      return running ? "Hold \(key.label) to correct" : "Hold \(key.label) to talk"
    case .listening: return text.isEmpty ? "Listening…" : PillModel.tail(text)
    case .transcribing: return text.isEmpty ? "Transcribing…" : PillModel.tail(text)
    case .sent: return PillModel.tail(text)
    case .unavailable: return text.isEmpty ? "Voice unavailable" : PillModel.tail(text)
    }
  }

  /// Small caption above the main line.
  public var caption: String {
    switch phase {
    case .sent: return sentAsRevision ? "Revision sent" : "New task"
    case .listening: return handsFree ? "Listening (hands-free)" : "Listening"
    case .transcribing: return "Transcribing"
    case .unavailable: return "Voice"
    case .idle:
      guard running else { return "AnyDive voice" }
      return runLabel.isEmpty ? "Running" : "Running: \(PillModel.head(runLabel, limit: 40))"
    }
  }

  /// The end of `text`, so the newest words stay visible while speaking.
  public static func tail(_ text: String, limit: Int = 56) -> String {
    let flat = text.replacingOccurrences(of: "\n", with: " ")
      .trimmingCharacters(in: .whitespaces)
    guard flat.count > limit else { return flat }
    return "…" + String(flat.suffix(limit - 1))
  }

  /// The start of `text`, cut with an ellipsis.
  public static func head(_ text: String, limit: Int) -> String {
    let flat = text.replacingOccurrences(of: "\n", with: " ")
    guard flat.count > limit else { return flat }
    return String(flat.prefix(limit - 1)) + "…"
  }
}

/// Messages on the voice helper's stdout (ADR-0014). One JSON object per line.
public struct VoiceEvent: Codable, Equatable, Sendable {
  public var event: String
  public var v: Int?
  public var engine: String?
  public var locale: String?
  public var hotkey: String?
  public var handsFree: Bool?
  public var state: String?
  public var utterance: Int?
  public var text: String?
  public var speechMs: Int?
  public var finalMs: Int?
  public var code: String?
  public var detail: String?

  enum CodingKeys: String, CodingKey {
    case event, v, engine, locale, hotkey, state, utterance, text, code, detail
    case handsFree = "hands_free"
    case speechMs = "speech_ms"
    case finalMs = "final_ms"
  }

  public init(event: String) { self.event = event }

  public static func state(_ state: String) -> VoiceEvent {
    var message = VoiceEvent(event: "state")
    message.state = state
    return message
  }

  public static func error(_ code: String, _ detail: String) -> VoiceEvent {
    var message = VoiceEvent(event: "error")
    message.code = code
    message.detail = detail
    return message
  }

  /// The message as one line of JSON, with a trailing newline.
  public func line() -> Data {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    var data = (try? encoder.encode(self)) ?? Data("{\"event\":\"error\"}".utf8)
    data.append(0x0A)
    return data
  }
}

/// Messages on the voice helper's stdin (ADR-0014).
public struct VoiceCommand: Codable, Equatable, Sendable {
  public var cmd: String
  public var state: String?
  public var label: String?
  public var utterance: Int?
  public var `as`: String?

  public init(cmd: String) { self.cmd = cmd }

  /// Parses one line; nil for anything that is not a command object.
  public static func parse(_ line: String) -> VoiceCommand? {
    try? JSONDecoder().decode(VoiceCommand.self, from: Data(line.utf8))
  }
}

/// Voice helper protocol version (ADR-0014).
public let voiceProtocolVersion = 1
