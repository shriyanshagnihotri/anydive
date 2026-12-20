// `anydive-shim --setup --voice`: the optional third permission, Microphone (ADR-0014). Like
// --setup it shows the system prompt, opens the System Settings pane and waits; it never
// changes a setting itself.

import AVFoundation
import AppKit
import Darwin
import Foundation

enum VoiceSetup {
  static let settingsURL =
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"

  /// Returns the process exit code: 0 when Microphone access is granted.
  static func run(timeout: TimeInterval = 300) -> Int32 {
    let app = Setup.responsibleAppName().name
    let step = "[voice] Microphone"
    if fresh() == .granted {
      print("\(step) already granted.")
      return 0
    }
    print("\(step) needed to hear you while you hold the talk key, click the mic pill or")
    print("  use hands-free mode. The mic is open only then; audio never leaves this Mac.")
    if MicAccess.current == .notDetermined {
      let done = DispatchSemaphore(value: 0)
      AVCaptureDevice.requestAccess(for: .audio) { _ in done.signal() }
      done.wait()
      if fresh() == .granted {
        print("  granted.")
        return 0
      }
    }
    if let url = URL(string: settingsURL) { NSWorkspace.shared.open(url) }
    print("  System Settings is open at Privacy & Security, Microphone.")
    print("  Turn on \(app) there.")
    print("  Waiting for the grant...", terminator: "")
    fflush(Darwin.stdout)
    let deadline = Date().addingTimeInterval(timeout)
    while Date() < deadline {
      if fresh() == .granted {
        print(" granted.")
        return 0
      }
      Thread.sleep(forTimeInterval: 1)
    }
    print(" not granted after \(Int(timeout)) s.")
    return 1
  }

  /// Microphone state as a new helper process sees it (grants are not always visible to a
  /// running process).
  private static func fresh() -> MicAccess {
    guard let executable = Bundle.main.executableURL else { return MicAccess.current }
    let child = Process()
    child.executableURL = executable
    child.arguments = ["--permissions", "--voice"]
    let pipe = Pipe()
    child.standardOutput = pipe
    child.standardError = FileHandle.nullDevice
    guard (try? child.run()) != nil else { return MicAccess.current }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    child.waitUntilExit()
    let state = (try? JSONSerialization.jsonObject(with: data)) as? [String: String]
    return state?["microphone"].flatMap(MicAccess.init(rawValue:)) ?? MicAccess.current
  }
}
