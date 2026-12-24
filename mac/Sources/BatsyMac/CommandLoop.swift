import AppKit
import AVFoundation
import UserNotifications

/// Shared state the menu shows.
final class AppState: ObservableObject {
    static let shared = AppState()
    @Published var connected = false
    @Published var error = ""
    @Published var batsy = ""        // "idle", "thinking", ...
    @Published var status = ""       // what Batsy is doing
    @Published var playing = ""      // Spotify
}

/// The long poll: Batsy (macapi.send) asks this Mac for a screenshot, a banner, the clipboard, a page, a spoken line,
/// a yes / no, or to watch the screen.
final class CommandLoop {
    static let shared = CommandLoop()
    private var after = ""
    private var first = true

    func start() {
        Task.detached(priority: .utility) { await self.loop() }
        Task.detached(priority: .utility) { await self.statusLoop() }
    }

    private func loop() async {
        while true {
            do {
                let r = try await Batsy.shared.call("/api/mac/wait?timeout=25&after=\(after)", timeout: 45)
                await MainActor.run {
                    AppState.shared.connected = true
                    AppState.shared.error = ""
                }
                let cmds = r["cmds"] as? [[String: Any]] ?? []
                if let last = r["last"] as? String { after = last }
                for c in cmds {
                    // started fresh: what was queued before is old news (except a screenshot asked just now)
                    if first, let t = c["t"] as? Double, Date().timeIntervalSince1970 - t > 15 { continue }
                    await handle(c)
                }
                first = false
            } catch {
                await MainActor.run {
                    AppState.shared.connected = false
                    AppState.shared.error = error.localizedDescription
                }
                try? await Task.sleep(nanoseconds: 5_000_000_000)
            }
        }
    }

    private func statusLoop() async {
        while true {
            if let s = try? await Batsy.shared.status() {
                let b = s["batsy"] as? [String: Any] ?? [:]
                let sp = s["spotify"] as? [String: Any] ?? [:]
                var playing = ""
                if let title = sp["title"] as? String, !title.isEmpty, (sp["playing"] as? Bool) ?? true {
                    playing = title + ((sp["artist"] as? String).map { " — \($0)" } ?? "")
                }
                let state = b["state"] as? String ?? "", status = b["status"] as? String ?? "", now = playing
                await MainActor.run {
                    AppState.shared.batsy = state
                    AppState.shared.status = status
                    AppState.shared.playing = now
                }
            }
            try? await Task.sleep(nanoseconds: 15_000_000_000)
        }
    }

    @MainActor
    private func handle(_ c: [String: Any]) async {
        let kind = c["kind"] as? String ?? ""
        switch kind {
        case "shot":
            guard let sid = c["sid"] as? String else { return }
            HUD.shared.flash("Batsy is looking at your screen", symbol: "eye")
            var data = Data()
            if let img = try? await Capture.screen() { data = Capture.jpeg(img, maxEdge: 1800) }
            _ = try? await Batsy.shared.call("/api/mac/shot?id=\(sid)", method: "POST", raw: data, timeout: 30)
        case "notify":
            Notifier.shared.post(title: c["title"] as? String ?? "Batsy", body: c["body"] as? String ?? "",
                                 url: c["url"] as? String ?? "")
        case "confirm":
            let cid = c["cid"].map { "\($0)" } ?? "app"
            let q = c["question"] as? String ?? ""
            Notifier.shared.confirm(cid: cid, question: q)
            if CommandBar.shared.visible { CommandBar.shared.askConfirm(cid: cid, question: q) }
        case "clipboard":
            let text = c["text"] as? String ?? ""
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
            HUD.shared.flash("Copied from Batsy: \(text.prefix(60))", symbol: "doc.on.clipboard")
        case "open":
            if let s = c["url"] as? String, let u = URL(string: s) { NSWorkspace.shared.open(u) }
        case "say":
            Speech.shared.say(c["text"] as? String ?? "")
        case "blackout":  // you're away (batsy/roomwatch.py): black screens, or lift them
            Blackout.shared.set(c["on"] as? Bool ?? false)
        case "watch":
            Watcher.shared.add(id: c["wid"] as? String ?? UUID().uuidString, text: c["text"] as? String ?? "",
                               gone: c["gone"] as? Bool ?? false)
        default:
            break
        }
    }
}

/// macOS banners. Batsy's yes / no questions get Yes and No buttons.
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    static let shared = Notifier()
    private let center = UNUserNotificationCenter.current()

    func setUp() {
        center.delegate = self
        let yes = UNNotificationAction(identifier: "YES", title: "Yes", options: [])
        let no = UNNotificationAction(identifier: "NO", title: "No", options: [.destructive])
        center.setNotificationCategories([
            UNNotificationCategory(identifier: "CONFIRM", actions: [yes, no], intentIdentifiers: [], options: []),
        ])
        center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    func post(title: String, body: String, url: String = "") {
        let c = UNMutableNotificationContent()
        c.title = title
        c.body = body
        c.sound = .default
        if !url.isEmpty { c.userInfo = ["url": url] }
        center.add(UNNotificationRequest(identifier: UUID().uuidString, content: c, trigger: nil))
        if Prefs.speakOnMac { Speech.shared.say(body) }
    }

    func confirm(cid: String, question: String) {
        let c = UNMutableNotificationContent()
        c.title = "Batsy asks"
        c.body = question
        c.sound = .default
        c.categoryIdentifier = "CONFIRM"
        c.userInfo = ["cid": cid]
        center.add(UNNotificationRequest(identifier: "confirm-\(cid)-\(Int(Date().timeIntervalSince1970))",
                                         content: c, trigger: nil))
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .sound, .list])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        if let cid = info["cid"] as? String, ["YES", "NO"].contains(response.actionIdentifier) {
            let yes = response.actionIdentifier == "YES"
            let id: Any = Int(cid) ?? cid
            Task {
                let r = try? await Batsy.shared.call("/api/mac/answer", method: "POST", json: ["cid": id, "yes": yes])
                await MainActor.run { HUD.shared.flash(r?["say"] as? String ?? "Sent.", symbol: yes ? "checkmark" : "xmark") }
            }
        } else if let cid = info["cid"] as? String, response.actionIdentifier == UNNotificationDefaultActionIdentifier {
            let q = response.notification.request.content.body
            DispatchQueue.main.async { CommandBar.shared.askConfirm(cid: cid, question: q) }
        } else if let s = info["url"] as? String, let u = URL(string: s), s.hasPrefix("http") {
            NSWorkspace.shared.open(u)
        }
        done()
    }
}

/// Speaking on the Mac (when asked to, or "read answers aloud on the Mac").
final class Speech {
    static let shared = Speech()
    private let synth = AVSpeechSynthesizer()

    func say(_ text: String) {
        guard !text.isEmpty else { return }
        synth.stopSpeaking(at: .immediate)
        let u = AVSpeechUtterance(string: text)
        u.rate = Float(Prefs.speechRate)
        synth.speak(u)
    }

    func stop() { synth.stopSpeaking(at: .immediate) }
}
