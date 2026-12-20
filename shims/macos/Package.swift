// swift-tools-version:5.9
// AnyDive macOS shim (A-3). Speaks contract C-5 over stdin/stdout (ADR-0006).
// Proto holds the generated contract types (A-1.2); do not edit Sources/Proto by hand.
// ShimKit holds the logic that needs no OS permission, so it can be unit tested in CI.
import PackageDescription

let package = Package(
    name: "AnyDiveShim",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "anydive-shim", targets: ["AnyDiveShim"]),
        .library(name: "Proto", targets: ["Proto"]),
    ],
    targets: [
        .target(name: "Proto", path: "Sources/Proto"),
        .target(name: "ShimKit", dependencies: ["Proto"], path: "Sources/ShimKit"),
        .executableTarget(
            name: "AnyDiveShim", dependencies: ["ShimKit", "Proto"], path: "Sources/AnyDiveShim"),
        .testTarget(
            name: "AnyDiveShimTests", dependencies: ["ShimKit", "Proto"],
            path: "Tests/AnyDiveShimTests"),
        .testTarget(name: "ProtoTests", dependencies: ["Proto"], path: "Tests/ProtoTests"),
    ]
)
