// Test harness for approval and hand-off cards (ADR-0013, UX 4).
//
//   anydive-shim --card card.json --render card.png
//       Renders the card offscreen into a PNG. Nothing is shown.
//   anydive-shim --card card.json
//       Shows the card on the main display through the same Overlay path C-5 uses, prints the
//       answer as one JSON line ({"command_id","decision","by"}) and exits. Answer with a click,
//       ⌥⏎ or ⌥⌫ (needs Accessibility for the keys), or let it time out. Live on screen: tell the
//       person first.
//
// card.json is a C-5 approval card: {"command_id", "summary", "timeout_ms", "kind"?}.

import AppKit
import Foundation
import Proto
import ShimKit

enum CardHarness {
  static func run(arguments: [String]) -> Never {
    func value(_ flag: String) -> String? {
      guard let index = arguments.firstIndex(of: flag), index + 1 < arguments.count else {
        return nil
      }
      return arguments[index + 1]
    }
    let file = value("--card") ?? ""
    guard let data = FileManager.default.contents(atPath: file),
      let card = try? JSONDecoder().decode(ApprovalCard.self, from: data)
    else {
      FileHandle.standardError.write(Data("cannot read a card from \(file)\n".utf8))
      exit(2)
    }
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    if let out = value("--render") { exit(render(card, out: out)) }
    let overlay = Overlay()
    let tap = EventTap()
    overlay.onCardVisible = { [tap] visible in tap.setSuspended(visible) }
    tap.onCardKey = { [overlay] decision in overlay.answerCard(decision) }
    overlay.onDecision = { notice in
      let encoder = JSONEncoder()
      encoder.outputFormatting = [.sortedKeys]
      if let line = try? encoder.encode(notice) {
        FileHandle.standardOutput.write(line + Data("\n".utf8))
      }
      exit(0)
    }
    DispatchQueue.main.async {
      if !tap.start() {
        FileHandle.standardError.write(Data("no Accessibility: card keys are off, click\n".utf8))
      }
      do {
        try overlay.update(OverlayParams(approval: card))
      } catch {
        FileHandle.standardError.write(Data("\(error)\n".utf8))
        exit(1)
      }
    }
    app.run()
    exit(0)
  }

  private static func render(_ card: ApprovalCard, out: String) -> Int32 {
    guard let screen = NSScreen.main else { return 1 }
    let panel = ApprovalPanel(card: card, screen: screen) { _, _ in }
    panel.stop()
    guard let view = panel.contentView,
      let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds)
    else { return 1 }
    view.cacheDisplay(in: view.bounds, to: rep)
    guard let png = rep.representation(using: .png, properties: [:]) else { return 1 }
    do {
      try png.write(to: URL(fileURLWithPath: out))
    } catch {
      return 1
    }
    return 0
  }
}
