// Newline-delimited JSON-RPC 2.0 for C-5 (ADR-0006).

import Foundation
import Proto

/// A JSON-RPC request id.
public enum RPCID: Codable, Equatable, Hashable, Sendable {
  case int(Int)
  case string(String)

  /// Decodes an integer or string id.
  public init(from decoder: Decoder) throws {
    let container = try decoder.singleValueContainer()
    if let value = try? container.decode(Int.self) {
      self = .int(value)
    } else {
      self = .string(try container.decode(String.self))
    }
  }

  /// Encodes the id as it arrived.
  public func encode(to encoder: Encoder) throws {
    var container = encoder.singleValueContainer()
    switch self {
    case .int(let value): try container.encode(value)
    case .string(let value): try container.encode(value)
    }
  }
}

/// A failed request. `code` is the C-3 code carried in `error.data`.
public struct ShimError: Error, Equatable, Sendable {
  public var rpcCode: Int
  public var code: String
  public var detail: String

  /// Creates an error.
  public init(rpcCode: Int = -32000, code: String, detail: String) {
    self.rpcCode = rpcCode
    self.code = code
    self.detail = detail
  }

  /// The target lacks the command or kind.
  public static func unsupported(_ detail: String) -> ShimError {
    ShimError(code: "unsupported", detail: detail)
  }

  /// macOS denied capture, input or accessibility.
  public static func permissionMissing(_ detail: String) -> ShimError {
    ShimError(code: "permission_missing", detail: detail)
  }

  /// Anything else from the target.
  public static func target(_ detail: String) -> ShimError {
    ShimError(code: "target_error", detail: detail)
  }

  /// A human interrupted the input.
  public static func takeover(_ detail: String) -> ShimError {
    ShimError(code: "takeover", detail: detail)
  }

  /// Params did not decode.
  public static func badParams(_ detail: String) -> ShimError {
    ShimError(rpcCode: -32602, code: "target_error", detail: detail)
  }
}

struct IncomingRequest: Decodable {
  var jsonrpc: String?
  var id: RPCID?
  var method: String?
  var params: JSONValue?
}

struct ResponseEnvelope<Result: Encodable>: Encodable {
  var id: RPCID
  var result: Result

  enum CodingKeys: String, CodingKey { case jsonrpc, id, result }

  func encode(to encoder: Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode("2.0", forKey: .jsonrpc)
    try container.encode(id, forKey: .id)
    try container.encode(result, forKey: .result)
  }
}

struct ErrorData: Encodable {
  var code: String
  var detail: String
}

struct ErrorBody: Encodable {
  var code: Int
  var message: String
  var data: ErrorData
}

struct ErrorEnvelope: Encodable {
  var id: RPCID?
  var error: ErrorBody

  enum CodingKeys: String, CodingKey { case jsonrpc, id, error }

  func encode(to encoder: Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode("2.0", forKey: .jsonrpc)
    if let id {
      try container.encode(id, forKey: .id)
    } else {
      try container.encodeNil(forKey: .id)
    }
    try container.encode(error, forKey: .error)
  }
}

struct NotificationEnvelope<Params: Encodable>: Encodable {
  var method: String
  var params: Params
  /// Raw bytes that follow the line; left out when there are none.
  var body: Int?

  enum CodingKeys: String, CodingKey { case jsonrpc, method, params, body }

  func encode(to encoder: Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode("2.0", forKey: .jsonrpc)
    try container.encode(method, forKey: .method)
    try container.encode(params, forKey: .params)
    try container.encodeIfPresent(body, forKey: .body)
  }
}

/// Writes one JSON object per line. Safe to call from any thread.
public final class LineWriter: @unchecked Sendable {
  private let lock = NSLock()
  private let sink: (Data) -> Void
  private let encoder: JSONEncoder = {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.withoutEscapingSlashes]
    return encoder
  }()

  /// Creates a writer that hands each encoded line, newline included, to `sink`.
  public init(sink: @escaping (Data) -> Void) {
    self.sink = sink
  }

  /// Encodes `value` and writes it as one line, then `body` as it is. Nothing else is written
  /// in between.
  public func write<T: Encodable>(_ value: T, body: Data? = nil) {
    lock.lock()
    defer { lock.unlock() }
    guard var data = try? encoder.encode(value) else { return }
    data.append(0x0A)
    sink(data)
    if let body { sink(body) }
  }
}

/// Routes C-5 requests to handlers and writes responses and notifications.
public final class RPCServer: @unchecked Sendable {
  private typealias Route = (queue: DispatchQueue, run: (JSONValue?, RPCID?) -> Void)

  private let writer: LineWriter
  private var routes: [String: Route] = [:]
  private let routesLock = NSLock()
  /// Writes for handlers on the main thread. A frame can hold the pipe for tens of milliseconds,
  /// and the main thread serves the event tap that every key and click passes through.
  private let outbox = DispatchQueue(label: "anydive.rpc.outbox")

  /// Creates a server that writes through `writer`.
  public init(writer: LineWriter) {
    self.writer = writer
  }

  /// Registers `handler` for `method`. It runs on `queue`; params decode as `Params`. A handler on
  /// the main queue never waits for the pipe: its response is written elsewhere.
  public func register<Params: Decodable, Result: Encodable>(
    _ method: String, queue: DispatchQueue,
    _ handler: @escaping (Params, RPCID?) throws -> Result
  ) {
    let onMain = queue === DispatchQueue.main
    let send: (@escaping () -> Void) -> Void = { [outbox] write in
      if onMain { outbox.async(execute: write) } else { write() }
    }
    let run: (JSONValue?, RPCID?) -> Void = { raw, id in
      let params: Params
      do {
        params = try (raw ?? .object([:])).decode(Params.self)
      } catch {
        send { self.fail(id, .badParams("\(method): \(error)")) }
        return
      }
      do {
        let result = try handler(params, id)
        if let id { send { self.writer.write(ResponseEnvelope(id: id, result: result)) } }
      } catch let error as ShimError {
        send { self.fail(id, error) }
      } catch {
        send { self.fail(id, .target("\(error)")) }
      }
    }
    routesLock.lock()
    routes[method] = (queue, run)
    routesLock.unlock()
  }

  /// Handles one input line.
  public func handle(line: String) {
    let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty { return }
    guard
      let request = try? JSONDecoder().decode(IncomingRequest.self, from: Data(trimmed.utf8))
    else {
      fail(nil, ShimError(rpcCode: -32700, code: "target_error", detail: "parse error"))
      return
    }
    guard request.jsonrpc == "2.0", let method = request.method else {
      fail(request.id, ShimError(rpcCode: -32600, code: "target_error", detail: "invalid request"))
      return
    }
    routesLock.lock()
    let route = routes[method]
    routesLock.unlock()
    guard let route else {
      fail(
        request.id, ShimError(rpcCode: -32601, code: "unsupported", detail: "no method \(method)"))
      return
    }
    route.queue.async { route.run(request.params, request.id) }
  }

  /// Sends a notification, with `body` as raw bytes after its line (ADR-0022).
  public func notify<Params: Encodable>(_ method: String, _ params: Params, body: Data? = nil) {
    writer.write(
      NotificationEnvelope(method: method, params: params, body: body?.count), body: body)
  }

  private func fail(_ id: RPCID?, _ error: ShimError) {
    // Errors for notifications (no id) are dropped, as JSON-RPC requires, except parse errors.
    if id == nil && error.rpcCode != -32700 && error.rpcCode != -32600 { return }
    writer.write(
      ErrorEnvelope(
        id: id,
        error: ErrorBody(
          code: error.rpcCode, message: error.detail,
          data: ErrorData(code: error.code, detail: error.detail))))
  }
}
