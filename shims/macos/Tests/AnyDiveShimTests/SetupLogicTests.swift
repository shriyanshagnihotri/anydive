import Testing

@testable import ShimKit

@Test func appBundleTakesOutermostApp() {
  #expect(
    appBundle(
      fromExecutablePath:
        "/Applications/Foo.app/Contents/Frameworks/Foo Helper.app/Contents/MacOS/Foo Helper")
      == "/Applications/Foo.app")
  #expect(appBundle(fromExecutablePath: "/bin/zsh") == nil)
}

@Test func responsibleAppIsClosestToLaunchd() {
  let chain = [
    "/repo/bin/anydive-shim", "/repo/bin/anydive-executor", "/bin/zsh",
    "/System/Applications/Utilities/Terminal.app/Contents/MacOS/Terminal",
  ]
  #expect(responsibleApp(ancestors: chain) == "/System/Applications/Utilities/Terminal.app")
  #expect(responsibleApp(ancestors: ["/bin/zsh", "/usr/sbin/sshd"]) == nil)
}

@Test func setupWalksAccessibilityThenScreenRecording() {
  #expect(SetupPermission.allCases == [.accessibility, .screenRecording])
  #expect(SetupPermission.screenRecording.settingsURL.hasSuffix("Privacy_ScreenCapture"))
  let state = Permissions(
    screenRecording: false, accessibility: true, inputMonitoring: false, postEvents: true)
  #expect(SetupPermission.accessibility.granted(in: state))
  #expect(!SetupPermission.screenRecording.granted(in: state))
}
