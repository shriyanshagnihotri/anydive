// Microphone capture and the push-to-talk key for the voice helper (ADR-0014).
//
// The microphone is open only between start() and stop(): macOS shows its orange indicator for
// exactly that time. Audio stays in memory and is never written anywhere.

import AVFoundation
import CoreGraphics
import Foundation
import ShimKit

/// Microphone state as macOS reports it.
enum MicAccess: String {
  case granted, denied
  case notDetermined = "not_determined"

  static var current: MicAccess {
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: .granted
    case .notDetermined: .notDetermined
    default: .denied
    }
  }

  /// Shows the system prompt when the state is not determined. Calls back on the main queue.
  static func request(_ done: @escaping @Sendable (Bool) -> Void) {
    AVCaptureDevice.requestAccess(for: .audio) { granted in
      DispatchQueue.main.async { done(granted) }
    }
  }
}

/// Captures the default input device. `onBlock` runs on the audio thread with each buffer and
/// its level in dBFS.
final class Microphone: @unchecked Sendable {
  private let engine = AVAudioEngine()
  private(set) var running = false
  var onBlock: ((AVAudioPCMBuffer, Double) -> Void)?
  /// Development and test aid (`--input-file`): play this file at real-time pace instead of the
  /// microphone, then silence.
  var inputFile: URL?
  private var player: Thread?

  func start() throws {
    guard !running else { return }
    if let inputFile {
      try startFile(inputFile)
      return
    }
    let input = engine.inputNode
    let format = input.outputFormat(forBus: 0)
    guard format.sampleRate > 0, format.channelCount > 0 else {
      throw VoiceFailure("no_input", "no microphone input device")
    }
    // About 20 ms per block keeps the meter and the speech detector responsive.
    let frames = AVAudioFrameCount(format.sampleRate / 50)
    input.installTap(onBus: 0, bufferSize: frames, format: format) { [weak self] buffer, _ in
      guard let self, let channel = buffer.floatChannelData?[0] else { return }
      let level = rmsDecibels(
        UnsafeBufferPointer(start: channel, count: Int(buffer.frameLength)))
      self.onBlock?(buffer, level)
    }
    engine.prepare()
    do {
      try engine.start()
    } catch {
      input.removeTap(onBus: 0)
      throw VoiceFailure("no_input", "microphone could not start: \(error.localizedDescription)")
    }
    running = true
  }

  private func startFile(_ url: URL) throws {
    let file: AVAudioFile
    do {
      file = try AVAudioFile(forReading: url)
    } catch {
      throw VoiceFailure("no_input", "cannot read \(url.lastPathComponent)")
    }
    let format = file.processingFormat
    let frames = AVAudioFrameCount(format.sampleRate / 50)
    running = true
    let thread = Thread { [weak self] in
      var next = Date()
      while let self, self.running {
        guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames) else {
          return
        }
        if file.framePosition < file.length {
          try? file.read(into: buffer, frameCount: frames)
        }
        buffer.frameLength = frames  // zero-filled after the end: silence
        let channel = buffer.floatChannelData![0]
        self.onBlock?(buffer, rmsDecibels(UnsafeBufferPointer(start: channel, count: Int(frames))))
        next.addTimeInterval(Double(frames) / format.sampleRate)
        Thread.sleep(until: next)
      }
    }
    thread.name = "anydive.voice.file"
    player = thread
    thread.start()
  }

  func stop() {
    guard running else { return }
    if inputFile != nil {
      running = false
      player = nil
      return
    }
    engine.inputNode.removeTap(onBus: 0)
    engine.stop()
    running = false
  }
}

/// Watches the push-to-talk key with an active HID-level event tap and consumes its events, so
/// the executor's takeover tap and other apps never see them (speaking is not a takeover).
/// Authorised by Accessibility, which AnyDive needs anyway.
final class TalkKeyTap: @unchecked Sendable {
  let key: TalkKey
  private var tap: CFMachPort?
  /// Called on the main queue: true when the key went down, false when it went up.
  var onKey: ((Bool) -> Void)?

  init(key: TalkKey) { self.key = key }

  /// Installs the tap on the main run loop. False when Accessibility is missing.
  func start() -> Bool {
    if tap != nil { return true }
    let mask = CGEventMask(1) << CGEventType.flagsChanged.rawValue
    let info = Unmanaged.passUnretained(self).toOpaque()
    guard
      let tap = CGEvent.tapCreate(
        tap: .cghidEventTap, place: .headInsertEventTap, options: .defaultTap,
        eventsOfInterest: mask, callback: talkKeyCallback, userInfo: info)
    else { return false }
    CFRunLoopAddSource(
      CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(nil, tap, 0), .commonModes)
    CGEvent.tapEnable(tap: tap, enable: true)
    self.tap = tap
    return true
  }

  /// Returns true when the event is the talk key and must be consumed.
  fileprivate func handle(type: CGEventType, event: CGEvent) -> Bool {
    if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
      if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
      return false
    }
    guard type == .flagsChanged,
      event.getIntegerValueField(.eventSourceUserData) != syntheticEventTag,
      let down = key.isDown(
        keyCode: event.getIntegerValueField(.keyboardEventKeycode), flags: event.flags.rawValue)
    else { return false }
    DispatchQueue.main.async { [weak self] in self?.onKey?(down) }
    return true
  }
}

private func talkKeyCallback(
  proxy: CGEventTapProxy, type: CGEventType, event: CGEvent, userInfo: UnsafeMutableRawPointer?
) -> Unmanaged<CGEvent>? {
  if let userInfo,
    Unmanaged<TalkKeyTap>.fromOpaque(userInfo).takeUnretainedValue().handle(
      type: type, event: event)
  {
    return nil
  }
  return Unmanaged.passUnretained(event)
}
