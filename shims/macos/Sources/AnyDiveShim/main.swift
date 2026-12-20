// AnyDive macOS shim entry point. Replaced by A-3.1.
import Foundation

/// Shim version, reported by `describe` once implemented.
let shimVersion = "0.0.0-dev"

if CommandLine.arguments.contains("--version") {
  print(shimVersion)
  exit(0)
}
FileHandle.standardError.write("anydive-shim: not implemented yet (A-3)\n".data(using: .utf8)!)
exit(2)
