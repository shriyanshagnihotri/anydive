// Accessibility readback (A-3.5): compact UINode trees with a node limit. Secure text fields are
// reported as secure and their value is never read (A-3 brief, C-7).

import Foundation
import Proto

/// Boolean states of one node.
public struct NodeFlags: Equatable, Sendable {
  public var enabled = true
  public var focused = false
  public var selected = false
  public var checked = false
  public var expanded = false

  /// Creates flags.
  public init(
    enabled: Bool = true, focused: Bool = false, selected: Bool = false, checked: Bool = false,
    expanded: Bool = false
  ) {
    self.enabled = enabled
    self.focused = focused
    self.selected = selected
    self.checked = checked
    self.expanded = expanded
  }
}

/// Reads one accessibility tree. The macOS implementation wraps AXUIElement; tests use fakes.
public protocol AXNodeSource {
  associatedtype Node
  /// The AX role, for example AXButton.
  func role(of node: Node) -> String?
  /// The AX subrole, for example AXSecureTextField.
  func subrole(of node: Node) -> String?
  /// Title, description or label.
  func label(of node: Node) -> String?
  /// The value as text. Never called for secure nodes.
  func value(of node: Node) -> String?
  /// Frame in global points.
  func frame(of node: Node) -> Rect?
  /// Enabled, focused and the other states.
  func flags(of node: Node) -> NodeFlags
  /// Child nodes.
  func children(of node: Node) -> [Node]
}

/// Limits for one readback.
public struct TreeLimits: Sendable {
  /// Most nodes returned (C-1 default 200, max 2000).
  public var maxNodes: Int
  /// Most nodes visited while searching for query matches.
  public var maxVisited: Int
  /// Deepest level descended.
  public var maxDepth: Int

  /// Creates limits, clamping `maxNodes` to 1...2000.
  public init(maxNodes: Int?, maxVisited: Int = 20_000, maxDepth: Int = 64) {
    self.maxNodes = min(max(maxNodes ?? 200, 1), 2000)
    self.maxVisited = maxVisited
    self.maxDepth = maxDepth
  }
}

/// True for nodes whose value must never be read.
public func isSecure(role: String?, subrole: String?) -> Bool {
  subrole == "AXSecureTextField" || role == "AXSecureTextField"
}

/// Builds UINode trees from an AXNodeSource.
public final class TreeBuilder<Source: AXNodeSource> {
  let source: Source
  /// Region in global points; nodes with a frame outside it are dropped.
  let region: Rect?
  let limits: TreeLimits
  /// Maps a global frame to display-local points.
  let toLocal: (Rect) -> Rect
  private var emitted = 0
  private var visited = 0
  private(set) var truncated = false

  /// Creates a builder.
  public init(
    source: Source, region: Rect?, limits: TreeLimits, toLocal: @escaping (Rect) -> Rect
  ) {
    self.source = source
    self.region = region
    self.limits = limits
    self.toLocal = toLocal
  }

  /// The `accessibility` payload: the root tree, or the matching subtrees for a query.
  public func tree(root: Source.Node, query: InspectQuery?) -> (
    nodes: [UINode], truncated: Bool
  ) {
    let role = query?.role
    let name = query?.name?.lowercased()
    guard role != nil || name != nil else {
      return (build(root, depth: 0).map { [$0] } ?? [], truncated)
    }
    var matches: [UINode] = []
    search(root, depth: 0) { node in
      if let role, source.role(of: node) != role { return false }
      if let name, !(source.label(of: node)?.lowercased().contains(name) ?? false) { return false }
      if let built = build(node, depth: 0) { matches.append(built) }
      return true
    }
    return (matches, truncated)
  }

  /// The `text` payload: labels and values of visible nodes, one per line.
  public func text(root: Source.Node, contains filter: String?) -> (
    text: String, truncated: Bool
  ) {
    var lines: [String] = []
    let needle = filter?.lowercased()
    search(root, depth: 0) { node in
      let secure = isSecure(role: source.role(of: node), subrole: source.subrole(of: node))
      for piece in [source.label(of: node), secure ? nil : source.value(of: node)] {
        guard let piece, !piece.isEmpty, lines.last != piece else { continue }
        if let needle, !piece.lowercased().contains(needle) { continue }
        if lines.count >= limits.maxNodes {
          truncated = true
          return true
        }
        lines.append(piece)
      }
      return false
    }
    return (lines.joined(separator: "\n"), truncated)
  }

  private func inRegion(_ frame: Rect?) -> Bool {
    guard let region, let frame else { return true }
    return frame.intersects(region)
  }

  /// Depth-first search; `visit` returns true to stop descending below a node.
  private func search(_ node: Source.Node, depth: Int, visit: (Source.Node) -> Bool) {
    guard visited < limits.maxVisited, depth <= limits.maxDepth else {
      truncated = true
      return
    }
    visited += 1
    guard inRegion(source.frame(of: node)) else { return }
    if visit(node) { return }
    for child in source.children(of: node) { search(child, depth: depth + 1, visit: visit) }
  }

  private func build(_ node: Source.Node, depth: Int) -> UINode? {
    let frame = source.frame(of: node)
    guard inRegion(frame) else { return nil }
    guard emitted < limits.maxNodes, depth <= limits.maxDepth else {
      truncated = true
      return nil
    }
    emitted += 1
    let role = source.role(of: node) ?? "AXUnknown"
    let secure = isSecure(role: role, subrole: source.subrole(of: node))
    let flags = source.flags(of: node)
    var states: [String] = []
    if flags.focused { states.append("focused") }
    if !flags.enabled { states.append("disabled") }
    if secure { states.append("secure") }
    if flags.selected { states.append("selected") }
    if flags.checked { states.append("checked") }
    if flags.expanded { states.append("expanded") }
    var result = UINode(
      role: role, name: nonEmpty(source.label(of: node)),
      value: secure ? nil : nonEmpty(source.value(of: node)),
      bounds: frame.map { toLocal($0).region }, states: states.isEmpty ? nil : states)
    var children: [UINode] = []
    for child in source.children(of: node) {
      if emitted >= limits.maxNodes {
        truncated = true
        break
      }
      if let built = build(child, depth: depth + 1) { children.append(built) }
    }
    result.children = children.isEmpty ? nil : children
    return result
  }

  private func nonEmpty(_ text: String?) -> String? {
    guard let text, !text.isEmpty else { return nil }
    return text
  }
}
