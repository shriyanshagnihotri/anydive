// Permission-free parts of capture (A-3.2): exclusion planning, rate gate, pixel packing, PNG.

import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// A running application as seen by ScreenCaptureKit.
public struct AppRef: Equatable, Sendable {
  public var pid: Int32
  public var name: String
  public var bundleID: String

  /// Creates an app reference.
  public init(pid: Int32, name: String, bundleID: String) {
    self.pid = pid
    self.name = name
    self.bundleID = bundleID
  }
}

/// A window as seen by ScreenCaptureKit.
public struct WindowRef: Equatable, Sendable {
  public var id: UInt32
  public var title: String?
  public var pid: Int32

  /// Creates a window reference.
  public init(id: UInt32, title: String?, pid: Int32) {
    self.id = id
    self.title = title
    self.pid = pid
  }
}

/// What a content filter must leave out.
public struct ExclusionPlan: Equatable, Sendable {
  /// Processes whose windows never appear: excluded apps and the helper itself.
  public var excludedPIDs: Set<Int32>
  /// Single windows that never appear (matched by title).
  public var excludedWindowIDs: Set<UInt32>

  /// True when single windows must be excluded, which needs an include-list filter.
  public var needsWindowFilter: Bool { !excludedWindowIDs.isEmpty }
}

/// Matches apps by exact name or bundle id and windows by exact title. The helper's own
/// process is always excluded, so overlay windows never reach a frame (DR-6). So are
/// `companionPIDs`: other processes running the helper binary, such as the voice helper's mic
/// pill (ADR-0014).
public func planExclusions(
  apps: [AppRef], windows: [WindowRef], excludeApps: [String], excludeWindows: [String],
  ownPID: Int32, companionPIDs: Set<Int32> = []
) -> ExclusionPlan {
  let appNames = Set(excludeApps)
  var pids: Set<Int32> = companionPIDs.union([ownPID])
  for app in apps where appNames.contains(app.name) || appNames.contains(app.bundleID) {
    pids.insert(app.pid)
  }
  let titles = Set(excludeWindows)
  var windowIDs: Set<UInt32> = []
  for window in windows where !pids.contains(window.pid) {
    if let title = window.title, titles.contains(title) { windowIDs.insert(window.id) }
  }
  return ExclusionPlan(excludedPIDs: pids, excludedWindowIDs: windowIDs)
}

/// Admits at most one frame per interval.
public struct FrameGate: Sendable {
  public let minIntervalNs: UInt64
  private var lastNs: UInt64?

  /// Creates a gate for `maxFps` frames per second (at least 0.1).
  public init(maxFps: Double) {
    minIntervalNs = UInt64(1_000_000_000 / max(maxFps, 0.1))
  }

  /// True when a frame captured at `nowNs` may be sent; records it if so.
  public mutating func admit(nowNs: UInt64) -> Bool {
    if let lastNs, nowNs < lastNs + minIntervalNs { return false }
    lastNs = nowNs
    return true
  }
}

/// Pixel packing and encoding. Everything stays in memory (D-11).
public enum ImageCoding {
  /// Copies `height` rows of `width` BGRA pixels, dropping any row padding.
  public static func packBGRA(
    base: UnsafeRawPointer, bytesPerRow: Int, width: Int, height: Int
  ) -> Data {
    let rowBytes = width * 4
    if bytesPerRow == rowBytes { return Data(bytes: base, count: rowBytes * height) }
    var data = Data(count: rowBytes * height)
    data.withUnsafeMutableBytes { out in
      guard let dst = out.baseAddress else { return }
      for row in 0..<height {
        (dst + row * rowBytes).copyMemory(from: base + row * bytesPerRow, byteCount: rowBytes)
      }
    }
    return data
  }

  /// Builds a CGImage over packed BGRA bytes.
  public static func image(bgra: Data, width: Int, height: Int) -> CGImage? {
    guard let provider = CGDataProvider(data: bgra as CFData) else { return nil }
    let info = CGBitmapInfo(
      rawValue: CGImageAlphaInfo.premultipliedFirst.rawValue
        | CGBitmapInfo.byteOrder32Little.rawValue)
    return CGImage(
      width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32,
      bytesPerRow: width * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: info,
      provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)
  }

  /// Encodes an image as PNG in memory.
  public static func png(_ image: CGImage) -> Data? {
    let out = NSMutableData()
    guard
      let destination = CGImageDestinationCreateWithData(
        out as CFMutableData, UTType.png.identifier as CFString, 1, nil)
    else { return nil }
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination) else { return nil }
    return out as Data
  }
}
