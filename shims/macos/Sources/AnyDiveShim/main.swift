// AnyDive macOS helper (A-3). Speaks C-5: newline-delimited JSON-RPC 2.0 on stdin and stdout
// (ADR-0006). Exits when stdin closes. Diagnostics go to stderr.

import AppKit
import Foundation
import ShimKit

signal(SIGPIPE, SIG_IGN)

let arguments = CommandLine.arguments
if arguments.contains("--version") {
  print(shimVersion)
  exit(0)
}
if arguments.contains("--draw") || arguments.contains("--render-marks") {
  MarkHarness.run(arguments: arguments)
}
if arguments.contains("--card") {
  CardHarness.run(arguments: arguments)
}
if arguments.contains("--voice") && !arguments.contains("--permissions")
  && !arguments.contains("--setup")
{
  VoiceMain.run(arguments: arguments)
}
if arguments.contains("--permissions") && arguments.contains("--voice") {
  print("{\"microphone\":\"\(MicAccess.current.rawValue)\"}")
  exit(0)
}
if arguments.contains("--setup") {
  let code = Setup.run()
  if code == 0 && arguments.contains("--voice") {
    print("")
    exit(VoiceSetup.run())
  }
  if code == 0 { print("For voice (optional): anydive-shim --setup --voice") }
  exit(code)
}
if arguments.contains("--permissions") || arguments.contains("--request-permissions") {
  // --permissions only reads the state; --request-permissions also shows the system prompts.
  let state =
    arguments.contains("--request-permissions")
    ? PermissionCheck.request() : PermissionCheck.current()
  let encoder = JSONEncoder()
  encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
  if let data = try? encoder.encode(state), let text = String(data: data, encoding: .utf8) {
    print(text)
  }
  exit(0)
}

let stdout = FileHandle.standardOutput
let writer = LineWriter { data in
  do {
    try stdout.write(contentsOf: data)
  } catch {
    // Go closed the pipe: nothing can be reported any more.
    exit(0)
  }
}
let shim = Shim(writer: writer)
DispatchQueue.main.async {
  shim.overlay.prepare()
  shim.windows.start()
  shim.startTap()
}

let reader = Thread {
  while let line = readLine(strippingNewline: true) {
    shim.server.handle(line: line)
  }
  shim.shutdown()
  exit(0)
}
reader.name = "anydive.stdin"
reader.start()

// The main thread runs AppKit: the event tap and the overlay live on its run loop.
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
app.run()
