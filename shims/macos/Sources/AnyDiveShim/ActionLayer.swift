// Animated view of the command about to run (ADR-0013): a ghost pointer that glides to the
// target, click ripples, a drag path, a scroll mark, a fading trail and a caption pill next to
// the pointer. Core Animation only; it lives in the overlay window, so it is click-through and
// excluded from capture like the rest of the overlay.

import AppKit
import QuartzCore
import ShimKit

/// A layer-hosting view drawn above OverlayView. Every method must run on the main thread.
final class ActionView: NSView {
  private let root = CALayer()
  private let ghost = CAShapeLayer()
  private let pill = CALayer()
  private let pillText = CATextLayer()
  private let frameRing = CAShapeLayer()
  private let windowTag = CALayer()
  private let windowTagText = CATextLayer()
  private var ghostAt: OverlayPoint?
  private var hideWork: DispatchWorkItem?
  private var captionWork: DispatchWorkItem?

  private static let deepBlue = CGColor(
    srgbRed: BrandColor.deepBlue.red, green: BrandColor.deepBlue.green,
    blue: BrandColor.deepBlue.blue, alpha: 1)
  private static let cyan = CGColor(
    srgbRed: BrandColor.cyanGlow.red, green: BrandColor.cyanGlow.green,
    blue: BrandColor.cyanGlow.blue, alpha: 1)
  private static let ease = CAMediaTimingFunction(controlPoints: 0.2, 0.8, 0.2, 1)

  override init(frame: NSRect) {
    super.init(frame: frame)
    // Layer-hosting: the view never draws; geometry is flipped so points match display points.
    layer = root
    wantsLayer = true
    root.isGeometryFlipped = true
    root.masksToBounds = false
    setUpOutline()
    setUpGhost()
    setUpPill()
  }

  @available(*, unavailable)
  required init?(coder: NSCoder) { nil }

  override func hitTest(_ point: NSPoint) -> NSView? { nil }

  /// Sets the backing scale for crisp text after the window moves to a screen.
  func setScale(_ scale: CGFloat) {
    pillText.contentsScale = scale
    windowTagText.contentsScale = scale
    root.contentsScale = scale
  }

  /// Animates one action. `pointer` is the real pointer in display points, the start of the
  /// first glide.
  func show(_ action: OverlayAction, pointer: OverlayPoint?) {
    CATransaction.begin()
    defer { CATransaction.commit() }
    let points = action.points ?? []
    let start = ghostAt ?? pointer ?? points.first
    var anchor = ghostAt ?? pointer
    switch action.kind {
    case "move", "click", "scroll":
      if let target = points.first, let start {
        let travel = ActionPlan.travelTime(from: start, to: target)
        glide(from: start, to: target, duration: travel)
        if action.kind == "click" {
          ripple(
            at: target, count: ActionPlan.ripples(for: action),
            after: travel * 0.7, secondary: action.button == "right")
        }
        if action.kind == "scroll" {
          scrollMark(at: target, dx: action.dx ?? 0, dy: action.dy ?? 0, after: travel)
        }
        anchor = target
      }
    case "drag":
      if points.count >= 2, let start {
        let lead = ActionPlan.travelTime(from: start, to: points[0])
        glide(from: start, to: points[0], duration: lead)
        dragPath(from: points[0], to: points[1])
        glide(from: points[0], to: points[1], duration: 0.3, after: lead)
        anchor = points[1]
      }
    default:
      break
    }
    caption(ActionPlan.clippedCaption(action.caption), near: anchor)
    scheduleHide()
  }

  /// Removes everything at once.
  func clear() {
    hideWork?.cancel()
    captionWork?.cancel()
    ghost.opacity = 0
    pill.opacity = 0
    frameRing.opacity = 0
    windowTag.opacity = 0
    ghostAt = nil
  }

  // MARK: Action window outline

  private func setUpOutline() {
    frameRing.fillColor = nil
    frameRing.strokeColor = Self.cyan
    frameRing.lineWidth = 3
    frameRing.shadowColor = Self.cyan
    frameRing.shadowOpacity = 0.9
    frameRing.shadowRadius = 10
    frameRing.shadowOffset = .zero
    frameRing.opacity = 0
    frameRing.zPosition = 1
    root.addSublayer(frameRing)
    windowTag.backgroundColor = Self.deepBlue.copy(alpha: 0.92)
    windowTag.borderColor = Self.cyan
    windowTag.borderWidth = 1
    windowTag.cornerRadius = 9
    windowTag.opacity = 0
    windowTag.zPosition = 2
    windowTagText.font = NSFont.systemFont(ofSize: 12, weight: .semibold)
    windowTagText.fontSize = 12
    windowTagText.foregroundColor = CGColor(gray: 1, alpha: 1)
    windowTagText.alignmentMode = .center
    windowTagText.truncationMode = .end
    windowTag.addSublayer(windowTagText)
    root.addSublayer(windowTag)
  }

  /// Outlines the action window (display points) with its name above it; nil hides it.
  func outline(_ rect: CGRect?, label: String) {
    guard let rect, rect.width > 4, rect.height > 4 else {
      fadeOut(frameRing, duration: 0.3)
      fadeOut(windowTag, duration: 0.3)
      return
    }
    let ring = rect.insetBy(dx: -3, dy: -3)
    frameRing.path = CGPath(roundedRect: ring, cornerWidth: 11, cornerHeight: 11, transform: nil)
    frameRing.removeAnimation(forKey: "fade")
    frameRing.opacity = 0.9
    guard !label.isEmpty else {
      fadeOut(windowTag, duration: 0.3)
      return
    }
    let font = NSFont.systemFont(ofSize: 12, weight: .semibold)
    let width = min(ceil((label as NSString).size(withAttributes: [.font: font]).width) + 22, 420)
    let height = 22.0
    // Above the window's top-left corner, or just inside it when there is no room above.
    let y = ring.minY - height - 4 >= 0 ? ring.minY - height - 4 : ring.minY + 6
    let x = min(max(ring.minX, 4), max(bounds.width - width - 4, 4))
    windowTagText.string = label
    windowTag.frame = CGRect(x: x, y: y, width: width, height: height)
    windowTagText.frame = CGRect(x: 6, y: 4, width: width - 12, height: 16)
    windowTag.removeAnimation(forKey: "fade")
    windowTag.opacity = 1
  }

  // MARK: Ghost pointer

  private func setUpGhost() {
    // An arrow cursor 22 points tall with its tip at the layer origin.
    let path = CGMutablePath()
    path.move(to: .zero)
    path.addLine(to: CGPoint(x: 0, y: 20))
    path.addLine(to: CGPoint(x: 5.2, y: 15.4))
    path.addLine(to: CGPoint(x: 8.8, y: 23))
    path.addLine(to: CGPoint(x: 12, y: 21.6))
    path.addLine(to: CGPoint(x: 8.4, y: 14.2))
    path.addLine(to: CGPoint(x: 15, y: 14.2))
    path.closeSubpath()
    ghost.path = path
    ghost.fillColor = Self.deepBlue
    ghost.strokeColor = Self.cyan
    ghost.lineWidth = 1.6
    ghost.lineJoin = .round
    ghost.shadowColor = Self.cyan
    ghost.shadowOpacity = 0.9
    ghost.shadowRadius = 6
    ghost.shadowOffset = .zero
    ghost.bounds = CGRect(x: 0, y: 0, width: 16, height: 24)
    ghost.anchorPoint = .zero
    ghost.opacity = 0
    ghost.zPosition = 10
    root.addSublayer(ghost)
  }

  private func glide(
    from: OverlayPoint, to: OverlayPoint, duration: Double, after delay: Double = 0
  ) {
    let begin = CGPoint(x: from.x, y: from.y)
    let end = CGPoint(x: to.x, y: to.y)
    ghost.removeAnimation(forKey: "fade")
    ghost.opacity = 0.95
    ghost.position = end
    let move = CABasicAnimation(keyPath: "position")
    move.fromValue = NSValue(point: begin)
    move.toValue = NSValue(point: end)
    move.duration = duration
    move.timingFunction = Self.ease
    move.beginTime = CACurrentMediaTime() + delay
    move.fillMode = .backwards
    ghost.add(move, forKey: delay > 0 ? "glide2" : "glide")
    trail(from: begin, to: end, after: delay, duration: duration)
    ghostAt = to
  }

  private func trail(from: CGPoint, to: CGPoint, after delay: Double, duration: Double) {
    guard hypot(to.x - from.x, to.y - from.y) > 4 else { return }
    let line = CAShapeLayer()
    let path = CGMutablePath()
    path.move(to: from)
    path.addLine(to: to)
    line.path = path
    line.strokeColor = Self.cyan
    line.lineWidth = 3
    line.lineCap = .round
    line.fillColor = nil
    line.opacity = 0
    line.shadowColor = Self.cyan
    line.shadowOpacity = 0.7
    line.shadowRadius = 4
    line.shadowOffset = .zero
    let draw = CABasicAnimation(keyPath: "strokeEnd")
    draw.fromValue = 0
    draw.toValue = 1
    draw.duration = duration
    draw.timingFunction = Self.ease
    let fade = CAKeyframeAnimation(keyPath: "opacity")
    fade.values = [0.7, 0.7, 0]
    fade.keyTimes = [0, NSNumber(value: duration / (duration + 0.5)), 1]
    fade.duration = duration + 0.5
    let group = CAAnimationGroup()
    group.animations = [draw, fade]
    group.duration = duration + 0.5
    group.beginTime = CACurrentMediaTime() + delay
    addTransient(line, animation: group)
  }

  // MARK: Click, drag and scroll marks

  private func ripple(at point: OverlayPoint, count: Int, after delay: Double, secondary: Bool) {
    for index in 0..<count {
      let ring = CAShapeLayer()
      let radius = 22.0
      ring.path = CGPath(
        ellipseIn: CGRect(x: -radius, y: -radius, width: radius * 2, height: radius * 2),
        transform: nil)
      ring.position = CGPoint(x: point.x, y: point.y)
      ring.fillColor = Self.cyan.copy(alpha: 0.18)
      ring.strokeColor = secondary ? Self.deepBlue : Self.cyan
      ring.lineWidth = 3
      ring.opacity = 0
      let scale = CABasicAnimation(keyPath: "transform.scale")
      scale.fromValue = 0.25
      scale.toValue = 1.4
      let fade = CABasicAnimation(keyPath: "opacity")
      fade.fromValue = 1
      fade.toValue = 0
      let group = CAAnimationGroup()
      group.animations = [scale, fade]
      group.duration = 0.5
      group.timingFunction = CAMediaTimingFunction(name: .easeOut)
      group.beginTime = CACurrentMediaTime() + delay + Double(index) * 0.13
      addTransient(ring, animation: group)
    }
  }

  private func dragPath(from: OverlayPoint, to: OverlayPoint) {
    let line = CAShapeLayer()
    let path = CGMutablePath()
    path.move(to: CGPoint(x: from.x, y: from.y))
    path.addLine(to: CGPoint(x: to.x, y: to.y))
    line.path = path
    line.strokeColor = Self.cyan
    line.fillColor = nil
    line.lineWidth = 2.5
    line.lineDashPattern = [7, 6]
    line.lineCap = .round
    line.opacity = 0
    let fade = CAKeyframeAnimation(keyPath: "opacity")
    fade.values = [0.9, 0.9, 0]
    fade.keyTimes = [0, 0.7, 1]
    fade.duration = 1.4
    fade.beginTime = CACurrentMediaTime()
    addTransient(line, animation: fade)
  }

  private func scrollMark(at point: OverlayPoint, dx: Int64, dy: Int64, after delay: Double) {
    let direction = ActionPlan.scrollDirection(dx: dx, dy: dy)
    for index in 0..<2 {
      let chevron = CAShapeLayer()
      let path = CGMutablePath()
      // A chevron pointing down (+y), rotated to the scroll direction.
      path.move(to: CGPoint(x: -9, y: -4))
      path.addLine(to: CGPoint(x: 0, y: 5))
      path.addLine(to: CGPoint(x: 9, y: -4))
      chevron.path = path
      chevron.strokeColor = Self.cyan
      chevron.fillColor = nil
      chevron.lineWidth = 3
      chevron.lineCap = .round
      chevron.lineJoin = .round
      chevron.opacity = 0
      let angle = atan2(direction.y, direction.x) - .pi / 2
      chevron.setAffineTransform(CGAffineTransform(rotationAngle: angle))
      let base = CGPoint(
        x: point.x + direction.x * (26 + Double(index) * 12),
        y: point.y + direction.y * (26 + Double(index) * 12))
      chevron.position = base
      let move = CABasicAnimation(keyPath: "position")
      move.fromValue = NSValue(point: base)
      move.toValue = NSValue(
        point: CGPoint(x: base.x + direction.x * 18, y: base.y + direction.y * 18))
      let fade = CAKeyframeAnimation(keyPath: "opacity")
      fade.values = [0, 1, 0]
      fade.keyTimes = [0, 0.3, 1]
      let group = CAAnimationGroup()
      group.animations = [move, fade]
      group.duration = 0.6
      group.beginTime = CACurrentMediaTime() + delay + Double(index) * 0.1
      addTransient(chevron, animation: group)
    }
  }

  /// Adds a layer that removes itself when its animation ends.
  private func addTransient(_ layer: CALayer, animation: CAAnimation) {
    layer.contentsScale = root.contentsScale
    animation.fillMode = .both
    animation.isRemovedOnCompletion = false
    root.addSublayer(layer)
    layer.add(animation, forKey: "life")
    let remaining = animation.beginTime - CACurrentMediaTime() + animation.duration + 0.1
    DispatchQueue.main.asyncAfter(deadline: .now() + max(remaining, 0)) {
      layer.removeFromSuperlayer()
    }
  }

  // MARK: Caption pill

  private func setUpPill() {
    pill.backgroundColor = Self.deepBlue.copy(alpha: 0.92)
    pill.borderColor = Self.cyan
    pill.borderWidth = 1.2
    pill.cornerRadius = 13
    pill.shadowColor = Self.cyan
    pill.shadowOpacity = 0.55
    pill.shadowRadius = 8
    pill.shadowOffset = .zero
    pill.opacity = 0
    pill.zPosition = 11
    pillText.font = NSFont.systemFont(ofSize: 13, weight: .semibold)
    pillText.fontSize = 13
    pillText.foregroundColor = CGColor(gray: 1, alpha: 1)
    pillText.alignmentMode = .center
    pillText.truncationMode = .end
    pill.addSublayer(pillText)
    root.addSublayer(pill)
  }

  private func caption(_ text: String, near anchor: OverlayPoint?) {
    guard !text.isEmpty else { return }
    let font = NSFont.systemFont(ofSize: 13, weight: .semibold)
    let width = ceil((text as NSString).size(withAttributes: [.font: font]).width) + 26
    let height = 26.0
    let point =
      anchor ?? OverlayPoint(x: bounds.width / 2 - width / 2, y: bounds.height - 140)
    let origin = ActionPlan.captionOrigin(
      anchor: point, width: width, height: height, boundsWidth: bounds.width,
      boundsHeight: bounds.height)
    pillText.string = text
    pill.frame = CGRect(x: origin.x, y: origin.y, width: width, height: height)
    pillText.frame = CGRect(x: 0, y: 5, width: width, height: 18)
    pill.removeAnimation(forKey: "fade")
    pill.opacity = 1
    captionWork?.cancel()
    let work = DispatchWorkItem { [weak self] in self?.fadeOut(self?.pill, duration: 0.35) }
    captionWork = work
    DispatchQueue.main.asyncAfter(deadline: .now() + ActionPlan.captionHold, execute: work)
  }

  private func scheduleHide() {
    hideWork?.cancel()
    let work = DispatchWorkItem { [weak self] in
      guard let self else { return }
      self.fadeOut(self.ghost, duration: 0.4)
      self.ghostAt = nil
    }
    hideWork = work
    DispatchQueue.main.asyncAfter(deadline: .now() + ActionPlan.ghostHold, execute: work)
  }

  private func fadeOut(_ layer: CALayer?, duration: Double) {
    guard let layer, layer.opacity > 0 else { return }
    let fade = CABasicAnimation(keyPath: "opacity")
    fade.fromValue = layer.opacity
    fade.toValue = 0
    fade.duration = duration
    layer.opacity = 0
    layer.add(fade, forKey: "fade")
  }
}
