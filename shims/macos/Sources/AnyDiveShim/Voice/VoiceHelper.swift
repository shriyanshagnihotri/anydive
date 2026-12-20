// `anydive-shim --voice` (ADR-0014): the mic pill, push-to-talk, hands-free and on-device
// speech-to-text. Speaks newline-delimited JSON with the brain on stdin and stdout. Exits when
// stdin closes, so the microphone can never outlive the brain.

import AVFoundation
import AppKit
import Foundation
import ShimKit

/// How the current listening started, which decides how it ends.
private enum ListenMode {
  case off
  /// Holding the talk key; ends on release.
  case hold
  /// Clicked the pill; ends after silence or a second click.
  case click
  /// Mic stays open; the speech detector cuts utterances.
  case handsFree
}

/// Options from the command line.
struct VoiceOptions {
  var key: TalkKey = .rightOption
  var handsFree = false
  var locale: String?
  var inputFile: URL?
  /// The summon prompt's key combination; nil turns the prompt off (`--summon-key off`).
  var summonKey: SummonKey? = .standard

  init(arguments: [String]) {
    func value(_ flag: String) -> String? {
      guard let index = arguments.firstIndex(of: flag), index + 1 < arguments.count else {
        return nil
      }
      return arguments[index + 1]
    }
    if let name = value("--hotkey"), let key = TalkKey(rawValue: name) { self.key = key }
    handsFree = arguments.contains("--hands-free")
    locale = value("--locale")
    inputFile = value("--input-file").map { URL(fileURLWithPath: $0) }
    if let name = value("--summon-key") {
      summonKey = name == "off" ? nil : SummonKey(parsing: name)
    }
  }
}

/// Entry point for `--voice`. Never returns.
enum VoiceMain {
  static func run(arguments: [String]) -> Never {
    let out = FileHandle.standardOutput
    let send: @Sendable (VoiceEvent) -> Void = { event in
      do { try out.write(contentsOf: event.line()) } catch { exit(0) }
    }
    if let index = arguments.firstIndex(of: "--hotkey"),
      index + 1 >= arguments.count || TalkKey(rawValue: arguments[index + 1]) == nil
    {
      send(
        .error(
          "hotkey_unavailable",
          "unknown --hotkey; use one of right_option, "
            + "right_command, right_control, right_shift"))
      exit(2)
    }
    if let index = arguments.firstIndex(of: "--summon-key"),
      index + 1 >= arguments.count
        || (arguments[index + 1] != "off" && SummonKey(parsing: arguments[index + 1]) == nil)
    {
      send(
        .error(
          "hotkey_unavailable",
          "unknown --summon-key; use modifiers and a key, for example option+space or "
            + "control+shift+k, or off"))
      exit(2)
    }
    guard #available(macOS 26.0, *) else {
      send(.error("unsupported", "voice needs macOS 26 or later (SpeechAnalyzer)"))
      exit(2)
    }
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let options = VoiceOptions(arguments: arguments)
    MainActor.assumeIsolated {
      let helper = VoiceHelper(options: options, send: send)
      VoiceHelper.current = helper
      helper.start()
    }
    let reader = Thread {
      while let line = readLine(strippingNewline: true) {
        guard let command = VoiceCommand.parse(line) else { continue }
        DispatchQueue.main.async {
          MainActor.assumeIsolated { VoiceHelper.current?.handle(command) }
        }
      }
      exit(0)
    }
    reader.name = "anydive.voice.stdin"
    reader.start()
    app.run()
    exit(0)
  }
}

/// Owns the pill, the microphone, the talk key and the speech sessions. Main thread only.
@available(macOS 26.0, *)
@MainActor
final class VoiceHelper {
  static var current: VoiceHelper?

  private let options: VoiceOptions
  private let send: @Sendable (VoiceEvent) -> Void
  private let pill = VoicePill()
  private let mic = Microphone()
  private let keyTap: TalkKeyTap
  private let summonTap: SummonKeyTap?
  private let prompt = SummonPrompt()
  private var engine: SpeechEngine?
  private var model: PillModel
  private var meter = LevelMeter()
  private var level = 0.0
  private var gesture = TalkKeyGesture()
  private var detector = SpeechDetector()
  private var mode = ListenMode.off
  private var session: SpeechSession?
  private var utterance = 0
  private var speechStartedAt: Date?
  private var listenStartedAt = Date()
  private var preroll: [AVAudioPCMBuffer] = []
  private var idleTimer: Timer?
  /// Digital silence so far: macOS feeds zeros when it blocks the microphone.
  private var silentMs = 0.0
  private var reportedSilence = false

  /// How long a click waits for speech, and the longest single utterance.
  private let clickPatience: TimeInterval = 8
  private let maxUtterance: TimeInterval = 30

  init(options: VoiceOptions, send: @escaping @Sendable (VoiceEvent) -> Void) {
    self.options = options
    self.send = send
    keyTap = TalkKeyTap(key: options.key)
    summonTap = options.summonKey.map { SummonKeyTap(key: $0, ignoring: options.key.deviceMask) }
    mic.inputFile = options.inputFile
    model = PillModel(key: options.key)
  }

  func start() {
    pill.onClick = { [weak self] in self?.clicked() }
    pill.show()
    render()
    keyTap.onKey = { [weak self] down in self?.talkKey(down: down) }
    if !keyTap.start() {
      send(
        .error(
          "hotkey_unavailable",
          "no Accessibility permission: hold-to-talk is off, "
            + "click the pill instead"))
    }
    startSummon()
    mic.onBlock = { [weak self] buffer, level in
      DispatchQueue.main.async { MainActor.assumeIsolated { self?.block(buffer, level: level) } }
    }
    Task {
      do {
        let engine = try await SpeechEngine.prepare(requested: options.locale)
        self.engine = engine
        var ready = VoiceEvent(event: "ready")
        ready.v = voiceProtocolVersion
        ready.engine = "speech_transcriber"
        ready.locale = engine.locale.identifier(.bcp47)
        ready.hotkey = options.key.rawValue
        ready.handsFree = options.handsFree
        send(ready)
        if options.handsFree { setHandsFree(true) }
      } catch let failure as VoiceFailure {
        unavailable(failure)
      } catch {
        unavailable(VoiceFailure("engine", error.localizedDescription))
      }
    }
  }

  // MARK: commands from the brain

  func handle(_ command: VoiceCommand) {
    switch command.cmd {
    case "run":
      model.running = command.state == "running"
      model.runLabel = command.label ?? ""
    case "sent":
      model.phase = .sent
      model.sentAsRevision = command.as == "revision"
      settleLater()
    case "summon":
      summon()
      return
    case "quit":
      mic.stop()
      exit(0)
    default:
      return
    }
    render()
  }

  // MARK: summon prompt

  private func startSummon() {
    prompt.onSend = { [weak self] text in self?.typed(text) }
    guard let summonTap else { return }
    summonTap.onSummon = { [weak self] in
      MainActor.assumeIsolated { self?.summon() }
    }
    if !summonTap.start() {
      send(.error("hotkey_unavailable", "no Accessibility permission: the summon key is off"))
    }
  }

  /// Opens the prompt, or closes it when it is already open.
  private func summon() {
    if prompt.isShown {
      prompt.dismiss()
    } else {
      prompt.show(running: model.running)
    }
  }

  /// Sends typed text like a final utterance, as `typed` (the brain sends it with source text).
  private func typed(_ text: String) {
    utterance += 1
    var event = VoiceEvent(event: "typed")
    event.utterance = utterance
    event.text = text
    send(event)
    model.text = text
    model.phase = .sent
    model.sentAsRevision = model.running
    settleLater(after: 4)
    render()
  }

  // MARK: user input

  private func talkKey(down: Bool) {
    let now = Date().timeIntervalSince1970 * 1000
    guard let action = down ? gesture.keyDown(atMs: now) : gesture.keyUp(atMs: now) else {
      return
    }
    switch action {
    case .toggleHandsFree:
      setHandsFree(mode != .handsFree)
    case .begin where mode == .off:
      listen(.hold)
    case .end where mode == .hold:
      endUtterance()
    case .cancel where mode == .hold:
      stopListening()
    default:
      break
    }
  }

  private func clicked() {
    switch mode {
    case .off: listen(.click)
    case .click: endUtterance()
    case .handsFree: setHandsFree(false)
    case .hold: break
    }
  }

  private func setHandsFree(_ on: Bool) {
    if on {
      if mode != .off { stopListening() }
      listen(.handsFree)
    } else if mode == .handsFree {
      if session != nil { endUtterance() } else { stopListening() }
    }
  }

  // MARK: listening

  private func listen(_ how: ListenMode) {
    guard engine != nil else { return }
    switch MicAccess.current {
    case .granted: break
    case .notDetermined:
      MicAccess.request { [weak self] granted in
        MainActor.assumeIsolated {
          if granted { self?.listen(how) } else { self?.micDenied() }
        }
      }
      return
    case .denied:
      micDenied()
      return
    }
    do {
      try mic.start()
    } catch let failure as VoiceFailure {
      send(.error(failure.code, failure.detail))
      return
    } catch {
      return
    }
    mode = how
    model.handsFree = how == .handsFree
    detector.reset()
    preroll = []
    listenStartedAt = Date()
    if how != .handsFree { beginUtterance() }
    model.phase = .listening
    model.text = ""
    idleTimer?.invalidate()
    send(.state("listening"))
    render()
  }

  private func beginUtterance() {
    guard let engine, session == nil else { return }
    utterance += 1
    let number = utterance
    speechStartedAt = Date()
    let send = self.send
    let speech = SpeechSession(engine: engine) { [weak self] text in
      var partial = VoiceEvent(event: "partial")
      partial.utterance = number
      partial.text = text
      send(partial)
      DispatchQueue.main.async {
        MainActor.assumeIsolated {
          guard let self, self.utterance == number, self.model.phase != .sent else { return }
          self.model.text = text
          self.render()
        }
      }
    }
    for buffer in preroll { speech.feed(buffer) }
    preroll = []
    session = speech
  }

  private func block(_ buffer: AVAudioPCMBuffer, level dB: Double) {
    guard mode != .off else { return }
    level = meter.update(level: dB)
    let ms = Double(buffer.frameLength) / buffer.format.sampleRate * 1000
    let edge = detector.process(level: dB, durationMs: ms)
    silentMs = dB <= -99 ? silentMs + ms : 0
    if silentMs >= 1500, !reportedSilence, options.inputFile == nil {
      reportedSilence = true
      send(
        .error(
          "no_input",
          "the microphone delivers only silence: check the input device, that the lid is "
            + "open, and Microphone access for the app that started AnyDive"))
    }
    if let session {
      session.feed(buffer)
    } else {
      preroll.append(buffer)  // the 300 ms before speech starts
      if preroll.count > 15 { preroll.removeFirst(preroll.count - 15) }
    }
    switch (mode, edge) {
    case (.handsFree, .started): beginUtterance()
    case (.handsFree, .ended), (.click, .ended): endUtterance()
    default: break
    }
    let listened = Date().timeIntervalSince(listenStartedAt)
    if mode == .click, !detector.inSpeech, model.text.isEmpty, listened > clickPatience {
      stopListening()
    } else if let started = speechStartedAt, session != nil,
      Date().timeIntervalSince(started) > maxUtterance
    {
      endUtterance()
    }
    render()
  }

  /// Ends the current utterance and sends its final text. Hands-free keeps listening.
  private func endUtterance() {
    guard let speech = session else {
      if mode != .handsFree { stopListening() }
      return
    }
    session = nil
    let number = utterance
    let spokeFor = Date().timeIntervalSince(speechStartedAt ?? Date())
    let endedAt = Date()
    if mode != .handsFree {
      mic.stop()
      mode = .off
    }
    model.phase = .transcribing
    send(.state("transcribing"))
    render()
    Task {
      let text = await speech.finish()
      var final = VoiceEvent(event: "final")
      final.utterance = number
      final.text = text
      final.speechMs = Int(spokeFor * 1000)
      final.finalMs = Int(Date().timeIntervalSince(endedAt) * 1000)
      send(final)
      model.text = text
      if text.isEmpty {
        model.phase = mode == .handsFree ? .listening : .idle
        if mode == .off { send(.state("idle")) }
      } else {
        // Shown until the brain answers `sent`; dropped text (filler) settles on its own.
        settleLater(after: 4)
      }
      render()
    }
  }

  private func stopListening() {
    session?.cancel()
    session = nil
    mic.stop()
    mode = .off
    model.handsFree = false
    model.phase = .idle
    model.text = ""
    level = 0
    send(.state("idle"))
    render()
  }

  /// Returns the pill to its resting state after showing a result.
  private func settleLater(after seconds: TimeInterval = 2.5) {
    idleTimer?.invalidate()
    idleTimer = Timer.scheduledTimer(withTimeInterval: seconds, repeats: false) { [weak self] _ in
      MainActor.assumeIsolated {
        guard let self else { return }
        self.model.phase = self.mode == .off ? .idle : .listening
        self.model.text = ""
        if self.mode == .off { self.send(.state("idle")) }
        self.render()
      }
    }
  }

  private func micDenied() {
    send(.error("mic_denied", "Microphone access is off for the app that started AnyDive"))
    model.phase = .unavailable
    model.text = "Microphone access is off (System Settings, Privacy)"
    render()
  }

  private func unavailable(_ failure: VoiceFailure) {
    send(.error(failure.code, failure.detail))
    model.phase = .unavailable
    model.text = failure.detail
    render()
  }

  private func render() {
    pill.render(model, level: mode == .off ? 0 : level)
  }
}
