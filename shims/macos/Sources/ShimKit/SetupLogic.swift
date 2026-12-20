// Pure helpers for `anydive-shim --setup`: which app macOS will attribute permissions to, and
// the System Settings panes to open.

import Foundation

/// The two permissions AnyDive needs, in the order --setup walks them.
public enum SetupPermission: String, CaseIterable, Sendable {
  case accessibility
  case screenRecording

  /// Name as shown in System Settings, Privacy & Security.
  public var title: String {
    switch self {
    case .accessibility: "Accessibility"
    case .screenRecording: "Screen & System Audio Recording"
    }
  }

  /// URL that opens the exact System Settings pane.
  public var settingsURL: String {
    switch self {
    case .accessibility:
      "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
    case .screenRecording:
      "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
    }
  }

  /// What AnyDive uses it for.
  public var purpose: String {
    switch self {
    case .accessibility:
      "post mouse and keyboard input, read the accessibility tree, and watch for your input "
        + "(takeover and the stop key)"
    case .screenRecording: "see the screen (frames and still readback)"
    }
  }

  /// Whether `state` has this permission.
  public func granted(in state: Permissions) -> Bool {
    switch self {
    case .accessibility: state.accessibility
    case .screenRecording: state.screenRecording
    }
  }
}

/// The outermost `.app` bundle in an executable path, for example
/// `/Applications/Foo.app/Contents/Frameworks/Foo Helper.app/Contents/MacOS/Foo Helper` gives
/// `/Applications/Foo.app`. Nil when the path is not inside an app bundle.
public func appBundle(fromExecutablePath path: String) -> String? {
  guard let range = path.range(of: ".app/") else { return nil }
  return String(path[..<range.lowerBound]) + ".app"
}

/// The app macOS attributes a helper's permission requests to: the app bundle closest to launchd
/// among the process's ancestors. `ancestors` are executable paths from the helper itself up to
/// (not including) launchd.
public func responsibleApp(ancestors: [String]) -> String? {
  ancestors.reversed().lazy.compactMap(appBundle(fromExecutablePath:)).first
}
