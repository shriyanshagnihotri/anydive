import Foundation
import Testing

@testable import ShimKit

/// 20 ms blocks of 16 kHz synthetic audio: a tone at `amplitude` plus deterministic noise.
private func block(amplitude: Float, noise: Float = 0.001, seed: inout UInt64) -> [Float] {
  (0..<320).map { index in
    seed = seed &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
    let random = Float(Int64(bitPattern: seed >> 11) % 2000) / 1000 - 1
    return amplitude * sin(Float(index) * 2 * .pi * 220 / 16000) + noise * random
  }
}

/// Runs the detector over a script of (amplitude, milliseconds) and returns edges with times.
private func detect(_ script: [(Float, Int)], detector: inout SpeechDetector) -> [(
  SpeechEdge, Int
)] {
  var seed: UInt64 = 42
  var edges: [(SpeechEdge, Int)] = []
  var now = 0
  for (amplitude, duration) in script {
    for _ in 0..<(duration / 20) {
      let level = rmsDecibels(block(amplitude: amplitude, seed: &seed))
      now += 20
      if let edge = detector.process(level: level, durationMs: 20) { edges.append((edge, now)) }
    }
  }
  return edges
}

@Test func rmsOfSilenceAndFullScaleTone() {
  #expect(rmsDecibels([Float](repeating: 0, count: 100)) == -100)
  #expect(rmsDecibels([]) == -100)
  let tone = (0..<1600).map { Float(sin(Double($0) * 2 * .pi / 16)) }
  #expect(abs(rmsDecibels(tone) - -3.01) < 0.1)
}

@Test func detectorFindsOneUtteranceBetweenSilences() {
  var detector = SpeechDetector()
  let edges = detect([(0, 600), (0.2, 1500), (0, 1200)], detector: &detector)
  #expect(edges.map(\.0) == [.started, .ended])
  // Starts within the attack time of speech onset, ends one hangover after it stops.
  #expect(edges[0].1 >= 600 && edges[0].1 <= 700)
  #expect(edges[1].1 >= 2100 + 780 && edges[1].1 <= 2100 + 860)
}

@Test func shortPausesDoNotSplitAnUtterance() {
  var detector = SpeechDetector()
  let edges = detect(
    [(0, 400), (0.2, 600), (0, 300), (0.2, 600), (0, 1000)], detector: &detector)
  #expect(edges.map(\.0) == [.started, .ended])
}

@Test func steadyBackgroundNoiseIsNotSpeech() {
  var detector = SpeechDetector()
  // A fan, already running when the mic opens: constant noise well above digital silence.
  let edges = detect([(0.01, 4000)], detector: &detector)
  #expect(edges.isEmpty)
}

@Test func clicksShorterThanTheAttackAreIgnored() {
  var detector = SpeechDetector()
  let edges = detect([(0, 400), (0.5, 40), (0, 400)], detector: &detector)
  #expect(edges.isEmpty)
}

@Test func resetKeepsTheNoiseFloor() {
  var detector = SpeechDetector()
  _ = detect([(0, 600), (0.2, 400)], detector: &detector)
  #expect(detector.inSpeech)
  let floor = detector.noiseFloor
  detector.reset()
  #expect(!detector.inSpeech)
  #expect(detector.noiseFloor == floor)
}

@Test func levelMeterRisesFastAndFallsSlowly() {
  var meter = LevelMeter()
  let up = meter.update(level: -10)
  #expect(up > 0.5)
  let down = meter.update(level: -90)
  #expect(down > 0.4 && down < up)
  let bars = LevelMeter.bars(value: 0.6)
  #expect(bars.count == 5)
  #expect(bars[2] >= bars[0] && bars[2] >= bars[4])
  #expect(LevelMeter.bars(value: 0).allSatisfy { $0 == 0.15 })
}

@Test func talkKeyMatchesOnlyItsOwnSide() {
  let key = TalkKey.rightOption
  #expect(key.isDown(keyCode: 61, flags: 0x80040) == true)
  #expect(key.isDown(keyCode: 61, flags: 0x100) == false)
  #expect(key.isDown(keyCode: 58, flags: 0x80020) == nil)  // left Option
  #expect(TalkKey(rawValue: "right_command") == .rightCommand)
  #expect(TalkKey(rawValue: "space") == nil)
}

@Test func holdThenReleaseEndsTheUtterance() {
  var gesture = TalkKeyGesture()
  #expect(gesture.keyDown(atMs: 0) == .begin)
  #expect(gesture.keyDown(atMs: 30) == nil)  // repeat
  #expect(gesture.keyUp(atMs: 900) == .end)
}

@Test func tapCancelsAndDoubleTapTogglesHandsFree() {
  var gesture = TalkKeyGesture()
  #expect(gesture.keyDown(atMs: 0) == .begin)
  #expect(gesture.keyUp(atMs: 100) == .cancel)
  #expect(gesture.keyDown(atMs: 300) == .toggleHandsFree)
  #expect(gesture.keyUp(atMs: 380) == nil)
  // A slow second tap is a fresh press.
  #expect(gesture.keyDown(atMs: 2000) == .begin)
  #expect(gesture.keyUp(atMs: 2100) == .cancel)
  #expect(gesture.keyDown(atMs: 3000) == .begin)
}

@Test func pillLinesFollowTheState() {
  var pill = PillModel(key: .rightOption)
  #expect(pill.line == "Hold right ⌥ to talk")
  #expect(pill.caption == "AnyDive voice")
  pill.running = true
  pill.runLabel = "Open TextEdit"
  #expect(pill.line == "Hold right ⌥ to correct")
  #expect(pill.caption == "Running: Open TextEdit")
  pill.phase = .listening
  #expect(pill.line == "Listening…")
  pill.text = String(repeating: "word ", count: 30) + "end"
  #expect(pill.line.hasPrefix("…") && pill.line.hasSuffix("end") && pill.line.count == 56)
  pill.phase = .sent
  pill.sentAsRevision = true
  #expect(pill.caption == "Revision sent")
}

@Test func eventsEncodeAsSnakeCaseLines() throws {
  var final = VoiceEvent(event: "final")
  final.utterance = 3
  final.text = "open Safari"
  final.speechMs = 1200
  final.finalMs = 85
  let line = String(decoding: final.line(), as: UTF8.self)
  #expect(line.hasSuffix("\n"))
  #expect(
    line
      == "{\"event\":\"final\",\"final_ms\":85,\"speech_ms\":1200,\"text\":\"open Safari\",\"utterance\":3}\n"
  )
  let error = String(decoding: VoiceEvent.error("mic_denied", "x").line(), as: UTF8.self)
  #expect(error.contains("\"code\":\"mic_denied\""))
}

@Test func commandsParse() {
  let run = VoiceCommand.parse("{\"cmd\":\"run\",\"state\":\"running\",\"label\":\"Open\"}")
  #expect(run?.cmd == "run" && run?.state == "running" && run?.label == "Open")
  let sent = VoiceCommand.parse("{\"cmd\":\"sent\",\"utterance\":2,\"as\":\"revision\"}")
  #expect(sent?.as == "revision" && sent?.utterance == 2)
  #expect(VoiceCommand.parse("not json") == nil)
  #expect(VoiceCommand.parse("{}") == nil)
}
