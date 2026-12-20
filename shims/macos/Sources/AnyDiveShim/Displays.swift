// Display enumeration for `describe` and coordinate mapping (D-7).

import CoreGraphics
import Foundation
import ShimKit

/// Reads the active displays from Quartz.
enum Displays {
  /// Every active display, primary first.
  static func all() -> [DisplayInfo] {
    var count: UInt32 = 0
    guard CGGetActiveDisplayList(0, nil, &count) == .success, count > 0 else { return [] }
    var ids = [CGDirectDisplayID](repeating: 0, count: Int(count))
    guard CGGetActiveDisplayList(count, &ids, &count) == .success else { return [] }
    let main = CGMainDisplayID()
    return ids.prefix(Int(count)).map { info(for: $0, main: main) }
      .sorted { $0.primary && !$1.primary }
  }

  /// The display with `id`, or the primary display when `id` is nil.
  static func find(_ id: String?) throws -> DisplayInfo {
    let displays = all()
    if let id {
      if let match = displays.first(where: { $0.id == id }) { return match }
      throw ShimError.target("no display \(id)")
    }
    if let primary = displays.first(where: { $0.primary }) ?? displays.first { return primary }
    throw ShimError.target("no display")
  }

  private static func info(for id: CGDirectDisplayID, main: CGDirectDisplayID) -> DisplayInfo {
    let bounds = CGDisplayBounds(id)
    let mode = CGDisplayCopyDisplayMode(id)
    let pixelWidth = mode?.pixelWidth ?? Int(bounds.width)
    let pixelHeight = mode?.pixelHeight ?? Int(bounds.height)
    let scale = bounds.width > 0 ? Double(pixelWidth) / Double(bounds.width) : 1
    return DisplayInfo(
      id: String(id), x: Double(bounds.origin.x), y: Double(bounds.origin.y),
      widthPoints: Double(bounds.width), heightPoints: Double(bounds.height),
      widthPixels: pixelWidth, heightPixels: pixelHeight, scale: scale, primary: id == main)
  }
}
