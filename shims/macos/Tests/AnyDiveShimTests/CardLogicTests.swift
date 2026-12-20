import Foundation
import Proto
import ShimKit
import Testing

@Suite struct CardLogicTests {
  @Test func optionReturnAllowsAndOptionDeleteDenies() {
    #expect(CardKeys.decision(keyCode: 36, flags: 0x8_0000) == .allow)
    #expect(CardKeys.decision(keyCode: 76, flags: 0x8_0020) == .allow)  // keypad Enter, left ⌥
    #expect(CardKeys.decision(keyCode: 51, flags: 0x8_0000) == .deny)
  }

  @Test func plainOrOtherCombinationsDoNotAnswer() {
    #expect(CardKeys.decision(keyCode: 36, flags: 0) == nil)  // Return while typing
    #expect(CardKeys.decision(keyCode: 36, flags: 0x8_0000 | 0x10_0000) == nil)  // ⌥⌘⏎
    #expect(CardKeys.decision(keyCode: 51, flags: 0x2_0000 | 0x8_0000) == nil)  // ⌥⇧⌫
    #expect(CardKeys.decision(keyCode: 53, flags: 0x8_0000) == nil)  // ⌥Esc: the stop key's
  }

  @Test func textForEachKind() {
    let approval = CardText(kind: .approval, summary: "  Send the email  ")
    #expect(approval.title == "AnyDive needs your approval" && approval.body == "Send the email")
    #expect(approval.allow == "⌥⏎ Allow" && approval.deny == "⌥⌫ Deny")
    let handoff = CardText(kind: .handoff, summary: "Sign in")
    #expect(handoff.title == "Your turn" && handoff.allow == "⌥⏎ Continue")
    #expect(
      CardText(kind: .approval, summary: String(repeating: "a", count: 900)).body.count == 500)
  }

  @Test func countdowns() {
    #expect(CardText.countdown(kind: .approval, remaining: 11.2) == "Denied in 12 s")
    #expect(CardText.countdown(kind: .handoff, remaining: 598.4) == "Waiting for you · 9:59 left")
    #expect(CardText.countdown(kind: .handoff, remaining: -3) == "Waiting for you · 0:00 left")
    #expect(CardText.fraction(remaining: 15, total: 30) == 0.5)
    #expect(CardText.fraction(remaining: 40, total: 30) == 1)
    #expect(CardText.fraction(remaining: 1, total: 0) == 0)
  }

  @Test func cardKindDecodes() throws {
    let handoff = try JSONDecoder().decode(
      ApprovalCard.self,
      from: Data(
        #"{"command_id":"h1","summary":"Sign in","timeout_ms":1000,"kind":"handoff"}"#.utf8))
    #expect(handoff.kind == .handoff)
    let plain = try JSONDecoder().decode(
      ApprovalCard.self, from: Data(#"{"command_id":"c1","summary":"Send","timeout_ms":1000}"#.utf8)
    )
    #expect(plain.kind == nil)
  }
}
