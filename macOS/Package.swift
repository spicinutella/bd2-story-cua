// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "MAAStory",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "MAAStory"),
        .testTarget(name: "MAAStoryTests", dependencies: ["MAAStory"])
    ]
)
