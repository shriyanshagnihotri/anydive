import Proto
import ShimKit
import Testing

/// A synthetic accessibility node.
final class FakeNode {
  let role: String
  let subrole: String?
  let label: String?
  let value: String?
  let frame: Rect?
  let flags: NodeFlags
  let children: [FakeNode]

  init(
    _ role: String, subrole: String? = nil, label: String? = nil, value: String? = nil,
    frame: Rect? = nil, flags: NodeFlags = NodeFlags(), children: [FakeNode] = []
  ) {
    self.role = role
    self.subrole = subrole
    self.label = label
    self.value = value
    self.frame = frame
    self.flags = flags
    self.children = children
  }
}

/// Reads FakeNodes and records which values were read.
final class FakeSource: AXNodeSource {
  var valueReads: [String] = []

  func role(of node: FakeNode) -> String? { node.role }
  func subrole(of node: FakeNode) -> String? { node.subrole }
  func label(of node: FakeNode) -> String? { node.label }
  func value(of node: FakeNode) -> String? {
    valueReads.append(node.label ?? node.role)
    return node.value
  }
  func frame(of node: FakeNode) -> Rect? { node.frame }
  func flags(of node: FakeNode) -> NodeFlags { node.flags }
  func children(of node: FakeNode) -> [FakeNode] { node.children }
}

@Suite struct AXTreeTests {
  let source = FakeSource()
  let window = FakeNode(
    "AXWindow", label: "Login", frame: Rect(x: 100, y: 100, width: 400, height: 300),
    children: [
      FakeNode(
        "AXTextField", label: "User", value: "alice",
        frame: Rect(x: 120, y: 120, width: 200, height: 20), flags: NodeFlags(focused: true)),
      FakeNode(
        "AXTextField", subrole: "AXSecureTextField", label: "Password", value: "hunter2",
        frame: Rect(x: 120, y: 150, width: 200, height: 20)),
      FakeNode(
        "AXButton", label: "Sign in", frame: Rect(x: 120, y: 350, width: 80, height: 20),
        flags: NodeFlags(enabled: false)),
    ])

  func builder(region: Rect? = nil, maxNodes: Int? = nil) -> TreeBuilder<FakeSource> {
    TreeBuilder(
      source: source, region: region, limits: TreeLimits(maxNodes: maxNodes),
      toLocal: { Rect(x: $0.x - 100, y: $0.y, width: $0.width, height: $0.height) })
  }

  @Test func secureFieldIsMarkedAndNeverRead() throws {
    let result = builder().tree(root: window, query: nil)
    let password = try #require(result.nodes.first?.children?[1])
    #expect(password.states == ["secure"])
    #expect(password.value == nil)
    #expect(!source.valueReads.contains("Password"))
    let text = builder().text(root: window, contains: nil).text
    #expect(!text.contains("hunter2"))
    #expect(!source.valueReads.contains("Password"))
  }

  @Test func reportsCompactFieldsInLocalPoints() throws {
    let root = try #require(builder().tree(root: window, query: nil).nodes.first)
    #expect(root.role == "AXWindow" && root.name == "Login")
    #expect(root.bounds == Region(x: 0, y: 100, width: 400, height: 300))
    let user = try #require(root.children?.first)
    #expect(user.value == "alice" && user.states == ["focused"])
    #expect(root.children?.last?.states == ["disabled"])
  }

  @Test func prunesNodesOutsideRegion() throws {
    let region = Rect(x: 110, y: 110, width: 300, height: 30)
    let root = try #require(builder(region: region).tree(root: window, query: nil).nodes.first)
    #expect(root.children?.map(\.name) == ["User"])
  }

  @Test func capsNodeCountAndFlagsTruncation() {
    let result = builder(maxNodes: 2).tree(root: window, query: nil)
    #expect(result.truncated)
    #expect(result.nodes.first?.children?.count == 1)
  }

  @Test func queryReturnsMatchingSubtrees() {
    let result = builder().tree(root: window, query: InspectQuery(role: "AXButton", name: "SIGN"))
    #expect(result.nodes.map(\.name) == ["Sign in"])
    #expect(builder().tree(root: window, query: InspectQuery(name: "nothing")).nodes.isEmpty)
  }

  @Test func textCollectsLabelsAndValues() {
    let text = builder().text(root: window, contains: "ali").text
    #expect(text == "alice")
  }
}
