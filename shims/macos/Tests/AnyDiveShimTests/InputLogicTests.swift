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

@Suite struct MouseMotionFilterTests {
  @Test func driftNeverCountsAsHuman() {
    var f = MouseMotionFilter()
    var x = 0.0
    var t: UInt64 = 0
    var reported = false
    for _ in 0..<200 {  // 0.26 pt every ~100 ms: what a resting sensor produced on a real Mac
      x += 0.26
      t += 100_000_000
      reported = f.moved(x: x, y: 0, atNs: t) || reported
    }
    #expect(!reported)
  }

  @Test func deliberateMoveCountsWithinAFewEvents() {
    var f = MouseMotionFilter()
    let results = [(100.0, 100.0, 0), (103, 101, 8), (107, 102, 16)].map {
      f.moved(x: $0.0, y: $0.1, atNs: UInt64($0.2) * 1_000_000)
    }
    #expect(results == [false, false, true])
  }

  @Test func deliberateMoveOnADisplayLeftOfThePrimaryCounts() {
    // A secondary display at x = -2048: every coordinate is negative (the owner's layout).
    var f = MouseMotionFilter()
    let results = [(-851.0, 635.0, 0), (-855, 636, 8), (-860, 637, 16)].map {
      f.moved(x: $0.0, y: $0.1, atNs: UInt64($0.2) * 1_000_000)
    }
    #expect(results == [false, false, true])
  }

  @Test func moveAcrossTheBoundaryBetweenDisplaysCounts() {
    var f = MouseMotionFilter()
    let results = [(3.0, 500.0, 0), (-1, 500, 8), (-5, 500, 16)].map {
      f.moved(x: $0.0, y: $0.1, atNs: UInt64($0.2) * 1_000_000)
    }
    #expect(results == [false, false, true])
  }

  @Test func travelOutsideTheWindowDoesNotAccumulate() {
    var f = MouseMotionFilter()
    let results = [(0.0, 0), (4, 10), (8, 400)].map {
      f.moved(x: $0.0, y: 0, atNs: UInt64($0.1) * 1_000_000)
    }
    #expect(results == [false, false, false])
  }
}

@Suite struct DragPlanTests {
  @Test func straightZeroDurationStillMoves() {
    let plan = dragPlan(
      from: (0, 0), path: [], to: (100, 0), durationMs: 0, steps: nil, easeInOut: false)
    #expect(plan.count == 8 + dragDwell.count)
    #expect(plan.prefix(8).allSatisfy { $0.atMs == 0 && $0.y == 0 })
    #expect(plan[7] == DragSample(x: 100, y: 0, atMs: 0))
    #expect(plan.last == DragSample(x: 100, y: 0, atMs: 48))
  }

  @Test func visitsEveryWaypointInOrder() {
    let path: [(x: Double, y: Double)] = [(50, 0), (50, 50), (0, 50)]
    let plan = dragPlan(
      from: (0, 0), path: path, to: (0, 0), durationMs: 400, steps: 4, easeInOut: false)
    #expect(plan.count == 7 + dragDwell.count)
    var next = 0
    for sample in plan
    where next < path.count && sample.x == path[next].x && sample.y == path[next].y {
      next += 1
    }
    #expect(next == path.count)
    #expect(zip(plan, plan.dropFirst()).allSatisfy { $0.atMs <= $1.atMs })
    #expect(plan.contains(DragSample(x: 50, y: 50, atMs: 200)))
    #expect(plan[6] == DragSample(x: 0, y: 0, atMs: 400))
    #expect(plan.last == DragSample(x: 0, y: 0, atMs: 448))
  }

  @Test func endsSettlingOntoToAlongTheLastDirection() {
    let plan = dragPlan(
      from: (0, 0), path: [], to: (100, 0), durationMs: 160, steps: nil, easeInOut: false)
    #expect(
      Array(plan.suffix(3)) == [
        DragSample(x: 100.5, y: 0, atMs: 176), DragSample(x: 100.25, y: 0, atMs: 192),
        DragSample(x: 100, y: 0, atMs: 208),
      ])
  }

  @Test func easeInOutIsSlowAtTheEnds() {
    let plan = dragPlan(
      from: (0, 0), path: [], to: (100, 0), durationMs: 100, steps: 10, easeInOut: true)
    #expect(plan[0].x < plan[5].x - plan[4].x)
    #expect(plan[4].x == 50)
  }
}
