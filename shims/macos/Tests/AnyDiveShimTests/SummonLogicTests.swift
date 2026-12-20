import ShimKit
import Testing

@Suite struct SummonKeyTests {
  @Test func parsesCombinations() {
    #expect(SummonKey(parsing: "option+space") == .standard)
    #expect(SummonKey(parsing: "Ctrl + Shift + K") == SummonKey(keyCode: 40, modifiers: 0x6_0000))
    #expect(SummonKey(parsing: "cmd+return")?.label == "⌘RETURN")
  }

  @Test func refusesPlainKeysAndNonsense() {
    #expect(SummonKey(parsing: "space") == nil)
    #expect(SummonKey(parsing: "shift+a") == nil)
    #expect(SummonKey(parsing: "option+option+a") == nil)
    #expect(SummonKey(parsing: "hyper+a") == nil)
    #expect(SummonKey(parsing: "option+f13") == nil)
  }

  @Test func matchesExactlyItsModifiers() {
    let key = SummonKey.standard
    // Quartz flags carry device bits and non-modifier bits too; only the four modifiers count.
    #expect(key.matches(keyCode: 49, flags: 0x8_0020 | 0x100))
    #expect(!key.matches(keyCode: 49, flags: 0x8_0000 | 0x2_0000))
    #expect(!key.matches(keyCode: 49, flags: 0))
    #expect(!key.matches(keyCode: 48, flags: 0x8_0000))
  }

  @Test func heldTalkKeyNeverSummons() {
    // Right Option (device bit 0x40) is the talk key: holding it and pressing space is not a summon.
    #expect(!SummonKey.standard.matches(keyCode: 49, flags: 0x8_0040, ignoring: 0x40))
    #expect(SummonKey.standard.matches(keyCode: 49, flags: 0x8_0020, ignoring: 0x40))
  }

  @Test func labels() {
    #expect(SummonKey.standard.label == "⌥Space")
    #expect(SummonKey(parsing: "control+option+command+shift+k")?.label == "⌃⌥⇧⌘K")
  }
}

@Suite struct SummonLayoutTests {
  let screen = Rect(x: -2048, y: 0, width: 2048, height: 1100)  // a display left of the primary

  @Test func belowAndRightOfThePointer() {
    let o = SummonLayout.origin(pointer: (-1000, 600), size: (420, 60), visible: screen)
    #expect(o.x == -986 && o.y == 526)
  }

  @Test func flipsAtTheRightAndBottomEdges() {
    let o = SummonLayout.origin(pointer: (-10, 20), size: (420, 60), visible: screen)
    #expect(o.x == -444 && o.y == 34)
  }

  @Test func staysOnScreenInACorner() {
    let o = SummonLayout.origin(pointer: (-2048, 1100), size: (420, 60), visible: screen)
    #expect(o.x == -2034 && o.y == 1026)
  }

  @Test func textIsTrimmedAndCut() {
    #expect(SummonLayout.text("  \n ") == nil)
    #expect(SummonLayout.text("  open TextEdit \n") == "open TextEdit")
    #expect(SummonLayout.text(String(repeating: "a", count: 5000))?.count == SummonLayout.maxText)
  }
}
