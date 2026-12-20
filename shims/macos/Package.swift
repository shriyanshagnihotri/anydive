// swift-tools-version:5.9
// AnyDive macOS shim (A-3). Speaks contract C-5 over stdin/stdout.
import PackageDescription

let package = Package(
    name: "AnyDiveShim",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "anydive-shim", targets: ["AnyDiveShim"]),
    ],
    targets: [
        .executableTarget(name: "AnyDiveShim", path: "Sources/AnyDiveShim"),
        .testTarget(name: "AnyDiveShimTests", dependencies: ["AnyDiveShim"], path: "Tests/AnyDiveShimTests"),
    ]
)
