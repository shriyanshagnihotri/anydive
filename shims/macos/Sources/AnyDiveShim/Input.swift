// Synthetic input with Quartz events (A-3.3). Every event carries the "ANYD" tag in
// eventSourceUserData so the event tap can tell it from human input (A-3.4, C-4).

import AppKit
import CoreGraphics
import Foundation
import Proto
import ShimKit

/// Posts C-2 commands as Quartz events and tracks what it holds down.
final class Input: @unchecked Sendable {
  private let source: CGEventSource?
  // Recursive: helpers that read state also run inside locked sections.
  private let lock = NSRecursiveLock()
  /// Keys held by `hold`, in the order they went down.
  private var held: [(name: String, stroke: KeyStroke)] = []
  /// Mouse buttons pressed by a running command.
  private var pressed: Set<MouseButton> = []
  private var runningRequest: RPCID?
  private var abortReason: ShimError?
  /// Called with each pointer position (global points) for the overlay trail.
  var onPointer: ((Double, Double) -> Void)?

  init() {
    source = CGEventSource(stateID: .hidSystemState)
    source?.userData = syntheticEventTag
    // Never suppress the human's hardware events after ours: takeover must see them at once.
    source?.localEventsSuppressionInterval = 0
  }

  // MARK: Requests

  /// Runs one `input.do`. Blocks until every event was posted.
  func perform(_ params: InputParams, request: RPCID?) throws -> InputResult {
    if params.type == .launch {
      guard case .launch(let args) = try decode(params) else { throw ShimError.badParams("args") }
      try Launcher.launch(args)
      return InputResult(heldKeys: heldNames())
    }
    guard CGPreflightPostEventAccess() else {
      throw ShimError.permissionMissing("Accessibility is not granted, so input cannot be posted")
    }
    let display = try Displays.find(params.display)
    begin(request)
    defer { end() }
    let interactive = params.interactive ?? true
    switch try decode(params) {
    case .move(let args):
      let duration = args.durationMs ?? (interactive ? 100 : 0)
      try move(to: display.toGlobal(x: Double(args.x), y: Double(args.y)), durationMs: duration)
    case .click(let args):
      try click(args, display: display, interactive: interactive)
    case .drag(let args):
      try drag(args, display: display)
    case .scroll(let args):
      try scroll(args, display: display)
    case .press(let args):
      try press(args.keys)
    case .hold(let args):
      try hold(args.key)
    case .release(let args):
      try release(args.key)
    case .text(let args):
      try type(args.text)
    case .wait, .inspect, .stop, .launch:
      throw ShimError.unsupported("\(params.type.rawValue) is handled by the executor")
    }
    return InputResult(heldKeys: heldNames())
  }

  /// Aborts the running `input.do` if it is the request named; nil aborts whatever runs.
  func abort(request: RPCID?, reason: ShimError) {
    lock.lock()
    defer { lock.unlock() }
    guard runningRequest != nil, request == nil || request == runningRequest else { return }
    abortReason = reason
  }

  /// Releases every held key and pressed button, plus `extra` key names (and `mouse_left`,
  /// `mouse_right`, `mouse_middle`). Also aborts the running command. Never fails.
  func releaseAll(extra: [String] = [], reason: ShimError = .target("released")) -> [String] {
    abort(request: nil, reason: reason)
    lock.lock()
    defer { lock.unlock() }
    var released: [String] = []
    for key in held.reversed() {
      postKey(key.stroke, down: false, flags: [])
      released.append(key.name)
    }
    held.removeAll()
    let location = CGEvent(source: nil)?.location ?? .zero
    var buttons = pressed
    for name in extra {
      switch name {
      case "mouse_left": buttons.insert(.left)
      case "mouse_right": buttons.insert(.right)
      case "mouse_middle": buttons.insert(.middle)
      default:
        if let stroke = KeyMap.stroke(for: name), !released.contains(name) {
          postKey(stroke, down: false, flags: [])
          released.append(name)
        }
      }
    }
    for button in buttons {
      postMouse(Self.types(button).up, at: location, button: button, clickState: 1, flags: [])
      released.append("mouse_\(button.rawValue)")
    }
    pressed.removeAll()
    return released
  }

  /// Names of the keys held by `hold`.
  func heldNames() -> [String] {
    lock.lock()
    defer { lock.unlock() }
    return held.map(\.name)
  }

  // MARK: Commands

  private func move(to target: (x: Double, y: Double), durationMs: Int, button: MouseButton? = nil)
    throws
  {
    let start = CGEvent(source: nil)?.location ?? .zero
    let path =
      durationMs > 0
      ? motionPath(from: (Double(start.x), Double(start.y)), to: target, durationMs: durationMs)
      : [target]
    let type = button.map { Self.types($0).dragged } ?? .mouseMoved
    for (index, point) in path.enumerated() {
      try checkAbort()
      let location = CGPoint(x: point.x, y: point.y)
      try locked {
        postMouse(type, at: location, button: button ?? .left, clickState: 0, flags: heldFlags())
      }
      onPointer?(point.x, point.y)
      if index < path.count - 1 { usleep(8_000) }
    }
  }

  private func click(_ args: ClickArgs, display: DisplayInfo, interactive: Bool) throws {
    let target = display.toGlobal(x: Double(args.x), y: Double(args.y))
    let current = CGEvent(source: nil)?.location ?? .zero
    if abs(Double(current.x) - target.x) > 0.5 || abs(Double(current.y) - target.y) > 0.5 {
      try move(to: target, durationMs: interactive ? 60 : 0)
    }
    let button = args.button ?? .left
    let flags = try flagsFor(args.modifiers?.map(\.rawValue) ?? [])
    let types = Self.types(button)
    let location = CGPoint(x: target.x, y: target.y)
    for state in 1...min(max(args.count ?? 1, 1), 3) {
      try checkAbort()
      try locked {
        pressed.insert(button)
        postMouse(types.down, at: location, button: button, clickState: state, flags: flags)
      }
      usleep(8_000)
      whileLocked {
        postMouse(types.up, at: location, button: button, clickState: state, flags: flags)
        pressed.remove(button)
      }
      usleep(8_000)
    }
  }

  private func drag(_ args: DragArgs, display: DisplayInfo) throws {
    let button = args.button ?? .left
    let from = display.toGlobal(x: Double(args.from.x), y: Double(args.from.y))
    let to = display.toGlobal(x: Double(args.to.x), y: Double(args.to.y))
    try move(to: from, durationMs: 0)
    let types = Self.types(button)
    try locked {
      pressed.insert(button)
      postMouse(
        types.down, at: CGPoint(x: from.x, y: from.y), button: button, clickState: 1,
        flags: heldFlags())
    }
    defer {
      whileLocked {
        if pressed.contains(button) {
          let location = CGEvent(source: nil)?.location ?? CGPoint(x: to.x, y: to.y)
          postMouse(types.up, at: location, button: button, clickState: 1, flags: heldFlags())
          pressed.remove(button)
        }
      }
    }
    // RFC 0009: every planned move goes out as a dragged event with the
    // button held, at its time after the press.
    let plan = dragPlan(
      from: (Double(args.from.x), Double(args.from.y)),
      path: (args.path ?? []).map { (Double($0.x), Double($0.y)) },
      to: (Double(args.to.x), Double(args.to.y)),
      durationMs: args.durationMs, steps: args.steps,
      easeInOut: args.easing == .easeInOut)
    usleep(16_000)
    let started = DispatchTime.now().uptimeNanoseconds
    for sample in plan {
      try checkAbort()
      let dueNs = started + UInt64(sample.atMs * 1_000_000)
      let now = DispatchTime.now().uptimeNanoseconds
      if dueNs > now { usleep(useconds_t((dueNs - now) / 1_000)) }
      let point = display.toGlobal(x: sample.x, y: sample.y)
      try locked {
        postMouse(
          types.dragged, at: CGPoint(x: point.x, y: point.y), button: button, clickState: 0,
          flags: heldFlags())
      }
      onPointer?(point.x, point.y)
    }
    usleep(16_000)
  }

  private func scroll(_ args: ScrollArgs, display: DisplayInfo) throws {
    try move(to: display.toGlobal(x: Double(args.x), y: Double(args.y)), durationMs: 0)
    // Positive dy scrolls down and positive dx right (ADR-0006): wheel deltas are the reverse.
    var remainingX = -Int(args.dx)
    var remainingY = -Int(args.dy)
    while remainingX != 0 || remainingY != 0 {
      try checkAbort()
      let stepX = max(-60, min(60, remainingX))
      let stepY = max(-60, min(60, remainingY))
      try locked {
        guard
          let event = CGEvent(
            scrollWheelEvent2Source: source, units: .pixel, wheelCount: 2,
            wheel1: Int32(stepY), wheel2: Int32(stepX), wheel3: 0)
        else { throw ShimError.target("cannot create scroll event") }
        event.flags = heldFlags()
        event.post(tap: .cghidEventTap)
      }
      remainingX -= stepX
      remainingY -= stepY
      usleep(8_000)
    }
  }

  private func press(_ names: [String]) throws {
    let strokes = try names.map { name -> KeyStroke in
      guard let stroke = KeyMap.stroke(for: name) else {
        throw ShimError.badParams("unknown key \(name)")
      }
      return stroke
    }
    var flags = heldFlags()
    var down: [KeyStroke] = []
    defer {
      // Keys go up in reverse order, even when aborted.
      whileLocked {
        for stroke in down.reversed() {
          if case .modifier(let modifier) = stroke { flags.remove(modifier.flag) }
          postKey(stroke, down: false, flags: flags)
        }
      }
    }
    for stroke in strokes {
      try checkAbort()
      if case .modifier(let modifier) = stroke { flags.insert(modifier.flag) }
      try locked { postKey(stroke, down: true, flags: flags) }
      down.append(stroke)
      usleep(4_000)
    }
  }

  private func hold(_ name: String) throws {
    guard let stroke = KeyMap.stroke(for: name) else {
      throw ShimError.badParams("unknown key \(name)")
    }
    try locked {
      if held.contains(where: { $0.name == name }) { return }
      held.append((name, stroke))
      postKey(stroke, down: true, flags: heldFlagsLocked())
    }
  }

  private func release(_ name: String) throws {
    try locked {
      guard let index = held.firstIndex(where: { $0.name == name }) else { return }
      let key = held.remove(at: index)
      postKey(key.stroke, down: false, flags: heldFlagsLocked())
    }
  }

  private func type(_ text: String) throws {
    for segment in segmentText(text) {
      try checkAbort()
      try locked {
        switch segment {
        case .key(let code):
          postKey(.code(code), down: true, flags: [])
          postKey(.code(code), down: false, flags: [])
        case .characters(let characters):
          postKey(.unicode(characters), down: true, flags: [])
          postKey(.unicode(characters), down: false, flags: [])
        }
      }
      usleep(3_000)
    }
  }

  // MARK: Posting

  private func postMouse(
    _ type: CGEventType, at location: CGPoint, button: MouseButton, clickState: Int,
    flags: CGEventFlags
  ) {
    let cgButton: CGMouseButton =
      switch button {
      case .left: .left
      case .right: .right
      case .middle: .center
      }
    guard
      let event = CGEvent(
        mouseEventSource: source, mouseType: type, mouseCursorPosition: location,
        mouseButton: cgButton)
    else { return }
    if clickState > 0 {
      event.setIntegerValueField(.mouseEventClickState, value: Int64(clickState))
    }
    event.flags = flags
    event.post(tap: .cghidEventTap)
  }

  private func postKey(_ stroke: KeyStroke, down: Bool, flags: CGEventFlags) {
    guard
      let event = CGEvent(keyboardEventSource: source, virtualKey: stroke.keyCode, keyDown: down)
    else { return }
    if case .unicode(let text) = stroke {
      let units = Array(text.utf16)
      event.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
    }
    event.flags = flags
    event.post(tap: .cghidEventTap)
  }

  // MARK: State

  private func begin(_ request: RPCID?) {
    lock.lock()
    runningRequest = request ?? .string("anonymous")
    abortReason = nil
    lock.unlock()
  }

  private func end() {
    lock.lock()
    runningRequest = nil
    abortReason = nil
    lock.unlock()
  }

  private func checkAbort() throws {
    lock.lock()
    defer { lock.unlock() }
    if let abortReason { throw abortReason }
  }

  /// Runs `body` under the lock, after checking for an abort, so no event of an aborted
  /// command is posted once `releaseAll` ran.
  private func locked<T>(_ body: () throws -> T) throws -> T {
    lock.lock()
    defer { lock.unlock() }
    if let abortReason { throw abortReason }
    return try body()
  }

  /// Like `locked`, for cleanup that must run even after an abort.
  private func whileLocked(_ body: () -> Void) {
    lock.lock()
    defer { lock.unlock() }
    body()
  }

  private func heldFlags() -> CGEventFlags {
    lock.lock()
    defer { lock.unlock() }
    return heldFlagsLocked()
  }

  private func heldFlagsLocked() -> CGEventFlags {
    var flags: CGEventFlags = []
    for key in held {
      if case .modifier(let modifier) = key.stroke { flags.insert(modifier.flag) }
    }
    return flags
  }

  private func flagsFor(_ names: [String]) throws -> CGEventFlags {
    var flags = heldFlags()
    for name in names {
      guard let modifier = KeyMap.modifier(name) else {
        throw ShimError.badParams("unknown modifier \(name)")
      }
      flags.insert(modifier.flag)
    }
    return flags
  }

  private func decode(_ params: InputParams) throws -> CommandArgs {
    do {
      return try params.decodeArgs()
    } catch {
      throw ShimError.badParams("\(params.type.rawValue) args: \(error)")
    }
  }

  private static func types(_ button: MouseButton) -> (
    down: CGEventType, up: CGEventType, dragged: CGEventType
  ) {
    switch button {
    case .left: return (.leftMouseDown, .leftMouseUp, .leftMouseDragged)
    case .right: return (.rightMouseDown, .rightMouseUp, .rightMouseDragged)
    case .middle: return (.otherMouseDown, .otherMouseUp, .otherMouseDragged)
    }
  }
}

/// Opens apps and URLs for the `launch` command. The allowlist is enforced by the executor core.
enum Launcher {
  static func launch(_ args: LaunchArgs) throws {
    var arguments: [String]
    if let url = args.url {
      guard let parsed = URL(string: url), parsed.scheme != nil else {
        throw ShimError.badParams("bad url")
      }
      arguments = [parsed.absoluteString]
    } else if let app = args.app, !app.isEmpty {
      // Reverse-DNS names are bundle ids; anything else is an app name.
      let isBundleID = app.contains(".") && !app.contains(" ") && !app.hasSuffix(".app")
      arguments = [isBundleID ? "-b" : "-a", app]
    } else {
      throw ShimError.badParams("launch needs app or url")
    }
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/open")
    process.arguments = arguments
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    try process.run()
    process.waitUntilExit()
    guard process.terminationStatus == 0 else {
      throw ShimError.target("open exited with \(process.terminationStatus)")
    }
  }
}
