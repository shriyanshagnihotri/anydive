// Wires C-5 methods to their implementations (ADR-0006).

import Foundation
import Proto
import ShimKit

/// The helper: one RPC server and the subsystems behind it.
final class Shim: @unchecked Sendable {
  let server: RPCServer
  let capture: Capture
  private let control = DispatchQueue(label: "anydive.control")
  private let captureQueue = DispatchQueue(label: "anydive.capture")

  init(writer: LineWriter) {
    let server = RPCServer(writer: writer)
    self.server = server
    capture = Capture(
      onFrame: { server.notify("frame", $0) },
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
  }

  /// Describes displays, permissions and supported commands.
  static func describe() -> DescribeResult {
    DescribeResult(
      shimVersion: ShimKit.shimVersion, protocol: c5ProtocolVersion, displays: Displays.all(),
      permissions: PermissionCheck.current(), commands: [], inspectKinds: [])
  }

  /// Sends a diagnostic to Go.
  func log(_ level: String, _ message: String) {
    server.notify("log", LogNotice(level: level, message: message))
  }

  /// Called when stdin closes: stop capture and release all input before the process exits.
  func shutdown() {
    capture.stop()
  }
}
