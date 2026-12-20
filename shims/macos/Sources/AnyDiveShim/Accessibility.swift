// AXUIElement-backed readback for `inspect` (A-3.5). Never reads the value of a secure field.

import AppKit
import ApplicationServices
import Foundation
import Proto
import ShimKit

/// Reads attributes of live AXUIElements.
struct LiveAXSource: AXNodeSource {
  func role(of node: AXUIElement) -> String? { string(node, kAXRoleAttribute) }

  func subrole(of node: AXUIElement) -> String? { string(node, kAXSubroleAttribute) }

  func label(of node: AXUIElement) -> String? {
    for attribute in [kAXTitleAttribute, kAXDescriptionAttribute, "AXLabel", kAXHelpAttribute] {
      if let text = string(node, attribute), !text.isEmpty { return text }
    }
    return nil
  }

  func value(of node: AXUIElement) -> String? {
    // Callers never reach here for secure nodes; check again so no path can read one.
    if isSecure(role: role(of: node), subrole: subrole(of: node)) { return nil }
    guard let raw = copy(node, kAXValueAttribute) else { return nil }
    if let text = raw as? String { return text }
    if let number = raw as? NSNumber { return number.stringValue }
    if let attributed = raw as? NSAttributedString { return attributed.string }
    return nil
  }

  func frame(of node: AXUIElement) -> Rect? {
    guard let position = copy(node, kAXPositionAttribute), let size = copy(node, kAXSizeAttribute)
    else { return nil }
    var point = CGPoint.zero
    var extent = CGSize.zero
    // swift-format-ignore: NeverForceUnwrap
    guard AXValueGetValue(position as! AXValue, .cgPoint, &point),
      AXValueGetValue(size as! AXValue, .cgSize, &extent)
    else { return nil }
    return Rect(
      x: Double(point.x), y: Double(point.y), width: Double(extent.width),
      height: Double(extent.height))
  }

  func flags(of node: AXUIElement) -> NodeFlags {
    let checked: Bool
    if role(of: node) == "AXCheckBox" || role(of: node) == "AXRadioButton" {
      checked = (copy(node, kAXValueAttribute) as? NSNumber)?.intValue == 1
    } else {
      checked = false
    }
    return NodeFlags(
      enabled: bool(node, kAXEnabledAttribute) ?? true,
      focused: bool(node, kAXFocusedAttribute) ?? false,
      selected: bool(node, kAXSelectedAttribute) ?? false,
      checked: checked,
      expanded: bool(node, kAXExpandedAttribute) ?? false)
  }

  func children(of node: AXUIElement) -> [AXUIElement] {
    (copy(node, kAXChildrenAttribute) as? [AXUIElement]) ?? []
  }

  private func copy(_ node: AXUIElement, _ attribute: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(node, attribute as CFString, &value) == .success else {
      return nil
    }
    return value
  }

  private func string(_ node: AXUIElement, _ attribute: String) -> String? {
    copy(node, attribute) as? String
  }

  private func bool(_ node: AXUIElement, _ attribute: String) -> Bool? {
    (copy(node, attribute) as? NSNumber)?.boolValue
  }
}

/// Answers `inspect` requests.
final class Inspector: @unchecked Sendable {
  private let capture: Capture

  init(capture: Capture) {
    self.capture = capture
  }

  func inspect(_ params: InspectParams) throws -> InspectResult {
    let display = try Displays.find(params.display)
    let globalRegion = params.region.map {
      Rect(x: display.x + $0.x, y: display.y + $0.y, width: $0.width, height: $0.height)
    }
    switch params.kind {
    case .accessibility, .text:
      guard AXIsProcessTrusted() else {
        throw ShimError.permissionMissing("Accessibility is not granted")
      }
      let root = try Self.root(at: globalRegion)
      let builder = TreeBuilder(
        source: LiveAXSource(), region: globalRegion,
        limits: TreeLimits(maxNodes: params.maxNodes), toLocal: display.toLocal)
      if params.kind == .text {
        let result = builder.text(root: root, contains: params.query?.text)
        return InspectResult(
          kind: .text, payload: try JSONValue(encoding: TextPayload(text: result.text)),
          truncated: result.truncated)
      }
      let result = builder.tree(root: root, query: params.query)
      return InspectResult(
        kind: .accessibility, payload: try JSONValue(encoding: TreePayload(nodes: result.nodes)),
        truncated: result.truncated)
    case .still:
      let rect =
        params.region
        ?? Rect(x: 0, y: 0, width: display.widthPoints, height: display.heightPoints)
      let image = try capture.still(display: display, rect: rect)
      guard let png = ImageCoding.png(image) else { throw ShimError.target("png encoding failed") }
      let payload = StillPayload(
        region: rect.region, image: Image(format: .png, data: png.base64EncodedString()))
      return InspectResult(
        kind: .still, payload: try JSONValue(encoding: payload), truncated: false)
    case .dom:
      throw ShimError.unsupported("dom readback is browser-only")
    }
  }

  /// The window under the region's centre, else the focused window of the frontmost app.
  private static func root(at region: Rect?) throws -> AXUIElement {
    let systemWide = AXUIElementCreateSystemWide()
    AXUIElementSetMessagingTimeout(systemWide, 0.5)
    if let region {
      let center = region.center
      var hit: AXUIElement?
      if AXUIElementCopyElementAtPosition(systemWide, Float(center.x), Float(center.y), &hit)
        == .success, let hit
      {
        return window(containing: hit) ?? hit
      }
    }
    if let app = element(systemWide, kAXFocusedApplicationAttribute) {
      AXUIElementSetMessagingTimeout(app, 0.5)
      return element(app, kAXFocusedWindowAttribute) ?? app
    }
    if let frontmost = NSWorkspace.shared.frontmostApplication {
      let app = AXUIElementCreateApplication(frontmost.processIdentifier)
      AXUIElementSetMessagingTimeout(app, 0.5)
      return element(app, kAXFocusedWindowAttribute) ?? app
    }
    throw ShimError.target("no focused application")
  }

  private static func window(containing node: AXUIElement) -> AXUIElement? {
    var current: AXUIElement? = node
    var hops = 0
    while let element = current, hops < 64 {
      var role: CFTypeRef?
      AXUIElementCopyAttributeValue(element, kAXRoleAttribute as CFString, &role)
      if (role as? String) == kAXWindowRole { return element }
      current = Self.element(element, kAXParentAttribute)
      hops += 1
    }
    return nil
  }

  private static func element(_ node: AXUIElement, _ attribute: String) -> AXUIElement? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(node, attribute as CFString, &value) == .success,
      let value, CFGetTypeID(value) == AXUIElementGetTypeID()
    else { return nil }
    // swift-format-ignore: NeverForceUnwrap
    return (value as! AXUIElement)
  }
}
