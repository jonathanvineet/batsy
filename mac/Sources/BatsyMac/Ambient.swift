import AppKit

/// Batsy's sense of this Mac: every few seconds, the app in front, its window title, the page's address in a
/// browser, and (when the window changed, or every 20 s) the text on it, read here by Vision. Only text leaves the
/// Mac, and only when it changed. Nothing from excluded apps, nothing while paused or locked.
final class Ambient {
    static let shared = Ambient()

    private var timer: Timer?
    private var lastKey = ""
    private var lastText = ""
    private var lastOCR = Date.distantPast
    private var lastSent = Date.distantPast
    private var urlCache: (key: String, url: String) = ("", "")
    private var busy = false

    /// What's in front right now (shown in the menu, used by the command bar).
    private(set) var current: (app: String, title: String, url: String) = ("", "", "")

    func start() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in self?.tick() }
        tick()
    }

    static var idle: Double {
        CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
    }

    static var locked: Bool {
        guard let d = CGSessionCopyCurrentDictionary() as? [String: Any] else { return false }
        return (d["CGSSessionScreenIsLocked"] as? Bool) == true || (d["CGSSessionScreenIsLocked"] as? Int) == 1
    }

    private func tick() {
        Watcher.shared.check()  // (also while paused: he asked for it)
        guard !busy else { return }
        busy = true
        Task { @MainActor in
            await self.sense()
            self.busy = false
        }
    }

    @MainActor
    private func sense() async {
        let idle = Ambient.idle
        let locked = Ambient.locked
        guard let app = NSWorkspace.shared.frontmostApplication else { return }
        let bid = app.bundleIdentifier ?? ""
        let name = app.localizedName ?? bid
        if bid == Bundle.main.bundleIdentifier { return }  // the command bar is up: keep what was behind it
        var body: [String: Any] = ["app": name, "idle": idle, "locked": locked]
        let excluded = Prefs.excluded.contains(bid)
        if locked || Prefs.ambientPaused || excluded {
            body["title"] = excluded ? "(private app)" : ""
            body["text"] = ""
            current = (name, "", "")
            let key = "\(bid)|private|\(locked)"
            if key != lastKey || Date().timeIntervalSince(lastSent) > 30 {
                lastKey = key
                lastText = ""
                await send(body)
            }
            return
        }
        let win = Windows.front()
        let title = win?.title ?? ""
        let key = "\(bid)|\(title)"
        var url = ""
        if Browsers.ids.contains(bid) {
            if urlCache.key == key { url = urlCache.url } else {
                url = Browsers.url(bid) ?? ""
                urlCache = (key, url)
            }
        }
        current = (name, title, url)
        body["title"] = title
        body["url"] = url
        let changed = key != lastKey
        if (changed || Date().timeIntervalSince(lastOCR) > 20) && idle < 600 {
            if let img = try? await Capture.frontWindow(scale: 1.5) {
                lastOCR = Date()
                var text = await Capture.ocr(img, accurate: false)
                if text.count > 6000 { text = String(text.prefix(6000)) }
                if text != lastText {
                    body["text"] = text
                    lastText = text
                }
            }
        }
        if changed || body["text"] != nil || Date().timeIntervalSince(lastSent) > 30 {
            lastKey = key
            await send(body)
        }
    }

    private func send(_ body: [String: Any]) async {
        lastSent = Date()
        _ = try? await Batsy.shared.call("/api/mac/context", method: "POST", json: body, timeout: 10)
    }
}

/// The page's address in the browser in front (AppleScript: macOS asks once per browser).
enum Browsers {
    static let chromium = ["com.google.Chrome", "com.brave.Browser", "com.microsoft.edgemac", "company.thebrowser.Browser",
                           "com.vivaldi.Vivaldi", "com.operasoftware.Opera"]
    static let ids = Set(chromium + ["com.apple.Safari", "com.apple.SafariTechnologyPreview"])

    static func url(_ bid: String) -> String? {
        let src = bid.hasPrefix("com.apple.Safari")
            ? "tell application id \"\(bid)\" to return URL of front document"
            : "tell application id \"\(bid)\" to return URL of active tab of front window"
        var err: NSDictionary?
        return NSAppleScript(source: src)?.executeAndReturnError(&err).stringValue
    }
}

/// "Tell me when the export finishes": Batsy asks the Mac to watch its own screen for some words (OCR, here).
final class Watcher {
    static let shared = Watcher()
    struct Watch { let id: String; let text: String; let gone: Bool; let since: Date }
    private var watches: [Watch] = []
    private var checking = false
    private var lastCheck = Date.distantPast

    var count: Int { watches.count }

    func add(id: String, text: String, gone: Bool) {
        watches.append(Watch(id: id, text: text, gone: gone, since: Date()))
        HUD.shared.flash("Watching your screen for “\(text)”")
    }

    func clear() { watches.removeAll() }

    func check() {
        guard !watches.isEmpty, !checking, Date().timeIntervalSince(lastCheck) > 4 else { return }
        checking = true
        lastCheck = Date()
        Task { @MainActor in
            defer { self.checking = false }
            self.watches.removeAll { Date().timeIntervalSince($0.since) > 6 * 3600 }
            guard let img = try? await Capture.screen() else { return }
            let seen = (await Capture.ocr(img, accurate: false)).lowercased()
            for w in self.watches {
                let there = seen.contains(w.text.lowercased())
                if there != w.gone {
                    self.watches.removeAll { $0.id == w.id }
                    _ = try? await Batsy.shared.call("/api/mac/event", method: "POST",
                                                     json: ["kind": "watch", "wid": w.id, "text": w.text], timeout: 15)
                }
            }
        }
    }
}

/// Copy an error or a stack trace anywhere on the Mac and Batsy offers to explain it (one click). Only the fact that
/// something was copied is looked at here; nothing is sent unless you click.
final class ClipboardWatch {
    static let shared = ClipboardWatch()
    private var count = NSPasteboard.general.changeCount
    private var timer: Timer?
    private var lastOffered = ""

    static let looksLikeError = try! NSRegularExpression(pattern:
        "(Traceback \\(most recent call last\\)|\\b\\w*(Error|Exception)\\b[:(]|\\berror(\\[E\\d+\\])?:|\\bfatal:|" +
        "\\bpanic(ked)?\\b|Segmentation fault|\\bFAILED\\b|command not found|No such file or directory|" +
        "Permission denied|\\bnpm ERR!|\\bat [\\w.$<>]+\\(.*:\\d+(:\\d+)?\\)|undefined reference|cannot find)",
        options: [])

    func start() {
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in self?.check() }
    }

    private func check() {
        let pb = NSPasteboard.general
        guard pb.changeCount != count else { return }
        count = pb.changeCount
        guard Prefs.smartClipboard, !Prefs.ambientPaused,
              let bid = NSWorkspace.shared.frontmostApplication?.bundleIdentifier, !Prefs.excluded.contains(bid),
              bid != Bundle.main.bundleIdentifier,
              let s = pb.string(forType: .string), s.count >= 12, s.count <= 30000, s != lastOffered else { return }
        let r = NSRange(s.startIndex..., in: s)
        guard ClipboardWatch.looksLikeError.firstMatch(in: s, range: r) != nil else { return }
        lastOffered = s
        HUD.shared.offer("You copied an error. Click and Batsy explains it.", symbol: "ladybug") {
            CommandBar.shared.show(prefill: "What does this error mean, and how do I fix it?",
                                   attach: Attachment(kind: .text, text: s))
            Task { await CommandBar.shared.send() }
        }
    }
}
