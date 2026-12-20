import CoreGraphics
import ShimKit
import Testing

@Suite struct KeyMapTests {
  @Test(arguments: [
    ("cmd", KeyStroke.modifier(.cmd)), ("Meta", .modifier(.cmd)), ("Control", .modifier(.ctrl)),
    ("alt", .modifier(.alt)), ("Shift", .modifier(.shift)), ("s", .code(1)), ("S", .code(1)),
    ("Enter", .code(36)), ("Escape", .code(53)), ("ArrowLeft", .code(123)), ("F5", .code(96)),
    (" ", .code(49)), ("Tab", .code(48)), ("Backspace", .code(51)), ("é", .unicode("é")),
  ])
  func resolvesNames(name: String, expected: KeyStroke) {
    #expect(KeyMap.stroke(for: name) == expected)
  }

  @Test func rejectsUnknownNames() {
    #expect(KeyMap.stroke(for: "Hyperdrive") == nil)
  }

  @Test func modifiersCarryFlagsAndCodes() {
    #expect(ModifierKey.cmd.flag == .maskCommand)
    #expect(ModifierKey.shift.keyCode == 56)
    #expect(KeyStroke.unicode("x").keyCode == 0)
  }
}

@Suite struct TextAndMotionTests {
  @Test func segmentsTextWithReturnAndTab() {
    #expect(
      segmentText("a\nb\tc") == [
        .characters("a"), .key(36), .characters("b"), .key(48), .characters("c"),
      ])
  }

  @Test func keepsGraphemeClustersWhole() {
    #expect(segmentText("👍🏽é") == [.characters("👍🏽"), .characters("é")])
  }

  @Test func motionEndsAtTarget() {
    let path = motionPath(from: (0, 0), to: (100, 50), durationMs: 100)
    #expect(path.count == 12)
    #expect(path.last!.x == 100 && path.last!.y == 50)
    let xs = path.map(\.x)
    #expect(xs == xs.sorted())
  }

  @Test func zeroDurationIsOneStep() {
    #expect(motionPath(from: (0, 0), to: (5, 5), durationMs: 0).count == 1)
  }
}

@Suite struct StopKeyAndThrottleTests {
  @Test func escapeTwiceWithinOneSecondStops() {
    var detector = StopKeyDetector()
    let first = detector.escapePressed(atNs: 1_000_000_000)
    let second = detector.escapePressed(atNs: 1_900_000_000)
    #expect(!first && second)
  }

  @Test func escapesTooFarApartDoNotStop() {
    var detector = StopKeyDetector()
    let results = [0, 1_100, 2_300, 2_400].map {
      detector.escapePressed(atNs: UInt64($0) * 1_000_000)
    }
    #expect(results == [false, false, false, true])
  }

  @Test func thirdEscapeStartsOver() {
    var detector = StopKeyDetector()
    let results = [0, 100, 200].map { detector.escapePressed(atNs: UInt64($0) * 1_000_000) }
    #expect(results == [false, true, false])
  }

  @Test func throttleReportsOncePerSecond() {
    var throttle = TakeoverThrottle()
    let results = [0, 10, 990, 1_000, 1_500, 2_100].map {
      throttle.shouldReport(atNs: UInt64($0) * 1_000_000)
    }
    #expect(results == [true, false, false, true, false, true])
  }
}
