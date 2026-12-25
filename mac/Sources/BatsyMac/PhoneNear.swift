import AppKit
import CoreBluetooth

/// Is your iPhone in the room? Listens for the phone you picked in "Phone proximity test…" (its Bluetooth signal,
/// nothing connected). This Mac only reports; Batsy on the laptop decides (batsy/roomwatch.py), together with how long
/// since you touched this Mac or the laptop, so the phone alone never blacks anything out.
///   left  not heard for 75 s, or its signal sat well below your usual desk level for 30 s
///   here  back near your usual desk level for 6 s
/// Every 10 s it sends {idle: seconds since a key or the mouse here, phone: here | left}. Nothing typed is sent.
final class PhoneNear: NSObject, CBCentralManagerDelegate {
    static let shared = PhoneNear()
    enum State: String { case unknown, here, left }

    private(set) var state = State.unknown
    private var central: CBCentralManager?
    private var packets: [(t: Date, v: Double)] = []
    private var lastHeard = Date()  // (from the start: "not heard" only counts once it's been long enough)
    private var belowSince: Date?
    private var nearSince: Date?
    private var timer: Timer?
    private var lastSent = Date.distantPast
    private var lastNote = Date.distantPast
    private var since = Date()

    var phone: UUID? { UserDefaults.standard.string(forKey: "proximity.phone").flatMap(UUID.init) }

    /// Your usual signal at the desk (dBm). Starts at -65, then follows you while you work here.
    private var home: Double {
        get { UserDefaults.standard.object(forKey: "proximity.home") as? Double ?? -65 }
        set { UserDefaults.standard.set(min(-58, max(-80, newValue)), forKey: "proximity.home") }  // (close to the Mac must not raise the bar)
    }

    var summary: String {
        guard Prefs.phonePresence else { return "iPhone presence is off" }
        guard phone != nil else { return "iPhone presence: pick your phone in the proximity test" }
        let t = DateFormatter.localizedString(from: since, dateStyle: .none, timeStyle: .short)
        switch state {
        case .unknown: return "iPhone: listening…"
        case .here: return "iPhone: in the room"
        case .left: return "iPhone: left the room at \(t)"
        }
    }

    /// Seconds since a key or the mouse on this Mac.
    static var idle: Double {
        CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
    }

    /// ~/Library/Logs/Batsy/phone.log: every change, and the signal once a minute.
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
        guard Prefs.phonePresence, p.identifier == phone else { return }
        let v = RSSI.doubleValue
        guard v < 0, v > -110 else { return }
        let now = Date()
        lastHeard = now
        packets.append((now, v))
        packets.removeAll { now.timeIntervalSince($0.t) > 120 }
        if state == .left { evaluate() }  // coming back: react to this packet now, not at the next tick
    }

    /// The median of the last 20 s (nil with fewer than 2 heard): steadier than any single reading.
    private func level(_ now: Date) -> Double? {
        let vs = packets.filter { now.timeIntervalSince($0.t) <= 20 }.map(\.v).sorted()
        return vs.count >= 2 ? vs[vs.count / 2] : nil
    }

    private func evaluate() {
        let now = Date()
        let on = Prefs.phonePresence && phone != nil
        if !on {
            if state != .unknown { state = .unknown; send() }
            else if now.timeIntervalSince(lastSent) >= 10 { send() }  // the idle time still goes (and "no phone")
            return
        }
        let lv = level(now)
        let recent = packets.filter { now.timeIntervalSince($0.t) <= 10 }.count
        if let lv, lv >= home - 7, recent >= 2 { nearSince = nearSince ?? now } else { nearSince = nil }
        if let lv, lv < home - 12 { belowSince = belowSince ?? now } else if lv != nil { belowSince = nil }
        if now.timeIntervalSince(lastNote) >= 60 {
            lastNote = now
            Self.note("phone=\(state.rawValue) level=\(lv.map { String(Int($0)) } ?? "none") desk=\(Int(home)) heard \(Int(min(9999, now.timeIntervalSince(lastHeard)))) s ago, \(recent) in 10 s, mac idle \(Int(min(9999, Self.idle))) s")
        }

        let silent = now.timeIntervalSince(lastHeard) > 75
        let far = belowSince.map { now.timeIntervalSince($0) >= 30 } ?? false
        let near = nearSince.map { now.timeIntervalSince($0) >= 6 } ?? false
        var next = state
        switch state {
        case .unknown: next = near ? .here : (silent ? .left : .unknown)
        case .here:
            if Self.idle < 60, let lv { home = home * 0.995 + lv * 0.005 }  // working here: this is your desk level
            // just back: a minute before it can count as gone again (the readings from while away still linger)
            if (silent || far) && now.timeIntervalSince(since) >= 60 { next = .left }
        case .left:  // coming back is quick: the last 3 s clearly in the room (gone, it's ~-80 or silent)
            // (checked on every packet: two in the last 2 s near desk level, or one clearly at the desk)
            let last = packets.filter { now.timeIntervalSince($0.t) <= 2 }.map(\.v).sorted()
            let back = (last.count >= 2 && last[last.count / 2] >= home - 8) || (last.last ?? -200) >= home - 2
            if near || back { next = .here }
        }
        if next != state {
            state = next
            since = now
            belowSince = nil
            nearSince = nil
            if next == .here { packets.removeAll { now.timeIntervalSince($0.t) > 2 } }  // forget the far-away readings
            Self.note("phone \(next.rawValue)" + (next == .left ? (silent ? " (not heard for 75 s)" : " (signal well below your desk level)") : ""))
            send()
        } else if now.timeIntervalSince(lastSent) >= 10 {
            send()
        }
    }

    /// Tell the laptop: idle time here, the phone, and (from Blackout) "touched it just now".
    func send(touched: Bool = false) {
        lastSent = Date()
        // (held back until the laptop runs roomwatch.py: its older code read these as "the phone left")
        guard UserDefaults.standard.object(forKey: "presence.laptopReady") as? Bool ?? true else { return }
        var body: [String: Any] = ["idle": Self.idle]
        let on = Prefs.phonePresence && phone != nil
        if on && state == .here { body["phone"] = "here" }
        else if on && state == .left { body["phone"] = "left" }
        else { body["phone"] = NSNull() }
        if touched { body["touched"] = true }
        Task { _ = try? await Batsy.shared.call("/api/mac/presence", method: "POST", json: body, timeout: 8) }
    }
}
