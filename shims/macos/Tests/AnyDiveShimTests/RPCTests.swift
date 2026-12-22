import Foundation
import Proto
import ShimKit
import Testing

/// Collects lines written by a LineWriter.
final class LineSink: @unchecked Sendable {
  private let lock = NSLock()
  private var lines: [String] = []
  private let semaphore = DispatchSemaphore(value: 0)

  lazy var writer = LineWriter { [unowned self] data in
    self.lock.lock()
    self.lines.append(String(decoding: data, as: UTF8.self))
    self.lock.unlock()
    self.semaphore.signal()
  }

  /// Waits for the next line and parses it as a JSON object.
  func next() throws -> [String: Any] {
    guard semaphore.wait(timeout: .now() + 2) == .success else {
      throw ShimError.target("no line")
    }
    lock.lock()
    let line = lines.removeFirst()
    lock.unlock()
    #expect(line.hasSuffix("\n"))
    #expect(!line.dropLast().contains("\n"))
    let object = try JSONSerialization.jsonObject(with: Data(line.utf8))
    return try #require(object as? [String: Any])
  }
}

struct Echo: Codable {
  var value: Int
}

@Suite struct RPCServerTests {
  let sink = LineSink()
  let queue = DispatchQueue(label: "test")

  func server() -> RPCServer {
    let server = RPCServer(writer: sink.writer)
    server.register("echo", queue: queue) { (params: Echo, _) in params }
    server.register("boom", queue: queue) { (_: Empty, _) -> Empty in
      throw ShimError.permissionMissing("screen recording")
    }
    return server
  }

  @Test func answersRequestWithResult() throws {
    server().handle(line: #"{"jsonrpc":"2.0","id":7,"method":"echo","params":{"value":3}}"#)
    let reply = try sink.next()
    #expect(reply["jsonrpc"] as? String == "2.0")
    #expect(reply["id"] as? Int == 7)
    #expect((reply["result"] as? [String: Any])?["value"] as? Int == 3)
  }

  @Test func mapsShimErrorToC3Code() throws {
    server().handle(line: #"{"jsonrpc":"2.0","id":"a","method":"boom"}"#)
    let reply = try sink.next()
    #expect(reply["id"] as? String == "a")
    let error = try #require(reply["error"] as? [String: Any])
    #expect(error["code"] as? Int == -32000)
    let data = try #require(error["data"] as? [String: Any])
    #expect(data["code"] as? String == "permission_missing")
  }

  @Test func rejectsBadParams() throws {
    server().handle(line: #"{"jsonrpc":"2.0","id":1,"method":"echo","params":{"value":"x"}}"#)
    let error = try #require(try sink.next()["error"] as? [String: Any])
    #expect(error["code"] as? Int == -32602)
  }

  @Test func reportsUnknownMethodAndParseError() throws {
    let server = server()
    server.handle(line: #"{"jsonrpc":"2.0","id":2,"method":"missing"}"#)
    #expect((try sink.next()["error"] as? [String: Any])?["code"] as? Int == -32601)
    server.handle(line: "not json")
    let reply = try sink.next()
    #expect(reply["id"] is NSNull)
    #expect((reply["error"] as? [String: Any])?["code"] as? Int == -32700)
  }

  @Test func notificationHasNoId() throws {
    let server = server()
    server.handle(line: "   ")
    server.notify("stop_key", Empty())
    let note = try sink.next()
    #expect(note["method"] as? String == "stop_key")
    #expect(note["id"] == nil)
  }
}

@Suite struct C5ShapeTests {
  @Test func decodesInputParamsWithC2Args() throws {
    let json = #"{"id":"c1","type":"click","args":{"x":10,"y":20,"count":2},"interactive":false}"#
    let params = try JSONDecoder().decode(InputParams.self, from: Data(json.utf8))
    guard case .click(let args) = try params.decodeArgs() else {
      Issue.record("not a click")
      return
    }
    #expect(args.x == 10 && args.y == 20 && args.count == 2)
    #expect(params.interactive == false)
  }

  @Test func encodesSnakeCaseKeys() throws {
    let display = DisplayInfo(
      id: "1", x: 0, y: 0, widthPoints: 1440, heightPoints: 900, widthPixels: 2880,
      heightPixels: 1800, scale: 2, primary: true)
    let text = String(decoding: try JSONEncoder().encode(display), as: UTF8.self)
    #expect(text.contains("\"width_points\":1440"))
    #expect(text.contains("\"height_pixels\":1800"))
  }

  @Test func convertsBetweenLocalAndGlobalPoints() {
    let display = DisplayInfo(
      id: "2", x: -1920, y: 100, widthPoints: 1920, heightPoints: 1080, widthPixels: 1920,
      heightPixels: 1080, scale: 1, primary: false)
    let global = display.toGlobal(x: 10, y: 20)
    #expect(global.x == -1910 && global.y == 120)
    let local = display.toLocal(Rect(x: -1900, y: 150, width: 5, height: 6))
    #expect(local == Rect(x: 20, y: 50, width: 5, height: 6))
  }

  @Test func rectIntersectionAndRounding() {
    let a = Rect(x: 0, y: 0, width: 10, height: 10)
    #expect(a.intersects(Rect(x: 9, y: 9, width: 5, height: 5)))
    #expect(!a.intersects(Rect(x: 10, y: 0, width: 5, height: 5)))
    let rounded = Rect(x: 1.4, y: 1.6, width: 2.5, height: 3.2).region
    #expect(rounded == Region(x: 1, y: 2, width: 3, height: 3))
  }
}

/// A count shared between threads.
final class Counter: @unchecked Sendable {
  private let lock = NSLock()
  private var count = 0
  var value: Int { lock.withLock { count } }
  func add() { lock.withLock { count += 1 } }
}

@Suite struct FrameBodyTests {
  /// What the Go side reads: a line that says how many raw bytes follow it.
  @Test func bodyFollowsItsLine() throws {
    let lock = NSLock()
    var stream = Data()
    let server = RPCServer(
      writer: LineWriter { data in
        lock.lock()
        stream.append(data)
        lock.unlock()
      })
    let pixels = Data([1, 0x0A, 3, 255, 5, 6, 0x0A, 255])  // newlines in a body are just bytes
    server.notify(
      "frame",
      FrameNotice(
        display: "1", capturedAtNs: 7, width: 2, height: 1, format: .binary, ageNs: 9, data: nil),
      body: pixels)
    server.notify("stop_key", Empty())

    let end = try #require(stream.firstIndex(of: 0x0A))
    let object = try JSONSerialization.jsonObject(with: stream[..<end])
    let line = try #require(object as? [String: Any])
    let params = try #require(line["params"] as? [String: Any])
    #expect(line["body"] as? Int == pixels.count)
    #expect(params["format"] as? String == "binary")
    #expect(params["age_ns"] as? Int == 9)
    #expect(params["data"] == nil)
    let rest = stream[(end + 1)...]
    #expect(rest.prefix(pixels.count) == pixels)
    let next = String(decoding: rest.dropFirst(pixels.count), as: UTF8.self)
    #expect(next.contains("stop_key") && !next.contains("body"))
  }

  /// The main thread serves the event tap, so it must not wait while a frame holds the pipe.
  @Test func mainHandlerDoesNotWaitForThePipe() async throws {
    let gate = DispatchSemaphore(value: 0)
    let blocked = DispatchSemaphore(value: 0)
    let replied = DispatchSemaphore(value: 0)
    let writes = Counter()
    let server = RPCServer(
      writer: LineWriter { data in
        let line = String(decoding: data, as: UTF8.self)
        if line.contains("\"frame\"") {
          blocked.signal()
          _ = gate.wait(timeout: .now() + 5)
        } else {
          writes.add()
          replied.signal()
        }
      })
    server.register("ui", queue: .main) { (_: Empty, _) in Empty() }
    DispatchQueue.global().async { server.notify("frame", Empty()) }
    #expect(await wait(for: blocked) == .success)
    server.handle(line: #"{"jsonrpc":"2.0","id":1,"method":"ui"}"#)
    // A block queued after the handler runs while the pipe is still held.
    let free = DispatchSemaphore(value: 0)
    DispatchQueue.main.async { free.signal() }
    #expect(await wait(for: free) == .success)
    #expect(writes.value == 0)
    gate.signal()
    #expect(await wait(for: replied) == .success)
    #expect(writes.value == 1)
  }

  private func wait(for semaphore: DispatchSemaphore) async -> DispatchTimeoutResult {
    await withCheckedContinuation { done in
      DispatchQueue.global().async { done.resume(returning: semaphore.wait(timeout: .now() + 2)) }
    }
  }

  @Test func describeOffersBinaryFrames() throws {
    let result = DescribeResult(
      shimVersion: "t", protocol: c5ProtocolVersion, displays: [],
      permissions: Permissions(
        screenRecording: true, accessibility: true, inputMonitoring: true, postEvents: true),
      commands: [], inspectKinds: [])
    let json = String(decoding: try JSONEncoder().encode(result), as: UTF8.self)
    #expect(json.contains(#""frame_formats":["png","raw","binary"]"#))
  }
}
