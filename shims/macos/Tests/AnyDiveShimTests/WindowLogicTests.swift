import Foundation
import Testing

@testable import ShimKit

@Test func windowLabelJoinsAppAndTitle() {
  #expect(WindowResult(pid: 1, app: "TextEdit", title: "note.txt").label == "TextEdit — note.txt")
  #expect(WindowResult(pid: 1, app: "Finder", title: "Finder").label == "Finder")
  #expect(WindowResult(pid: 1, app: "Notes", title: " ").label == "Notes")
  #expect(
    WindowResult(pid: 1, app: "A", title: String(repeating: "t", count: 200)).label.count == 71)
}

@Test func activationLogKnowsOnlyTheLastApp() {
  var log = ActivationLog()
  #expect(log.msAgo(pid: 5, nowNs: 10) == nil)
  log.activated(pid: 5, atNs: 1_000_000_000)
  #expect(log.msAgo(pid: 5, nowNs: 3_500_000_000) == 2500)
  #expect(log.msAgo(pid: 6, nowNs: 3_500_000_000) == nil)
}

@Test func windowResultEncodesSnakeCase() throws {
  let data = try JSONEncoder().encode(WindowResult(pid: 3, app: "X", activatedMsAgo: 7))
  let text = String(decoding: data, as: UTF8.self)
  #expect(text.contains("\"activated_ms_ago\":7"))
}

@Test func activateParamsDecodePid() throws {
  let params = try JSONDecoder().decode(ActivateParams.self, from: Data(#"{"pid":42}"#.utf8))
  #expect(params == ActivateParams(pid: 42))
}
