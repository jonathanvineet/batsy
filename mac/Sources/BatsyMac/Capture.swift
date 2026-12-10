import AppKit
import ScreenCaptureKit
import Vision

enum CaptureError: LocalizedError {
    case noDisplay, noWindow, cancelled, permission

    var errorDescription: String? {
        switch self {
        case .noDisplay: return "No screen to capture."
        case .noWindow: return "No window to capture."
        case .cancelled: return "Cancelled."
        case .permission: return "Batsy needs Screen Recording: System Settings → Privacy & Security → Screen Recording."
        }
    }
}

/// Screenshots (ScreenCaptureKit), a selected region (screencapture -i), and Apple's on-device text recognition.
enum Capture {
    /// The screen the mouse is on, without Batsy's own windows.
    static func screen() async throws -> CGImage {
        let content: SCShareableContent
        do {
            content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        } catch { throw CaptureError.permission }
        let mouse = NSEvent.mouseLocation
        let ns = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main
        let did = (ns?.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value
            ?? CGMainDisplayID()
        guard let display = content.displays.first(where: { $0.displayID == did }) ?? content.displays.first else {
            throw CaptureError.noDisplay
        }
        let me = ProcessInfo.processInfo.processIdentifier
        let mine = content.applications.filter { $0.processID == me }
        let filter = SCContentFilter(display: display, excludingApplications: mine, exceptingWindows: [])
        let cfg = SCStreamConfiguration()
        let scale = ns?.backingScaleFactor ?? 2
        cfg.width = Int(CGFloat(display.width) * scale)
        cfg.height = Int(CGFloat(display.height) * scale)
        cfg.showsCursor = false
        return try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
    }

    /// The frontmost window of the app in front (not Batsy's).
    static func frontWindow(scale: CGFloat = 2) async throws -> CGImage {
        guard let info = Windows.front() else { throw CaptureError.noWindow }
        let content: SCShareableContent
        do {
            content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        } catch { throw CaptureError.permission }
        guard let w = content.windows.first(where: { $0.windowID == info.id }) else { throw CaptureError.noWindow }
        let filter = SCContentFilter(desktopIndependentWindow: w)
        let cfg = SCStreamConfiguration()
        cfg.width = max(1, Int(w.frame.width * scale))
        cfg.height = max(1, Int(w.frame.height * scale))
        cfg.showsCursor = false
        cfg.ignoreShadowsSingleWindow = true
        return try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
    }

    /// Drag over part of the screen (the system's own selection, like ⌘⇧4). nil if cancelled.
    static func region() async -> CGImage? {
        let out = FileManager.default.temporaryDirectory.appendingPathComponent("batsy-region-\(UUID().uuidString).png")
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        p.arguments = ["-i", "-x", out.path]
        do { try p.run() } catch { return nil }
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            DispatchQueue.global().async { p.waitUntilExit(); c.resume() }
        }
        defer { try? FileManager.default.removeItem(at: out) }
        guard let src = CGImageSourceCreateWithURL(out as CFURL, nil),
              let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
        return img
    }

    static func load(_ url: URL) -> CGImage? {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        return CGImageSourceCreateImageAtIndex(src, 0, nil)
    }

    static func image(from ns: NSImage) -> CGImage? {
        var r = CGRect(origin: .zero, size: ns.size)
        return ns.cgImage(forProposedRect: &r, context: nil, hints: nil)
    }

    /// JPEG, longest edge at most `maxEdge` (Claude reads ~1568 px; more is only cost).
    static func jpeg(_ img: CGImage, maxEdge: CGFloat = 1800, quality: CGFloat = 0.82) -> Data {
        let w = CGFloat(img.width), h = CGFloat(img.height)
        let k = min(1, maxEdge / max(w, h))
        var src = img
        if k < 1, let ctx = CGContext(data: nil, width: Int(w * k), height: Int(h * k), bitsPerComponent: 8,
                                      bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) {
            ctx.interpolationQuality = .high
            ctx.draw(img, in: CGRect(x: 0, y: 0, width: w * k, height: h * k))
            if let s = ctx.makeImage() { src = s }
        }
        let rep = NSBitmapImageRep(cgImage: src)
        return rep.representation(using: .jpeg, properties: [.compressionFactor: quality]) ?? Data()
    }

    /// Text in the picture, read on this Mac (Vision). Lines top to bottom.
    static func ocr(_ img: CGImage, accurate: Bool) async -> String {
        await Task.detached(priority: accurate ? .userInitiated : .utility) {
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = accurate ? .accurate : .fast
            req.usesLanguageCorrection = accurate
            do { try VNImageRequestHandler(cgImage: img).perform([req]) } catch { return "" }
            let obs = (req.results ?? []).sorted {
                abs($0.boundingBox.midY - $1.boundingBox.midY) > 0.01
                    ? $0.boundingBox.midY > $1.boundingBox.midY : $0.boundingBox.minX < $1.boundingBox.minX
            }
            return obs.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
        }.value
    }
}

/// The window in front, from the window server (titles need Screen Recording permission).
enum Windows {
    struct Info { let id: CGWindowID; let pid: pid_t; let title: String; let bounds: CGRect }

    static func front() -> Info? {
        guard let app = NSWorkspace.shared.frontmostApplication,
              app.processIdentifier != ProcessInfo.processInfo.processIdentifier else { return nil }
        let pid = app.processIdentifier
        let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
            as? [[String: Any]] ?? []
        for w in list {  // front to back
            guard (w[kCGWindowOwnerPID as String] as? Int).map(pid_t.init) == pid,
                  (w[kCGWindowLayer as String] as? Int) == 0,
                  let num = w[kCGWindowNumber as String] as? Int else { continue }
            var rect = CGRect.zero
            if let b = w[kCGWindowBounds as String] as? NSDictionary {
                rect = CGRect(dictionaryRepresentation: b as CFDictionary) ?? .zero
            }
            if rect.width < 80 || rect.height < 60 { continue }
            return Info(id: CGWindowID(num), pid: pid, title: w[kCGWindowName as String] as? String ?? "", bounds: rect)
        }
        return nil
    }
}
