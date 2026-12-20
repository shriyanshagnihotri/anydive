// On-device speech-to-text for one utterance with SpeechAnalyzer's SpeechTranscriber (ADR-0014).
// Needs macOS 26. Needs no Speech Recognition permission and sends no audio off the machine.

import AVFoundation
import Foundation
import Speech

/// Engine-wide setup: picks the locale, installs its model if needed and learns the audio format.
@available(macOS 26.0, *)
struct SpeechEngine: Sendable {
  let locale: Locale
  let format: AVAudioFormat

  /// Prepares the engine for `requested` (a BCP 47 tag) or the system locale.
  static func prepare(requested: String?) async throws -> SpeechEngine {
    let wanted = requested.map { Locale(identifier: $0) } ?? Locale.current
    guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: wanted) else {
      throw VoiceFailure("unsupported", "no on-device speech model for \(wanted.identifier)")
    }
    let probe = SpeechTranscriber(locale: locale, preset: .progressiveTranscription)
    do {
      if let request = try await AssetInventory.assetInstallationRequest(supporting: [probe]) {
        try await request.downloadAndInstall()
      }
    } catch {
      throw VoiceFailure("assets", "speech model for \(locale.identifier) could not be installed")
    }
    guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [probe])
    else { throw VoiceFailure("engine", "no audio format for the speech model") }
    return SpeechEngine(locale: locale, format: format)
  }
}

/// One utterance: feed microphone buffers, read partial text, then finish for the final text.
@available(macOS 26.0, *)
final class SpeechSession: @unchecked Sendable {
  private let analyzer: SpeechAnalyzer
  private let input: AsyncStream<AnalyzerInput>.Continuation
  private let format: AVAudioFormat
  private let lock = NSLock()
  private var converter: AVAudioConverter?
  private var finals = ""
  private var volatile = ""
  private var reader: Task<Void, Never>?
  private var starter: Task<Void, Never>?

  /// `onPartial` gets the whole text so far, from any thread.
  init(engine: SpeechEngine, onPartial: @escaping @Sendable (String) -> Void) {
    let transcriber = SpeechTranscriber(locale: engine.locale, preset: .progressiveTranscription)
    analyzer = SpeechAnalyzer(modules: [transcriber])
    format = engine.format
    let (stream, continuation) = AsyncStream<AnalyzerInput>.makeStream()
    input = continuation
    reader = Task { [weak self] in
      do {
        for try await result in transcriber.results {
          guard let self else { return }
          onPartial(self.add(String(result.text.characters), final: result.isFinal))
        }
      } catch {
        // The analyzer was cancelled or failed; finish() returns what was heard.
      }
    }
    starter = Task { [analyzer] in try? await analyzer.start(inputSequence: stream) }
  }

  private func add(_ text: String, final: Bool) -> String {
    lock.lock()
    defer { lock.unlock() }
    if final {
      finals += text
      volatile = ""
    } else {
      volatile = text
    }
    return finals + volatile
  }

  /// Converts a microphone buffer to the model's format and queues it. Any thread.
  func feed(_ buffer: AVAudioPCMBuffer) {
    lock.lock()
    if converter == nil || converter?.inputFormat != buffer.format {
      converter = AVAudioConverter(from: buffer.format, to: format)
    }
    let converter = self.converter
    lock.unlock()
    guard let converter else { return }
    let ratio = format.sampleRate / buffer.format.sampleRate
    let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 64
    guard let out = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: capacity) else { return }
    var consumed = false
    var error: NSError?
    converter.convert(to: out, error: &error) { _, status in
      if consumed {
        status.pointee = .noDataNow
        return nil
      }
      consumed = true
      status.pointee = .haveData
      return buffer
    }
    if error == nil, out.frameLength > 0 { input.yield(AnalyzerInput(buffer: out)) }
  }

  /// Ends the input and waits for the final text.
  func finish() async -> String {
    input.finish()
    await starter?.value
    try? await analyzer.finalizeAndFinishThroughEndOfInput()
    await reader?.value
    return text()
  }

  private func text() -> String {
    lock.withLock { finals + volatile }.trimmingCharacters(in: .whitespacesAndNewlines)
  }

  /// Drops the utterance.
  func cancel() {
    input.finish()
    reader?.cancel()
    Task { [analyzer] in await analyzer.cancelAndFinishNow() }
  }
}

/// A failure reported to the brain as an `error` message.
struct VoiceFailure: Error {
  let code: String
  let detail: String
  init(_ code: String, _ detail: String) {
    self.code = code
    self.detail = detail
  }
}
