// C-5 message shapes (ADR-0006). Every coordinate is in display points relative to the
// top-left corner of the display named in the message.

import Foundation
import Proto

/// The C-5 protocol revision reported by `describe`.
public let c5ProtocolVersion = "c5/1"

/// Shim version, reported by `describe` and `--version`.
public let shimVersion = "0.1.0"

/// Tag carried in `eventSourceUserData` of every synthetic event ("ANYD").
public let syntheticEventTag: Int64 = 0x414E_5944

/// An empty params or result object.
public struct Empty: Codable, Equatable, Sendable {
  /// Creates an empty object.
  public init() {}
}

/// One display, in points and pixels.
public struct DisplayInfo: Codable, Equatable, Sendable {
  /// `CGDirectDisplayID` in decimal.
  public var id: String
  /// Global origin in points (Quartz coordinates, y down from the top of the primary display).
  public var x: Double
  /// Global origin in points.
  public var y: Double
  /// Size in points.
  public var widthPoints: Double
  /// Size in points.
  public var heightPoints: Double
  /// Size in native pixels.
  public var widthPixels: Int
  /// Size in native pixels.
  public var heightPixels: Int
  /// Native pixels per point (2 on Retina).
  public var scale: Double
  /// True for the display with the menu bar.
  public var primary: Bool

  /// Creates a display description.
  public init(
    id: String, x: Double, y: Double, widthPoints: Double, heightPoints: Double,
    widthPixels: Int, heightPixels: Int, scale: Double, primary: Bool
  ) {
    self.id = id
    self.x = x
    self.y = y
    self.widthPoints = widthPoints
    self.heightPoints = heightPoints
    self.widthPixels = widthPixels
    self.heightPixels = heightPixels
    self.scale = scale
    self.primary = primary
  }

  enum CodingKeys: String, CodingKey {
    case id, x, y, scale, primary
    case widthPoints = "width_points"
    case heightPoints = "height_points"
    case widthPixels = "width_pixels"
    case heightPixels = "height_pixels"
  }

  /// Converts a display-relative point to global Quartz coordinates.
  public func toGlobal(x localX: Double, y localY: Double) -> (x: Double, y: Double) {
    (x + localX, y + localY)
  }

  /// Converts a global rectangle to display-relative points.
  public func toLocal(_ rect: Rect) -> Rect {
    Rect(x: rect.x - x, y: rect.y - y, width: rect.width, height: rect.height)
  }

  /// The display's bounds in global points.
  public var globalBounds: Rect { Rect(x: x, y: y, width: widthPoints, height: heightPoints) }
}

/// Permission state from the preflight calls, which never prompt.
public struct Permissions: Codable, Equatable, Sendable {
  /// Screen Recording, needed for capture and still images.
  public var screenRecording: Bool
  /// Accessibility, needed for readback and for posting input.
  public var accessibility: Bool
  /// Input Monitoring. Reported for diagnostics only: the event tap is an active pass-through
  /// tap authorised by Accessibility, so Input Monitoring is not required.
  public var inputMonitoring: Bool
  /// Permission to post synthetic events.
  public var postEvents: Bool

  /// Creates a permission report.
  public init(screenRecording: Bool, accessibility: Bool, inputMonitoring: Bool, postEvents: Bool) {
    self.screenRecording = screenRecording
    self.accessibility = accessibility
    self.inputMonitoring = inputMonitoring
    self.postEvents = postEvents
  }

  enum CodingKeys: String, CodingKey {
    case accessibility
    case screenRecording = "screen_recording"
    case inputMonitoring = "input_monitoring"
    case postEvents = "post_events"
  }
}

/// Result of `describe`.
public struct DescribeResult: Codable, Equatable, Sendable {
  public var shimVersion: String
  public var `protocol`: String
  public var displays: [DisplayInfo]
  public var permissions: Permissions
  public var commands: [CommandType]
  public var inspectKinds: [InspectKind]
  /// Formats `capture.start` accepts (ADR-0022).
  public var frameFormats: [FrameFormat]

  /// Creates a describe result.
  public init(
    shimVersion: String, protocol: String, displays: [DisplayInfo], permissions: Permissions,
    commands: [CommandType], inspectKinds: [InspectKind],
    frameFormats: [FrameFormat] = FrameFormat.allCases
  ) {
    self.shimVersion = shimVersion
    self.protocol = `protocol`
    self.displays = displays
    self.permissions = permissions
    self.commands = commands
    self.inspectKinds = inspectKinds
    self.frameFormats = frameFormats
  }

  enum CodingKeys: String, CodingKey {
    case displays, permissions, commands
    case `protocol` = "protocol"
    case shimVersion = "shim_version"
    case inspectKinds = "inspect_kinds"
    case frameFormats = "frame_formats"
  }
}

/// Frame encoding on the pipe.
public enum FrameFormat: String, Codable, CaseIterable, Equatable, Sendable {
  /// Lossless PNG.
  case png
  /// Top-down BGRA, 8 bits per channel, no row padding.
  case raw
  /// The `raw` pixels as bytes after the notification line, not as base64 in it (ADR-0022).
  case binary
}

/// Params of `capture.start`.
public struct CaptureStartParams: Codable, Equatable, Sendable {
  public var display: String?
  public var maxFps: Double
  public var format: FrameFormat?
  public var excludeApps: [String]?
  public var excludeWindows: [String]?

  /// Creates capture params.
  public init(
    display: String? = nil, maxFps: Double, format: FrameFormat? = nil,
    excludeApps: [String]? = nil, excludeWindows: [String]? = nil
  ) {
    self.display = display
    self.maxFps = maxFps
    self.format = format
    self.excludeApps = excludeApps
    self.excludeWindows = excludeWindows
  }

  enum CodingKeys: String, CodingKey {
    case display, format
    case maxFps = "max_fps"
    case excludeApps = "exclude_apps"
    case excludeWindows = "exclude_windows"
  }
}

/// Result of `capture.start`, in pixels.
public struct CaptureStartResult: Codable, Equatable, Sendable {
  public var display: String
  public var width: Int
  public var height: Int
  public var scale: Double

  /// Creates a capture result.
  public init(display: String, width: Int, height: Int, scale: Double) {
    self.display = display
    self.width = width
    self.height = height
    self.scale = scale
  }
}

/// Params of `input.do`: one C-2 command with coordinates in points.
public struct InputParams: Codable, Equatable, Sendable {
  public var id: String
  public var display: String?
  public var type: CommandType
  public var args: JSONValue?
  public var interactive: Bool?

  /// Creates input params.
  public init(
    id: String, display: String? = nil, type: CommandType, args: JSONValue?,
    interactive: Bool? = nil
  ) {
    self.id = id
    self.display = display
    self.type = type
    self.args = args
    self.interactive = interactive
  }

  /// Decodes `args` as the C-2 args type for `type`.
  public func decodeArgs() throws -> CommandArgs {
    try Command(id: id, batch: "", revision: 0, state: .ready, type: type, args: args)
      .decodeArgs()
  }
}

/// Result of `input.do`.
public struct InputResult: Codable, Equatable, Sendable {
  public var heldKeys: [String]
  public var detail: String?

  /// Creates an input result.
  public init(heldKeys: [String], detail: String? = nil) {
    self.heldKeys = heldKeys
    self.detail = detail
  }

  enum CodingKeys: String, CodingKey {
    case detail
    case heldKeys = "held_keys"
  }
}

/// Params of `cancel`.
public struct CancelParams: Codable, Equatable, Sendable {
  /// The rpc id of the `input.do` to abort.
  public var request: Int

  /// Creates cancel params.
  public init(request: Int) { self.request = request }
}

/// A rectangle in points.
public struct Rect: Codable, Equatable, Sendable {
  public var x: Double
  public var y: Double
  public var width: Double
  public var height: Double

  /// Creates a rectangle.
  public init(x: Double, y: Double, width: Double, height: Double) {
    self.x = x
    self.y = y
    self.width = width
    self.height = height
  }

  /// The centre point.
  public var center: (x: Double, y: Double) { (x + width / 2, y + height / 2) }

  /// True when the two rectangles share any area.
  public func intersects(_ other: Rect) -> Bool {
    x < other.x + other.width && other.x < x + width && y < other.y + other.height
      && other.y < y + height
  }

  /// The rectangle rounded to whole points, as a C-1 region.
  public var region: Region {
    Region(
      x: Int(x.rounded()), y: Int(y.rounded()), width: Int(width.rounded()),
      height: Int(height.rounded()))
  }
}

/// Params of `inspect`.
public struct InspectParams: Codable, Equatable, Sendable {
  public var id: String
  public var kind: InspectKind
  public var display: String?
  public var region: Rect?
  public var query: InspectQuery?
  public var maxNodes: Int?

  /// Creates inspect params.
  public init(
    id: String, kind: InspectKind, display: String? = nil, region: Rect? = nil,
    query: InspectQuery? = nil, maxNodes: Int? = nil
  ) {
    self.id = id
    self.kind = kind
    self.display = display
    self.region = region
    self.query = query
    self.maxNodes = maxNodes
  }

  enum CodingKeys: String, CodingKey {
    case id, kind, display, region, query
    case maxNodes = "max_nodes"
  }
}

/// Result of `inspect`. `payload` is a C-1 readback payload.
public struct InspectResult: Codable, Equatable, Sendable {
  public var kind: InspectKind
  public var payload: JSONValue
  public var truncated: Bool

  /// Creates an inspect result.
  public init(kind: InspectKind, payload: JSONValue, truncated: Bool) {
    self.kind = kind
    self.payload = payload
    self.truncated = truncated
  }
}

/// A stroke in points.
public struct OverlayStroke: Codable, Equatable, Sendable {
  public var points: [OverlayPoint]
  public var kind: StrokeKind?

  /// Creates a stroke.
  public init(points: [OverlayPoint], kind: StrokeKind? = nil) {
    self.points = points
    self.kind = kind
  }
}

/// A point in display points.
public struct OverlayPoint: Codable, Equatable, Sendable {
  public var x: Double
  public var y: Double

  /// Creates a point.
  public init(x: Double, y: Double) {
    self.x = x
    self.y = y
  }
}

/// An approval card.
public struct ApprovalCard: Codable, Equatable, Sendable {
  public var commandId: String
  public var summary: String
  public var timeoutMs: Int
  /// `approval` (default) or `handoff` (ADR-0013, UX 4).
  public var kind: CardKind?

  /// Creates an approval card.
  public init(commandId: String, summary: String, timeoutMs: Int, kind: CardKind? = nil) {
    self.commandId = commandId
    self.summary = summary
    self.timeoutMs = timeoutMs
    self.kind = kind
  }

  enum CodingKeys: String, CodingKey {
    case summary, kind
    case commandId = "command_id"
    case timeoutMs = "timeout_ms"
  }
}

/// Params of `overlay.update`.
public struct OverlayParams: Codable, Equatable, Sendable {
  public var display: String?
  public var label: String?
  public var strokes: [OverlayStroke]?
  public var clear: Bool?
  public var approval: ApprovalCard?
  /// Removes the approval card for this command id without a notification (Go gave up waiting).
  public var cancelApproval: String?
  /// The command about to run, animated by the overlay (ADR-0013).
  public var action: OverlayAction?
  /// Pointing and labelling marks (ADR-0013, UX 3); replaces the marks shown. Empty removes them.
  public var marks: [OverlayMark]?

  /// Creates overlay params.
  public init(
    display: String? = nil, label: String? = nil, strokes: [OverlayStroke]? = nil,
    clear: Bool? = nil, approval: ApprovalCard? = nil, cancelApproval: String? = nil,
    action: OverlayAction? = nil, marks: [OverlayMark]? = nil
  ) {
    self.display = display
    self.label = label
    self.strokes = strokes
    self.clear = clear
    self.approval = approval
    self.cancelApproval = cancelApproval
    self.action = action
    self.marks = marks
  }

  enum CodingKeys: String, CodingKey {
    case display, label, strokes, clear, approval, action, marks
    case cancelApproval = "cancel_approval"
  }
}

/// What the overlay animates for a command about to run (ADR-0013). Points are display points.
public struct OverlayAction: Codable, Equatable, Sendable {
  /// `move`, `click`, `drag`, `scroll` or `key`. Unknown kinds show only the caption.
  public var kind: String
  public var points: [OverlayPoint]?
  public var button: String?
  public var count: Int?
  public var dx: Int64?
  public var dy: Int64?
  /// Short text next to the pointer. Never contains typed text.
  public var caption: String?

  /// Creates an action.
  public init(
    kind: String, points: [OverlayPoint]? = nil, button: String? = nil, count: Int? = nil,
    dx: Int64? = nil, dy: Int64? = nil, caption: String? = nil
  ) {
    self.kind = kind
    self.points = points
    self.button = button
    self.count = count
    self.dx = dx
    self.dy = dy
    self.caption = caption
  }
}

/// Params of `window.activate` (RFC 0011).
public struct ActivateParams: Codable, Equatable, Sendable {
  /// The app to bring to the front.
  public var pid: Int32

  /// Creates activate params.
  public init(pid: Int32) { self.pid = pid }
}

/// Params of `release_all`.
public struct ReleaseAllParams: Codable, Equatable, Sendable {
  /// Extra keys Go believes are held, for example from before a helper restart.
  public var keys: [String]?

  /// Creates release params.
  public init(keys: [String]? = nil) { self.keys = keys }
}

/// Result of `release_all`.
public struct ReleaseAllResult: Codable, Equatable, Sendable {
  public var released: [String]

  /// Creates a release result.
  public init(released: [String]) { self.released = released }
}

/// The `frame` notification.
public struct FrameNotice: Codable, Equatable, Sendable {
  public var display: String
  public var capturedAtNs: UInt64
  public var width: Int
  public var height: Int
  public var format: FrameFormat
  /// Nanoseconds from capture until the frame was handed to the pipe.
  public var ageNs: UInt64?
  /// Base64 image; nil when the format is `binary`.
  public var data: String?

  /// Creates a frame notice.
  public init(
    display: String, capturedAtNs: UInt64, width: Int, height: Int, format: FrameFormat,
    ageNs: UInt64? = nil, data: String?
  ) {
    self.display = display
    self.capturedAtNs = capturedAtNs
    self.width = width
    self.height = height
    self.format = format
    self.ageNs = ageNs
    self.data = data
  }

  enum CodingKeys: String, CodingKey {
    case display, width, height, format, data
    case capturedAtNs = "captured_at_ns"
    case ageNs = "age_ns"
  }
}

/// The `takeover` notification.
public struct TakeoverNotice: Codable, Equatable, Sendable {
  public var kind: TakeoverKind

  /// Creates a takeover notice.
  public init(kind: TakeoverKind) { self.kind = kind }
}

/// The `approval` notification.
public struct ApprovalNotice: Codable, Equatable, Sendable {
  public var commandId: String
  public var decision: ApprovalDecision
  public var by: ApprovalBy

  /// Creates an approval notice.
  public init(commandId: String, decision: ApprovalDecision, by: ApprovalBy) {
    self.commandId = commandId
    self.decision = decision
    self.by = by
  }

  enum CodingKeys: String, CodingKey {
    case decision, by
    case commandId = "command_id"
  }
}

/// The `capture_error` notification.
public struct CaptureErrorNotice: Codable, Equatable, Sendable {
  public var code: String
  public var detail: String

  /// Creates a capture error notice.
  public init(code: String, detail: String) {
    self.code = code
    self.detail = detail
  }
}

/// The `log` notification.
public struct LogNotice: Codable, Equatable, Sendable {
  public var level: String
  public var message: String

  /// Creates a log notice.
  public init(level: String, message: String) {
    self.level = level
    self.message = message
  }
}
