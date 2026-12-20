// `anydive-shim --setup`: walks the two permissions AnyDive needs (Accessibility, then Screen
// Recording). For each missing one it shows the system prompt, opens the exact System Settings
// pane and waits until it is granted. It never changes a setting itself (TCC is never bypassed).

import AppKit
import Darwin
import Foundation
import ShimKit

enum Setup {
  /// Runs the guided setup. Returns the process exit code: 0 when both permissions are granted.
  static func run(timeout: TimeInterval = 300) -> Int32 {
    let app = responsibleAppName()
    print("AnyDive needs two macOS permissions: Accessibility and Screen Recording.")
    print("macOS grants them to the app that started this helper: \(app.name)")
    if let path = app.path { print("  (\(path))") }
    print("Input Monitoring is not needed.\n")

    var restart = false
    for (index, permission) in SetupPermission.allCases.enumerated() {
      let step = "\(index + 1)/\(SetupPermission.allCases.count) \(permission.title)"
      if permission.granted(in: freshState()) {
        print("[\(step)] already granted.")
        continue
      }
      print("[\(step)] needed to \(permission.purpose).")
      request(permission)
      if let url = URL(string: permission.settingsURL) { NSWorkspace.shared.open(url) }
      print("  System Settings is open at Privacy & Security, \(permission.title).")
      print("  Turn on \(app.name) there (use + to add it if it is not listed).")
      print("  Waiting for the grant...", terminator: "")
      fflush(Darwin.stdout)
      if waitForGrant(permission, timeout: timeout) {
        print(" granted.")
        if permission == .screenRecording { restart = true }
      } else {
        print(" not granted after \(Int(timeout)) s.")
        print("Run anydive-shim --setup again once it is on.")
        return 1
      }
    }
    if restart {
      print("\nQuit and reopen \(app.name) before running AnyDive:")
      print("macOS applies Screen Recording to an app only after it restarts.")
    }
    print("\nAll set: Accessibility and Screen Recording are granted for \(app.name).")
    return 0
  }

  /// Shows the system prompt for one permission. macOS shows each prompt at most once.
  private static func request(_ permission: SetupPermission) {
    switch permission {
    case .accessibility:
      let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
      _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
    case .screenRecording:
      _ = CGRequestScreenCaptureAccess()
    }
  }

  /// Polls until granted. A grant made in System Settings is not always visible to a running
  /// process, so each poll asks a fresh child process (attributed to the same app).
  private static func waitForGrant(_ permission: SetupPermission, timeout: TimeInterval) -> Bool {
    let deadline = Date().addingTimeInterval(timeout)
    while Date() < deadline {
      if permission.granted(in: freshState()) { return true }
      Thread.sleep(forTimeInterval: 1)
    }
    return false
  }

  /// Permission state as seen by a new helper process, falling back to this process.
  static func freshState() -> Permissions {
    guard let executable = Bundle.main.executableURL else { return PermissionCheck.current() }
    let child = Process()
    child.executableURL = executable
    child.arguments = ["--permissions"]
    let pipe = Pipe()
    child.standardOutput = pipe
    child.standardError = FileHandle.nullDevice
    do {
      try child.run()
    } catch {
      return PermissionCheck.current()
    }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    child.waitUntilExit()
    return (try? JSONDecoder().decode(Permissions.self, from: data)) ?? PermissionCheck.current()
  }

  /// Name and path of the app macOS attributes this process's requests to.
  static func responsibleAppName() -> (name: String, path: String?) {
    guard let path = responsibleApp(ancestors: ancestorPaths()) else {
      return ("the terminal or app that started anydive-shim", nil)
    }
    let name = FileManager.default.displayName(atPath: path)
    return (name.hasSuffix(".app") ? String(name.dropLast(4)) : name, path)
  }

  /// Executable paths of this process and its ancestors, up to but not including launchd.
  private static func ancestorPaths() -> [String] {
    var paths: [String] = []
    var pid = getpid()
    while pid > 1, paths.count < 64 {
      var buffer = [CChar](repeating: 0, count: Int(MAXPATHLEN) * 4)
      if proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 {
        paths.append(String(cString: buffer))
      }
      guard let parent = parentPID(of: pid), parent != pid else { break }
      pid = parent
    }
    return paths
  }

  private static func parentPID(of pid: pid_t) -> pid_t? {
    var info = kinfo_proc()
    var size = MemoryLayout<kinfo_proc>.stride
    var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
    guard sysctl(&mib, UInt32(mib.count), &info, &size, nil, 0) == 0, size > 0 else {
      return nil
    }
    return info.kp_eproc.e_ppid
  }
}
