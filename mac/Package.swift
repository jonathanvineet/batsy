// swift-tools-version:5.10
// Batsy for Mac: a menu bar app that gives Batsy (on the Fedora laptop) eyes, ears and hands on this Mac.
// Build and install: ./build.sh install
import PackageDescription

let package = Package(
    name: "BatsyMac",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "BatsyMac", path: "Sources/BatsyMac",
                          linkerSettings: [.linkedFramework("Carbon")]),
    ]
)
