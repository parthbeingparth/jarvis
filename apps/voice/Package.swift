// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "JarvisVoiceHelper",
    platforms: [.macOS(.v14)],
    dependencies: [],
    targets: [
        .executableTarget(
            name: "JarvisVoiceHelper",
            dependencies: [],
            path: "Sources"
        ),
    ]
)
