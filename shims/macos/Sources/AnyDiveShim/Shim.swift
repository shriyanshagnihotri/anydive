// Wires C-5 methods to their implementations (ADR-0006).

import Foundation
import Proto
import ShimKit

/// The helper: one RPC server and the subsystems behind it.
final class Shim: @unchecked Sendable {
  let server: RPCServer
  private let control = DispatchQueue(label: "anydive.control")

  init(writer: LineWriter) {
    server = RPCServer(writer: writer)
    server.register("describe", queue: control) { (_: Empty, _) in Shim.describe() }
  }

  /// Describes displays, permissions and supported commands.
  static func describe() -> DescribeResult {
    DescribeResult(
      shimVersion: ShimKit.shimVersion, protocol: c5ProtocolVersion, displays: Displays.all(),
      permissions: PermissionCheck.current(), commands: [], inspectKinds: [])
  }

  /// Called when stdin closes: release all input before the process exits.
  func shutdown() {}
}
