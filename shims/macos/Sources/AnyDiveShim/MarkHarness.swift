// Test harness for pointing and labelling marks (ADR-0013, UX 3).
//
//   anydive-shim --draw marks.json [--seconds 6]
//       Shows an `overlay.update` params object (with `marks`) on screen through the same
//       Overlay path C-5 uses, then exits. Live on screen: tell the person first.
//   anydive-shim --render-marks marks.json --out marks.png [--size 1280x800]
//       Renders the marks offscreen into a PNG of a synthetic transparent display. Nothing is
//       shown and no screen content is read.

import AppKit
import Foundation
import ShimKit

enum MarkHarness {
  static func run(arguments: [String]) -> Never {
    func value(_ flag: String) -> String? {
      guard let index = arguments.firstIndex(of: flag), index + 1 < arguments.count else {
        return nil
      }
      return arguments[index + 1]
    }
    let file = value("--draw") ?? value("--render-marks") ?? ""
    guard let data = FileManager.default.contents(atPath: file),
      let params = try? JSONDecoder().decode(OverlayParams.self, from: data)
    else {
      FileHandle.standardError.write(Data("cannot read overlay params from \(file)\n".utf8))
      exit(2)
    }
    if arguments.contains("--render-marks") {
      exit(render(params, size: value("--size") ?? "1280x800", out: value("--out") ?? ""))
    }
    let seconds = Double(value("--seconds") ?? "") ?? 6
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let overlay = Overlay()
    DispatchQueue.main.async {
      do {
        try overlay.update(params)
      } catch {
        FileHandle.standardError.write(Data("\(error)\n".utf8))
        exit(1)
      }
    }
    DispatchQueue.main.asyncAfter(deadline: .now() + min(max(seconds, 1), 60)) { exit(0) }
    app.run()
    exit(0)
  }

  private static func render(_ params: OverlayParams, size: String, out: String) -> Int32 {
    let parts = size.split(separator: "x").compactMap { Double($0) }
    guard parts.count == 2, parts[0] >= 1, parts[1] >= 1, !out.isEmpty else {
      FileHandle.standardError.write(Data("need --out file.png and --size WxH\n".utf8))
      return 2
    }
    let frame = NSRect(x: 0, y: 0, width: parts[0], height: parts[1])
    let view = OverlayView(frame: frame)
    view.marks = MarkLayout.drawable(params.marks ?? [])
    view.strokes = params.strokes ?? []
    view.label = params.label ?? ""
    guard let rep = view.bitmapImageRepForCachingDisplay(in: frame) else { return 1 }
    view.cacheDisplay(in: frame, to: rep)
    guard let png = rep.representation(using: .png, properties: [:]) else { return 1 }
    do {
      try png.write(to: URL(fileURLWithPath: out))
    } catch {
      FileHandle.standardError.write(Data("\(error)\n".utf8))
      return 1
    }
    return 0
  }
}
