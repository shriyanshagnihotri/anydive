// swift-tools-version:5.9
// AnyDive macOS shim (A-3). Speaks contract C-5 over stdin/stdout.
// Proto holds the generated contract types (A-1.2); do not edit Sources/Proto by hand.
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
        .executableTarget(name: "AnyDiveShim", dependencies: ["Proto"], path: "Sources/AnyDiveShim"),
        .testTarget(name: "AnyDiveShimTests", dependencies: ["AnyDiveShim"], path: "Tests/AnyDiveShimTests"),
        .testTarget(name: "ProtoTests", dependencies: ["Proto"], path: "Tests/ProtoTests"),
    ]
)
