// Screen capture with ScreenCaptureKit (A-3.2): one display, capped rate, exclusions applied at
// capture time so excluded content never leaves the machine (C-8, DR-6). Frames stay in memory
// (D-11).

import AppKit
import CoreMedia
import Foundation
import ScreenCaptureKit
import ShimKit

/// Runs at most one SCStream and answers still-image requests with the same exclusions.
final class Capture: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
  private let lock = NSLock()
  private var stream: SCStream?
  private var params: CaptureStartParams?
  private var display: DisplayInfo?
  private var gate = FrameGate(maxFps: 4)
  private var refreshTimer: DispatchSourceTimer?
  private var launchObserver: NSObjectProtocol?
  private let frames = DispatchQueue(label: "anydive.capture.frames")
  private let refreshQueue = DispatchQueue(label: "anydive.capture.refresh")
  private let onFrame: (FrameNotice, Data?) -> Void
  private let onError: (CaptureErrorNotice) -> Void

  init(
    onFrame: @escaping (FrameNotice, Data?) -> Void,
    onError: @escaping (CaptureErrorNotice) -> Void
  ) {
    self.onFrame = onFrame
    self.onError = onError
  }

  /// Starts capturing, replacing any running capture.
  func start(_ params: CaptureStartParams) throws -> CaptureStartResult {
    stop()
    guard CGPreflightScreenCaptureAccess() else {
      throw ShimError.permissionMissing("Screen Recording is not granted")
    }
    let display = try Displays.find(params.display)
    let content = try Self.shareableContent()
    let filter = try Self.filter(content: content, display: display, params: params)
    let config = SCStreamConfiguration()
    config.width = display.widthPixels
    config.height = display.heightPixels
    config.minimumFrameInterval = CMTime(
      seconds: 1 / max(params.maxFps, 0.1), preferredTimescale: 600)
    config.pixelFormat = kCVPixelFormatType_32BGRA
    config.showsCursor = false
    config.queueDepth = 3
    let stream = SCStream(filter: filter, configuration: config, delegate: self)
    try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: frames)
    try Self.wait { done in stream.startCapture(completionHandler: done) }
    lock.lock()
    self.stream = stream
    self.params = params
    self.display = display
    self.gate = FrameGate(maxFps: params.maxFps)
    lock.unlock()
    scheduleRefresh(fast: !(params.excludeWindows ?? []).isEmpty)
    return CaptureStartResult(
      display: display.id, width: display.widthPixels, height: display.heightPixels,
      scale: display.scale)
  }

  /// Stops capturing. Safe to call when nothing runs.
  func stop() {
    lock.lock()
    let stream = self.stream
    self.stream = nil
    self.params = nil
    refreshTimer?.cancel()
    refreshTimer = nil
    if let launchObserver {
      NSWorkspace.shared.notificationCenter.removeObserver(launchObserver)
    }
    launchObserver = nil
    lock.unlock()
    if let stream { try? Self.wait { done in stream.stopCapture(completionHandler: done) } }
  }

  /// Re-reads windows and apps and updates the running filter.
  func refreshFilter() {
    lock.lock()
    let stream = self.stream
    let params = self.params
    let display = self.display
    lock.unlock()
    guard let stream, let params, let display else { return }
    do {
      let filter = try Self.filter(
        content: try Self.shareableContent(), display: display, params: params)
      stream.updateContentFilter(filter) { _ in }
    } catch {
      onError(CaptureErrorNotice(code: "target_error", detail: "filter refresh: \(error)"))
    }
  }

  /// A still image of `rect` (display points) at native resolution, with the capture's
  /// exclusions (or only the helper's own windows excluded when no capture runs).
  func still(display: DisplayInfo, rect: Rect) throws -> CGImage {
    guard CGPreflightScreenCaptureAccess() else {
      throw ShimError.permissionMissing("Screen Recording is not granted")
    }
    lock.lock()
    let params = self.params ?? CaptureStartParams(maxFps: 1)
    lock.unlock()
    let filter = try Self.filter(
      content: try Self.shareableContent(), display: display, params: params)
    let config = SCStreamConfiguration()
    config.sourceRect = CGRect(x: rect.x, y: rect.y, width: rect.width, height: rect.height)
    config.width = max(1, Int((rect.width * display.scale).rounded()))
    config.height = max(1, Int((rect.height * display.scale).rounded()))
    config.showsCursor = false
    let semaphore = DispatchSemaphore(value: 0)
    var image: CGImage?
    var failure: Error?
    SCScreenshotManager.captureImage(contentFilter: filter, configuration: config) { got, error in
      image = got
      failure = error
      semaphore.signal()
    }
    guard semaphore.wait(timeout: .now() + 10) == .success else {
      throw ShimError.target("still image timed out")
    }
    guard let image else { throw ShimError.target("still image: \(String(describing: failure))") }
    return image
  }

  // MARK: SCStreamOutput

  func stream(
    _ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
    of type: SCStreamOutputType
  ) {
    guard type == .screen, sampleBuffer.isValid, Self.isComplete(sampleBuffer),
      let pixels = sampleBuffer.imageBuffer
    else { return }
    let now = DispatchTime.now().uptimeNanoseconds
    lock.lock()
    let admitted = gate.admit(nowNs: now)
    let display = self.display
    let format = params?.format ?? .png
    lock.unlock()
    guard admitted, let display else { return }
    guard let bgra = Self.packed(pixels) else { return }
    let width = CVPixelBufferGetWidth(pixels)
    let height = CVPixelBufferGetHeight(pixels)
    let data: String?
    switch format {
    case .binary: data = nil
    case .raw: data = bgra.base64EncodedString()
    case .png:
      let png = ImageCoding.image(bgra: bgra, width: width, height: height)
        .flatMap(ImageCoding.png)
      guard let png else { return }
      data = png.base64EncodedString()
    }
    onFrame(
      FrameNotice(
        display: display.id, capturedAtNs: now, width: width, height: height, format: format,
        ageNs: DispatchTime.now().uptimeNanoseconds - now, data: data),
      format == .binary ? bgra : nil)
  }

  /// A packed copy of a pixel buffer, so the buffer goes back to the stream at once.
  private static func packed(_ pixels: CVPixelBuffer) -> Data? {
    CVPixelBufferLockBaseAddress(pixels, .readOnly)
    defer { CVPixelBufferUnlockBaseAddress(pixels, .readOnly) }
    guard let base = CVPixelBufferGetBaseAddress(pixels) else { return nil }
    return ImageCoding.packBGRA(
      base: base, bytesPerRow: CVPixelBufferGetBytesPerRow(pixels),
      width: CVPixelBufferGetWidth(pixels), height: CVPixelBufferGetHeight(pixels))
  }

  // MARK: SCStreamDelegate

  func stream(_ stream: SCStream, didStopWithError error: Error) {
    lock.lock()
    if self.stream === stream { self.stream = nil }
    lock.unlock()
    onError(CaptureErrorNotice(code: Self.code(for: error), detail: "\(error)"))
  }

  // MARK: Helpers

  private func scheduleRefresh(fast: Bool) {
    let timer = DispatchSource.makeTimerSource(queue: refreshQueue)
    let interval: DispatchTimeInterval = fast ? .milliseconds(500) : .seconds(1)
    timer.schedule(deadline: .now() + interval, repeating: interval)
    timer.setEventHandler { [weak self] in self?.refreshFilter() }
    let observer = NSWorkspace.shared.notificationCenter.addObserver(
      forName: NSWorkspace.didLaunchApplicationNotification, object: nil, queue: nil
    ) { [weak self] _ in self?.refreshQueue.async { self?.refreshFilter() } }
    lock.lock()
    refreshTimer = timer
    launchObserver = observer
    lock.unlock()
    timer.resume()
  }

  private static func isComplete(_ sampleBuffer: CMSampleBuffer) -> Bool {
    guard
      let attachments = CMSampleBufferGetSampleAttachmentsArray(
        sampleBuffer, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
      let raw = attachments.first?[.status] as? Int
    else { return false }
    return SCFrameStatus(rawValue: raw) == .complete
  }

  private static func code(for error: Error) -> String {
    let nsError = error as NSError
    if nsError.domain == SCStreamErrorDomain,
      nsError.code == SCStreamError.userDeclined.rawValue
    {
      return "permission_missing"
    }
    return "target_error"
  }

  static func filter(content: SCShareableContent, display: DisplayInfo, params: CaptureStartParams)
    throws -> SCContentFilter
  {
    guard let scDisplay = content.displays.first(where: { String($0.displayID) == display.id })
    else { throw ShimError.target("display \(display.id) not capturable") }
    let plan = planExclusions(
      apps: content.applications.map {
        AppRef(pid: $0.processID, name: $0.applicationName, bundleID: $0.bundleIdentifier)
      },
      windows: content.windows.map {
        WindowRef(id: $0.windowID, title: $0.title, pid: $0.owningApplication?.processID ?? -1)
      },
      excludeApps: params.excludeApps ?? [], excludeWindows: params.excludeWindows ?? [],
      ownPID: ProcessInfo.processInfo.processIdentifier,
      companionPIDs: companionPIDs(among: content.applications.map(\.processID)))
    if plan.needsWindowFilter {
      // Include-list: apps launched after this filter stay invisible until the next refresh,
      // so an excluded app can never leak in between.
      return SCContentFilter(
        display: scDisplay,
        including: content.applications.filter { !plan.excludedPIDs.contains($0.processID) },
        exceptingWindows: content.windows.filter { plan.excludedWindowIDs.contains($0.windowID) })
    }
    return SCContentFilter(
      display: scDisplay,
      excludingApplications: content.applications.filter {
        plan.excludedPIDs.contains($0.processID)
      },
      exceptingWindows: [])
  }

  /// Other processes running this same binary, such as `anydive-shim --voice` (ADR-0014).
  static func companionPIDs(among pids: [pid_t]) -> Set<Int32> {
    let own = getpid()
    guard let mine = executablePath(of: own) else { return [] }
    return Set(pids.filter { $0 != own && executablePath(of: $0) == mine })
  }

  private static func executablePath(of pid: pid_t) -> String? {
    var buffer = [CChar](repeating: 0, count: Int(MAXPATHLEN) * 4)
    guard proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 else { return nil }
    return String(cString: buffer)
  }

  static func shareableContent() throws -> SCShareableContent {
    let semaphore = DispatchSemaphore(value: 0)
    var content: SCShareableContent?
    var failure: Error?
    SCShareableContent.getExcludingDesktopWindows(false, onScreenWindowsOnly: false) {
      got, error in
      content = got
      failure = error
      semaphore.signal()
    }
    guard semaphore.wait(timeout: .now() + 10) == .success else {
      throw ShimError.target("listing shareable content timed out")
    }
    guard let content else {
      if let failure, code(for: failure) == "permission_missing" {
        throw ShimError.permissionMissing("\(failure)")
      }
      throw ShimError.target("listing shareable content: \(String(describing: failure))")
    }
    return content
  }

  static func wait(_ body: (@escaping (Error?) -> Void) -> Void) throws {
    let semaphore = DispatchSemaphore(value: 0)
    var failure: Error?
    body { error in
      failure = error
      semaphore.signal()
    }
    guard semaphore.wait(timeout: .now() + 10) == .success else {
      throw ShimError.target("capture call timed out")
    }
    if let failure { throw ShimError(code: code(for: failure), detail: "\(failure)") }
  }
}
