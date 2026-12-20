import CoreGraphics
import Foundation
import ImageIO
import ShimKit
import Testing

@Suite struct CaptureLogicTests {
  let apps = [
    AppRef(pid: 10, name: "1Password", bundleID: "com.1password.1password"),
    AppRef(pid: 11, name: "TextEdit", bundleID: "com.apple.TextEdit"),
    AppRef(pid: 12, name: "Mail", bundleID: "com.apple.mail"),
  ]
  let windows = [
    WindowRef(id: 1, title: "Vault", pid: 10),
    WindowRef(id: 2, title: "Secret plan.txt", pid: 11),
    WindowRef(id: 3, title: "Untitled", pid: 11),
    WindowRef(id: 4, title: nil, pid: 99),
  ]

  @Test func alwaysExcludesOwnProcess() {
    let plan = planExclusions(
      apps: apps, windows: windows, excludeApps: [], excludeWindows: [], ownPID: 99)
    #expect(plan.excludedPIDs == [99])
    #expect(!plan.needsWindowFilter)
  }

  @Test func excludesCompanionHelperProcesses() {
    let plan = planExclusions(
      apps: apps, windows: windows, excludeApps: [], excludeWindows: [], ownPID: 99,
      companionPIDs: [77])
    #expect(plan.excludedPIDs == [77, 99])
    #expect(!plan.needsWindowFilter)
  }

  @Test func matchesAppsByNameOrBundleID() {
    let plan = planExclusions(
      apps: apps, windows: windows, excludeApps: ["1Password", "com.apple.mail"],
      excludeWindows: [], ownPID: 99)
    #expect(plan.excludedPIDs == [10, 12, 99])
  }

  @Test func matchesWindowsByExactTitle() {
    let plan = planExclusions(
      apps: apps, windows: windows, excludeApps: ["1Password"],
      excludeWindows: ["Secret plan.txt", "Vault", "Untitled "], ownPID: 99)
    // Vault belongs to an excluded app already; "Untitled " does not match exactly.
    #expect(plan.excludedWindowIDs == [2])
    #expect(plan.needsWindowFilter)
  }

  @Test func gateCapsFrameRate() {
    var gate = FrameGate(maxFps: 4)
    let times: [UInt64] = [1_000, 1_100, 1_250, 1_400].map { $0 * 1_000_000 }
    let admitted = times.map { gate.admit(nowNs: $0) }
    #expect(admitted == [true, false, true, false])
  }

  @Test func packsRowsWithoutPadding() {
    // 2x2 BGRA with 4 bytes of padding per row.
    let source: [UInt8] = [
      1, 2, 3, 4, 5, 6, 7, 8, 0, 0, 0, 0,
      9, 10, 11, 12, 13, 14, 15, 16, 0, 0, 0, 0,
    ]
    let data = source.withUnsafeBytes {
      ImageCoding.packBGRA(base: $0.baseAddress!, bytesPerRow: 12, width: 2, height: 2)
    }
    #expect([UInt8](data) == Array(1...16))
  }

  @Test func encodesSyntheticImageAsPNG() throws {
    let width = 4
    let height = 3
    var bytes = [UInt8](repeating: 0, count: width * height * 4)
    for index in stride(from: 0, to: bytes.count, by: 4) {
      bytes[index] = 255  // blue
      bytes[index + 3] = 255  // alpha
    }
    let image = try #require(ImageCoding.image(bgra: Data(bytes), width: width, height: height))
    let png = try #require(ImageCoding.png(image))
    #expect(png.starts(with: [0x89, 0x50, 0x4E, 0x47]))
    let source = try #require(CGImageSourceCreateWithData(png as CFData, nil))
    let decoded = try #require(CGImageSourceCreateImageAtIndex(source, 0, nil))
    #expect(decoded.width == width && decoded.height == height)
  }
}
