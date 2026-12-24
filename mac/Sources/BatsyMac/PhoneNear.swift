import AppKit
import CoreBluetooth

/// Is your iPhone in the room? Listens for the phone you picked in "Phone proximity test…" (its Bluetooth signal,
/// nothing connected) and decides here / away the careful way, because the signal jumps around:
///   away  not heard for 75 s, or its signal sat well below your usual desk level for 30 s
///   here  back near your usual desk level for 6 s (or you touch this Mac)
/// Never "away" while you're using this Mac. The desk level learns itself while you're here and working.
/// Away: Batsy (on the laptop) marks you away and darkens the laptop; this Mac's display sleeps. Here: all back on.
final class PhoneNear: NSObject, CBCentralManagerDelegate {
    static let shared = PhoneNear()
    enum State: String { case unknown, here, away }

    private(set) var state = State.unknown
    private var central: CBCentralManager?
    private var packets: [(t: Date, v: Double)] = []
    private var lastHeard = Date()  // (from the start: "not heard yet" only counts once it's been long enough)
    private var belowSince: Date?
    private var nearSince: Date?
    private var timer: Timer?
    private var unsent: Bool?        // here / away the laptop hasn't confirmed yet: sent again every 10 s
    private var lastTry = Date.distantPast
    private var lastNote = Date.distantPast

    /// ~/Library/Logs/Batsy/phone.log: every decision, and the signal once a minute (to tune the thresholds).
    static func note(_ s: String) {
        let dir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/Batsy")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let f = dir.appendingPathComponent("phone.log")
        let df = DateFormatter()
        df.dateFormat = "yyyy-MM-dd HH:mm:ss"
        let line = "\(df.string(from: Date())) \(s)\n"
        if let h = try? FileHandle(forWritingTo: f) {
            h.seekToEndOfFile()
            h.write(line.data(using: .utf8)!)
            try? h.close()
        } else {
            try? line.write(to: f, atomically: true, encoding: .utf8)
        }
    }

    var phone: UUID? { UserDefaults.standard.string(forKey: "proximity.phone").flatMap(UUID.init) }

    /// Your usual signal at the desk (dBm). Starts at -65, then follows you.
    private var home: Double {
        get { UserDefaults.standard.object(forKey: "proximity.home") as? Double ?? -65 }
        set { UserDefaults.standard.set(min(-45, max(-80, newValue)), forKey: "proximity.home") }
    }

    var summary: String {
        guard Prefs.phonePresence else { return "iPhone presence is off" }
        guard phone != nil else { return "iPhone presence: pick your phone in the proximity test" }
        switch state {
        case .unknown: return "iPhone: listening…"
        case .here: return "iPhone: here"
        case .away: return "iPhone: away (since \(DateFormatter.localizedString(from: awaySince, dateStyle: .none, timeStyle: .short)))"
        }
    }
    private var awaySince = Date()

    // Careful: steady, ignores short trips. Quick (for testing): reacts in seconds, but a quiet phone can trip it.
    private var silentAfter: Double { Prefs.phoneQuick ? 8 : 75 }
    private var farFor: Double { Prefs.phoneQuick ? 4 : 30 }
    private var nearFor: Double { Prefs.phoneQuick ? 2 : 6 }
    private var window: Double { Prefs.phoneQuick ? 4 : 20 }

    func start() {
        if central == nil { central = CBCentralManager(delegate: self, queue: .main) }
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.evaluate() }
    }

    func centralManagerDidUpdateState(_ c: CBCentralManager) {
        if c.state == .poweredOn {
            c.scanForPeripherals(withServices: nil, options: [CBCentralManagerScanOptionAllowDuplicatesKey: true])
        }
    }

    func centralManager(_ c: CBCentralManager, didDiscover p: CBPeripheral, advertisementData ad: [String: Any],
                        rssi RSSI: NSNumber) {
        guard p.identifier == phone else { return }
        let v = RSSI.doubleValue
        guard v < 0, v > -110 else { return }
        let now = Date()
        lastHeard = now
        packets.append((now, v))
        packets.removeAll { now.timeIntervalSince($0.t) > 120 }
    }

    /// The median of the last 20 s (nil with fewer than 2 heard): steadier than any single reading.
    private func level(_ now: Date) -> Double? {
        let vs = packets.filter { now.timeIntervalSince($0.t) <= window }.map(\.v).sorted()
        return vs.count >= (Prefs.phoneQuick ? 1 : 2) ? vs[vs.count / 2] : nil
    }

    /// Seconds since a key or the mouse on this Mac.
    private var macIdle: Double {
        CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
    }

    private func evaluate() {
        guard Prefs.phonePresence, phone != nil else { state = .unknown; return }
        let now = Date()
        let lv = level(now)
        let recent = packets.filter { now.timeIntervalSince($0.t) <= 10 }.count
        let using = macIdle < 60
        if now.timeIntervalSince(lastNote) >= 60 {
            lastNote = now
            Self.note("state=\(state.rawValue) level=\(lv.map { String(Int($0)) } ?? "none") desk=\(Int(home)) heard \(Int(min(9999, now.timeIntervalSince(lastHeard)))) s ago, \(recent) in 10 s, mac idle \(Int(min(9999, macIdle))) s")
        }
        if let want = unsent, now.timeIntervalSince(lastTry) >= 10 { report(want) }

        // near: at (or close to) your desk level
        if let lv, lv >= home - 7, recent >= (Prefs.phoneQuick ? 1 : 2) {
            nearSince = nearSince ?? now
        } else {
            nearSince = nil
        }
        // far: well below it
        if let lv, lv < home - 12 {
            belowSince = belowSince ?? now
        } else if lv != nil {
            belowSince = nil
        }

        switch state {
        case .unknown:  // first look: here quietly; away (the app started with you gone) counts as leaving
            if let n = nearSince, now.timeIntervalSince(n) >= 4 { state = .here; Self.note("start: here"); report(true) }
            else if now.timeIntervalSince(lastHeard) > silentAfter && !using { leave("not heard since the app started") }
        case .here:
            if using, let lv { home = home * 0.995 + lv * 0.005 }  // at the Mac, working: this is your desk level
            let silent = now.timeIntervalSince(lastHeard) > silentAfter
            let far = belowSince.map { now.timeIntervalSince($0) >= farFor } ?? false
            if (silent || far) && !using { leave(silent ? "not heard for \(Int(silentAfter)) s" : "signal well below your desk level") }
        case .away:
            if let n = nearSince, now.timeIntervalSince(n) >= nearFor { arrive("phone is back") }
            else if macIdle < 3 { arrive("you touched the Mac") }
        }
    }

    private func leave(_ why: String) {
        state = .away
        awaySince = Date()
        Self.note("AWAY: \(why)")
        report(false)
        Task {
            if Prefs.phoneBlackout {
                await MainActor.run {
                    HUD.shared.hide()
                    Space.shared.hide()
                }
                Self.shell("/usr/bin/pmset", ["displaysleepnow"])  // the display sleeps; nothing is closed
            }
        }
    }

    private func arrive(_ why: String) {
        state = .here
        Self.note("HERE: \(why)")
        if Prefs.phoneBlackout { Self.shell("/usr/bin/caffeinate", ["-u", "-t", "2"]) }  // wake the display
        report(true)
    }

    /// Tell the laptop; until it answers, try again every 10 s (it may be restarting or out of reach).
    private func report(_ here: Bool) {
        unsent = here
        lastTry = Date()
        Task {
            do {
                let r = try await Batsy.shared.call("/api/mac/presence", method: "POST", json: ["here": here], timeout: 15)
                await MainActor.run {
                    if self.unsent == here { self.unsent = nil }
                    Self.note("laptop: \(r["say"] as? String ?? (r["away"] as? Bool == true ? "away" : "here"))")
                }
            } catch {
                await MainActor.run { Self.note("laptop didn't answer (\(error.localizedDescription)): trying again") }
            }
        }
    }

    private static func shell(_ path: String, _ args: [String]) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        try? p.run()
    }
}
