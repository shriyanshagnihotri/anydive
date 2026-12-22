// Wires C-5 methods to their implementations (ADR-0006).

import AppKit
import Foundation
import Proto
import ShimKit

/// The helper: one RPC server and the subsystems behind it.
final class Shim: @unchecked Sendable {
  let server: RPCServer
  let capture: Capture
  let input = Input()
  let tap = EventTap()
  let inspector: Inspector
  /// Touched only on the main thread.
  let overlay = Overlay()
  private let inspectQueue = DispatchQueue(label: "anydive.inspect")
  private var takeoverThrottle = TakeoverThrottle()
  private let safety = DispatchQueue(label: "anydive.safety")
  private let inputQueue = DispatchQueue(label: "anydive.input")
  private let control = DispatchQueue(label: "anydive.control")
  private let captureQueue = DispatchQueue(label: "anydive.capture")
  private let windowQueue = DispatchQueue(label: "anydive.window")
  let windows = WindowWatch()

  init(writer: LineWriter) {
    let server = RPCServer(writer: writer)
    self.server = server
    capture = Capture(
      onFrame: { server.notify("frame", $0, body: $1) },
      onError: { server.notify("capture_error", $0) })
    server.register("describe", queue: control) { (_: Empty, _) in Shim.describe() }
    server.register("capture.start", queue: captureQueue) {
      [capture] (params: CaptureStartParams, _) in
      try capture.start(params)
    }
    server.register("capture.stop", queue: captureQueue) { [capture] (_: Empty, _) -> Empty in
      capture.stop()
      return Empty()
    }
    inspector = Inspector(capture: capture)
    server.register("inspect", queue: inspectQueue) { [inspector] (params: InspectParams, _) in
      try inspector.inspect(params)
    }
    server.register("input.do", queue: inputQueue) { [input] (params: InputParams, id) in
      // Never type or click into the lock screen: text could land in its password field.
      if Shim.screenLocked() { throw ShimError.target("the screen is locked") }
      return try input.perform(params, request: id)
    }
    server.register("cancel", queue: control) { [input] (params: CancelParams, _) -> Empty in
      input.abort(request: .int(params.request), reason: .target("cancelled"))
      return Empty()
    }
    server.register("release_all", queue: control) { [input] (params: ReleaseAllParams, _) in
      ReleaseAllResult(released: input.releaseAll(extra: params.keys ?? []))
    }
    server.register("window", queue: windowQueue) { [windows] (_: Empty, _) -> WindowResult in
      guard let front = windows.current() else { throw ShimError.target("no app is in front") }
      return front
    }
    server.register("window.activate", queue: windowQueue) {
      [windows] (params: ActivateParams, _) -> Empty in
      try windows.activate(pid: params.pid)
      return Empty()
    }
    server.register("overlay.update", queue: .main) { [overlay] (params: OverlayParams, _) in
      try overlay.update(params)
      return Empty()
    }
    overlay.windowSource = { [windows, windowQueue] done in
      windowQueue.async {
        let front = windows.current()
        DispatchQueue.main.async { done(front) }
      }
    }
    // Off the main thread, like every write: see RPCServer.outbox.
    overlay.onDecision = { [control] decision in
      control.async { server.notify("approval", decision) }
    }
    overlay.onCardVisible = { [tap] visible in tap.setSuspended(visible) }
    tap.onCardKey = { [overlay] decision in overlay.answerCard(decision) }
    input.onPointer = { [overlay] x, y in
      DispatchQueue.main.async { overlay.addTrailPoint(x: x, y: y) }
    }
    tap.onHuman = { [weak self] kind in self?.humanInput(kind) }
    tap.onStopKey = { [weak self] in self?.stopKeyPressed() }
  }

  /// Installs the event tap, retrying every two seconds until Accessibility is granted.
  func startTap() {
    if tap.start() { return }
    log("warn", "event tap unavailable: grant Accessibility; retrying")
    DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.startTap() }
  }

  /// Human input: abort and release at once, then report (C-1 rule 5, at most one per second).
  private func humanInput(_ kind: EventTap.TakeoverKindName) {
    input.abort(request: nil, reason: .takeover("human input"))
    safety.async { [self] in
      guard takeoverThrottle.shouldReport(atNs: DispatchTime.now().uptimeNanoseconds) else {
        return
      }
      _ = input.releaseAll(reason: .takeover("human input"))
      server.notify("takeover", TakeoverNotice(kind: kind == .mouse ? .mouse : .keyboard))
    }
  }

  private func stopKeyPressed() {
    safety.async { [self] in
      _ = input.releaseAll(reason: .takeover("stop key"))
      server.notify("stop_key", Empty())
    }
  }

  /// True while the login window is in front (screen locked or fast user switching).
  static func screenLocked() -> Bool {
    if let session = CGSessionCopyCurrentDictionary() as? [String: Any],
      session["CGSSessionScreenIsLocked"] as? Bool == true
    {
      return true
    }
    return NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.apple.loginwindow"
  }

  /// Describes displays, permissions and supported commands.
  static func describe() -> DescribeResult {
    DescribeResult(
      shimVersion: ShimKit.shimVersion, protocol: c5ProtocolVersion, displays: Displays.all(),
      permissions: PermissionCheck.current(),
      commands: [.move, .click, .drag, .scroll, .press, .hold, .release, .text, .launch],
      inspectKinds: [.accessibility, .text, .still])
  }

  /// Sends a diagnostic to Go.
  func log(_ level: String, _ message: String) {
    server.notify("log", LogNotice(level: level, message: message))
  }

  /// Called when stdin closes: stop capture and release all input before the process exits.
  func shutdown() {
    _ = input.releaseAll()
    capture.stop()
    drain(timeout: 1)
  }

  /// Waits briefly for requests already queued, so their replies are written before exit.
  private func drain(timeout: Double) {
    let group = DispatchGroup()
    for queue in [
      control, captureQueue, inspectQueue, inputQueue, windowQueue, safety, DispatchQueue.main,
    ] {
      group.enter()
      queue.async { group.leave() }
    }
    _ = group.wait(timeout: .now() + timeout)
  }
}
