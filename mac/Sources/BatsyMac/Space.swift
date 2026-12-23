import AppKit
import SwiftUI

/// Batsy Space: everything Batsy is doing and every control, on one screen. Opens when the mouse rests in the
/// top-right corner (Settings can turn that off), from the menu, or with its shortcut. Esc or a click on the
/// background closes it.
final class SpaceModel: ObservableObject {
    @Published var status: [String: Any] = [:]
    @Published var connected = true
    @Published var input = ""
    @Published var reply = ""
    @Published var busy = false
    @Published var toast = ""
    @Published var confirmCancel = false
    @Published var lightsOn: Bool?
    @Published var shop: [String: Any] = [:]       // the company: /api/shop/overview
    @Published var orders: [[String: Any]] = []    // open orders and quotes
    @Published var confirmPrint: Int?              // a queued job waiting for "bed clear?"
    @Published var camera: NSImage?                // the printer camera's newest picture
    var shopAt = Date.distantPast
}

final class Space: NSObject, NSWindowDelegate {
    static let shared = Space()
    let model = SpaceModel()
    private var panel: KeyPanel?
    private var poll: Timer?

    var visible: Bool { panel?.isVisible == true }

    func toggle() { visible ? hide() : show() }

    func show() {
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main!
        let p = ensure()
        p.setFrame(screen.frame, display: true)
        p.alphaValue = 0
        p.makeKeyAndOrderFront(nil)
        NSAnimationContext.runAnimationGroup { c in
            c.duration = 0.16
            p.animator().alphaValue = 1
        }
        model.toast = ""
        model.confirmCancel = false
        refresh()
        poll?.invalidate()
        poll = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.refresh() }
        NotificationCenter.default.post(name: .batsySpaceFocus, object: nil)
    }

    func hide() {
        poll?.invalidate()
        poll = nil
        guard let p = panel, p.isVisible else { return }
        NSAnimationContext.runAnimationGroup({ c in
            c.duration = 0.12
            p.animator().alphaValue = 0
        }, completionHandler: { p.orderOut(nil) })
    }

    private func ensure() -> KeyPanel {
        if let panel { return panel }
        let p = KeyPanel(contentRect: .zero, styleMask: [.nonactivatingPanel, .borderless, .fullSizeContentView],
                         backing: .buffered, defer: false)
        p.level = .floating
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.delegate = self
        p.onEscape = { [weak self] in self?.hide() }
        p.appearance = NSAppearance(named: .darkAqua)  // the Space is always dark, like Control Center
        let blur = NSVisualEffectView()
        blur.material = .hudWindow
        blur.blendingMode = .behindWindow
        blur.state = .active
        let host = NSHostingView(rootView: SpaceView(model: model, space: self))
        host.autoresizingMask = [.width, .height]
        blur.addSubview(host)
        p.contentView = blur
        panel = p
        return p
    }

    func windowDidResignKey(_ notification: Notification) {
        if !model.busy { hide() }  // clicked into another app
    }

    // --- data -------------------------------------------------------------------------------------------------------
    func refresh() {
        Task {
            let s = try? await Batsy.shared.status()
            await MainActor.run {
                if let s { self.model.status = s }
                self.model.connected = s != nil
            }
            if let u = try? Batsy.shared.url("/api/camera/frame"),
               let (d, r) = try? await URLSession.shared.data(from: u),
               (r as? HTTPURLResponse)?.statusCode == 200, let img = NSImage(data: d) {
                await MainActor.run { self.model.camera = img }
            }
            // the company changes slowly: every 6 s is plenty
            guard Date().timeIntervalSince(model.shopAt) > 6 else { return }
            model.shopAt = Date()
            let o = try? await Batsy.shared.call("/api/shop/overview", timeout: 15)
            let list = try? await Batsy.shared.call("/api/shop/orders?limit=40", timeout: 15)
            await MainActor.run {
                if let o { self.model.shop = o }
                if let all = list?["orders"] as? [[String: Any]] {
                    self.model.orders = all.filter { !["delivered", "cancelled"].contains($0["status"] as? String ?? "") }
                }
            }
        }
    }

    func forceShop() { model.shopAt = .distantPast; refresh() }

    /// Run a control and show what Batsy said in the bottom line.
    func run(_ path: String, _ body: [String: Any]) {
        Task {
            let say: String
            do {
                let r = try await Batsy.shared.call(path, method: "POST", json: body, timeout: 30)
                say = r["say"] as? String ?? "Done."
            } catch {
                say = error.localizedDescription
            }
            await MainActor.run { self.model.toast = say }
            try? await Task.sleep(nanoseconds: 600_000_000)
            self.refresh()
        }
    }

    func ask() {
        let text = model.input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !model.busy else { return }
        model.busy = true
        model.reply = ""
        Task {
            let say: String
            do { say = try await Batsy.shared.ask(text) } catch { say = error.localizedDescription }
            await MainActor.run {
                self.model.busy = false
                self.model.reply = say
                self.model.input = ""
                CommandBar.shared.record(you: text, batsy: say)
            }
            self.refresh()
        }
    }

    func lights(_ on: Bool) {
        run("/api/home", ["action": on ? "on" : "off"])
        model.lightsOn = on
    }
}

/// The top-right corner: rest the mouse there a moment and the Space opens. Leave the corner before it can open again.
final class HotCorner {
    static let shared = HotCorner()
    private var timer: Timer?
    private var since: Date?
    private var armed = true

    func start() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 0.08, repeats: true) { [weak self] _ in self?.tick() }
    }

    private func tick() {
        guard Prefs.spaceCorner else { since = nil; return }
        let m = NSEvent.mouseLocation
        let inCorner = NSScreen.screens.contains { s in
            m.x >= s.frame.maxX - 3 && m.y >= s.frame.maxY - 3 && NSMouseInRect(m, s.frame.insetBy(dx: -1, dy: -1), false)
        }
        guard inCorner else { since = nil; armed = true; return }
        guard armed, NSEvent.pressedMouseButtons == 0 else { return }  // not while dragging something
        if since == nil { since = Date() }
        if Date().timeIntervalSince(since!) >= 0.18 {
            armed = false
            since = nil
            DispatchQueue.main.async { Space.shared.visible ? () : Space.shared.show() }
        }
    }
}

extension Notification.Name {
    static let batsySpaceFocus = Notification.Name("batsySpaceFocus")
}

// --- the screen -----------------------------------------------------------------------------------------------------
private func dict(_ v: Any?) -> [String: Any] { v as? [String: Any] ?? [:] }
private func list(_ v: Any?) -> [[String: Any]] { v as? [[String: Any]] ?? [] }
private func num(_ v: Any?) -> Double? { (v as? NSNumber)?.doubleValue }
private func str(_ v: Any?) -> String { v as? String ?? "" }

private func dur(_ s: Double) -> String {
    let m = Int(s / 60)
    return m >= 60 ? "\(m / 60) h \(m % 60) min" : "\(max(m, 1)) min"
}

private func ago(_ t: Double) -> String {
    let s = Date().timeIntervalSince1970 - t
    if s < 60 { return "now" }
    if s < 3600 { return "\(Int(s / 60))m" }
    if s < 86400 { return "\(Int(s / 3600))h" }
    return "\(Int(s / 86400))d"
}

private func clock(_ t: Double) -> String {
    let f = DateFormatter()
    f.dateFormat = Calendar.current.isDateInToday(Date(timeIntervalSince1970: t)) ? "HH:mm" : "EEE HH:mm"
    return f.string(from: Date(timeIntervalSince1970: t))
}

/// The palette: System Settings' icon colours, one per kind of thing, and nothing else coloured.
enum Tint {
    static let batsy = Color(red: 0.55, green: 0.52, blue: 0.62)
    static let today = Color(red: 1.0, green: 0.27, blue: 0.23)
    static let printer = Color(red: 1.0, green: 0.58, blue: 0.0)
    static let music = Color(red: 0.19, green: 0.82, blue: 0.35)
    static let room = Color(red: 1.0, green: 0.8, blue: 0.0)
    static let machines = Color(red: 0.04, green: 0.52, blue: 1.0)
    static let claude = Color(red: 0.85, green: 0.47, blue: 0.34)
    static let recent = Color(red: 0.69, green: 0.32, blue: 0.87)
    static let company = Color(red: 0.35, green: 0.34, blue: 0.84)
}

struct SpaceView: View {
    @ObservedObject var model: SpaceModel
    let space: Space
    @FocusState private var typing: Bool
    @State private var shown = false

    private var s: [String: Any] { model.status }
    private var batsy: [String: Any] { dict(s["batsy"]) }

    @State private var natural: CGFloat = 0   // the content's own height, to shrink it when the screen is short

    var body: some View {
        GeometryReader { geo in
            let width = min(geo.size.width - 80, 1680)
            let fit: CGFloat = 1  // never shrunk: the layout is made to fit a 1080p screen as it is
            ZStack {
                Color.black.opacity(0.35).contentShape(Rectangle()).onTapGesture { space.hide() }
                content
                    .frame(width: width)
                    .fixedSize(horizontal: false, vertical: true)
                    .background(GeometryReader { g in Color.clear.preference(key: Natural.self, value: g.size.height) })
                    .scaleEffect(fit * (shown ? 1 : 0.97))
                    .opacity(shown ? 1 : 0)
            }
            .frame(width: geo.size.width, height: geo.size.height)
        }
        .onPreferenceChange(Natural.self) { natural = $0 }
        .environment(\.colorScheme, .dark)
        .onReceive(NotificationCenter.default.publisher(for: .batsySpaceFocus)) { _ in
            shown = false
            withAnimation(.spring(response: 0.32, dampingFraction: 0.86)) { shown = true }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { typing = true }
        }
    }

    /// Everything on one screen, no scrolling: five columns, then the company across the bottom.
    private var content: some View {
        VStack(spacing: 14) {
            header
            askBox
            Grid(horizontalSpacing: 14, verticalSpacing: 14) {
                GridRow(alignment: .top) {
                    VStack(spacing: 14) { controlsCard; roomCard; recentCard }
                    VStack(spacing: 14) { printerCard; musicCard }
                    machinesCard
                    todayCard
                }
            }
            companyCard
            footer
        }
    }

    // --- top ---------------------------------------------------------------------------------------------------------
    private var header: some View {
        HStack(alignment: .lastTextBaseline) {
            TimelineView(.periodic(from: .now, by: 1)) { tl in
                VStack(alignment: .leading, spacing: 0) {
                    Text(tl.date, format: .dateTime.weekday(.wide).day().month(.wide))
                        .font(.system(size: 15, weight: .medium)).foregroundStyle(.secondary)
                    Text(tl.date, format: .dateTime.hour(.twoDigits(amPM: .omitted)).minute())
                        .font(.system(size: 44, weight: .semibold, design: .rounded)).monospacedDigit()
                }
            }
            Spacer()
            HStack(spacing: 8) {
                Circle().fill(stateColor).frame(width: 7, height: 7)
                Text(stateLine).font(.system(size: 12, weight: .medium))
            }
            .padding(.horizontal, 12).padding(.vertical, 7)
            .background(Capsule().fill(.white.opacity(0.08)))
            .overlay(Capsule().strokeBorder(.white.opacity(0.08), lineWidth: 0.5))
        }
    }

    private var stateColor: Color {
        if !model.connected { return .orange }
        switch str(batsy["state"]) {
        case "listening": return .red
        case "thinking": return .yellow
        case "speaking": return .green
        default: return .white.opacity(0.5)
        }
    }

    private var stateLine: String {
        if !model.connected { return "Can't reach the laptop" }
        let st = str(batsy["state"]), status = str(batsy["status"])
        var bits = ["Batsy · " + (status.isEmpty ? (st.isEmpty ? "connected" : st) : status)]
        if batsy["voice_muted"] as? Bool == true { bits.append("muted") }
        if batsy["listening_paused"] as? Bool == true { bits.append("mic off") }
        return bits.joined(separator: " · ")
    }

    private var askBox: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                BatShape().fill(.white.opacity(0.9)).frame(width: 24, height: 13)
                TextField("", text: $model.input, prompt: Text("Ask Batsy, or start something").foregroundStyle(.white.opacity(0.35)))
                    .textFieldStyle(.plain).font(.system(size: 19))
                    .focused($typing)
                    .onSubmit { space.ask() }
                if model.busy {
                    ProgressView().controlSize(.small)
                } else if !model.input.isEmpty {
                    Text("↩").font(.system(size: 12, weight: .medium)).foregroundStyle(.tertiary)
                }
            }
            .padding(.horizontal, 18).padding(.vertical, 15)
            .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(.white.opacity(0.09)))
            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(.white.opacity(0.1), lineWidth: 0.5))
            HStack(spacing: 8) {
                ForEach([("magnifyingglass", "Research "), ("bell", "Remind me to "), ("play", "Play "),
                         ("doc", "Find the file "), ("cube", "Print "), ("waveform.path.ecg", "What's my status?")], id: \.1) { icon, p in
                    Button {
                        model.input = p
                        typing = true
                        if p.hasSuffix("?") { space.ask() }
                    } label: {
                        Label(p.trimmingCharacters(in: .whitespaces), systemImage: icon)
                    }
                    .buttonStyle(Chip())
                }
                Spacer()
            }
            if !model.reply.isEmpty {
                Text(markdown(model.reply)).font(.system(size: 14)).textSelection(.enabled).lineSpacing(2).lineLimit(3)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(16)
                    .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(.white.opacity(0.06)))
            } else if !str(batsy["said"]).isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    if !str(batsy["you"]).isEmpty {
                        Text(str(batsy["you"])).foregroundStyle(.white.opacity(0.45)).lineLimit(1)
                        Image(systemName: "arrow.right").font(.system(size: 9)).foregroundStyle(.white.opacity(0.3))
                    }
                    Text(str(batsy["said"])).foregroundStyle(.white.opacity(0.7)).lineLimit(1)
                }
                .font(.system(size: 12)).padding(.horizontal, 4)
            }
        }
    }

    // --- cards -------------------------------------------------------------------------------------------------------
    private var controlsCard: some View {
        let muted = batsy["voice_muted"] as? Bool == true, micOff = batsy["listening_paused"] as? Bool == true
        return Card("Batsy", symbol: "slider.horizontal.3", tint: Tint.batsy) {
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 4), spacing: 14) {
                Toggle1("Stop", "stop.fill") { space.run("/api/batsy", ["action": "stop"]) }
                Toggle1(muted ? "Muted" : "Voice", muted ? "speaker.slash.fill" : "speaker.wave.2.fill", on: !muted) {
                    space.run("/api/web/remote", ["action": "self", "what": muted ? "unmute" : "mute"])
                }
                Toggle1(micOff ? "Mic off" : "Mic", micOff ? "mic.slash.fill" : "mic.fill", on: !micOff) {
                    space.run("/api/web/remote", ["action": "self", "what": micOff ? "mic_on" : "mic_off"])
                }
                Toggle1("Quieter", "speaker.wave.1.fill") { space.run("/api/web/remote", ["action": "self", "what": "quieter"]) }
                Toggle1("Update", "arrow.down") { space.run("/api/web/remote", ["action": "update"]) }
                Toggle1("Restart", "arrow.clockwise") { space.run("/api/web/remote", ["action": "restart"]) }
                Toggle1("Website", "safari.fill") {
                    if let u = try? Batsy.shared.url("/web/") { NSWorkspace.shared.open(u) }
                    space.hide()
                }
                Toggle1("Settings", "gearshape.fill") {
                    space.hide()
                    (NSApp.delegate as? AppDelegate)?.openSettings()
                }
            }
        }
    }

    private var roomCard: some View {
        Card("Room", symbol: "lightbulb.fill", tint: Tint.room) {
            HStack(spacing: 10) {
                Wide("On", "lightbulb.fill", on: model.lightsOn == true, tint: Tint.room) { space.lights(true) }
                Wide("Off", "lightbulb.slash", on: model.lightsOn == false) { space.lights(false) }
            }
        }
    }

    private var printerCard: some View {
        let p = dict(s["printer"])
        let printing = p["printing"] as? Bool == true, paused = p["paused"] as? Bool == true
        let pct = num(p["progress"]) ?? 0
        let job = str(p["job"]).components(separatedBy: " · ").last ?? ""
        let connected = !p.isEmpty && p["connected"] as? Bool != false
        let noz = num(p["hotend"]) ?? 0, nozT = num(p["hotend_target"]) ?? 0
        let bed = num(p["bed"]) ?? 0, bedT = num(p["bed_target"]) ?? 0
        return Card("Printer", symbol: "cube.fill", tint: Tint.printer) {
            if !connected {
                Empty(p.isEmpty ? "No printer" : "Not connected")
            } else {
                HStack(alignment: .top, spacing: 12) {
                    // the camera, small (a new picture every 2 s while the Space is open)
                    ZStack {
                        RoundedRectangle(cornerRadius: 10, style: .continuous).fill(.black.opacity(0.35))
                        if let img = model.camera {
                            Image(nsImage: img).resizable().aspectRatio(contentMode: .fill)
                        } else {
                            Image(systemName: "video.slash").foregroundStyle(.white.opacity(0.25))
                        }
                    }
                    .frame(width: 96, height: 72)
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    VStack(alignment: .leading, spacing: 3) {
                        Text(printing ? (job.isEmpty ? "Printing" : job) : (p["done"] as? Bool == true ? "Finished" : "Ready"))
                            .font(.system(size: 14, weight: .semibold)).lineLimit(1)
                        if printing {
                            Text("\(Int(pct)) %\(paused ? " · paused" : "")")
                                .font(.system(size: 20, weight: .semibold, design: .rounded)).monospacedDigit()
                            if let r = num(p["remaining_s"]) {
                                Text("\(dur(r)) left · done \(clock(Date().timeIntervalSince1970 + r))")
                                    .font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                            }
                        } else {
                            Text("Bed is free").font(.system(size: 11)).foregroundStyle(.secondary)
                        }
                    }
                    Spacer(minLength: 0)
                }
                if printing {
                    GeometryReader { g in
                        ZStack(alignment: .leading) {
                            Capsule().fill(.white.opacity(0.1))
                            Capsule().fill(paused ? Color.white.opacity(0.5) : Tint.printer)
                                .frame(width: max(6, g.size.width * pct / 100))
                        }
                    }
                    .frame(height: 6)
                }
                HStack(spacing: 6) {
                    Stat("\(Int(noz))°" + (nozT > 0 ? " / \(Int(nozT))°" : ""), "nozzle")
                    Stat("\(Int(bed))°" + (bedT > 0 ? " / \(Int(bedT))°" : ""), "bed")
                    Spacer(minLength: 0)
                }
                if !str(p["error"]).isEmpty {
                    Label(str(p["error"]), systemImage: "exclamationmark.triangle.fill").font(.system(size: 11))
                        .foregroundStyle(.orange).lineLimit(1)
                }
                HStack(spacing: 8) {
                    if printing {
                        Wide(paused ? "Resume" : "Pause", paused ? "play.fill" : "pause.fill") {
                            space.run("/api/printer", ["action": paused ? "resume" : "pause"])
                        }
                        if model.confirmCancel {
                            Wide("Really cancel?", "xmark.octagon.fill", on: true, tint: .red) {
                                model.confirmCancel = false
                                space.run("/api/printer", ["action": "cancel"])
                            }
                        } else {
                            Wide("Cancel", "xmark") { model.confirmCancel = true }
                        }
                    } else {
                        Wide("Preheat", "flame.fill") { space.run("/api/printer", ["action": "preheat"]) }
                        Wide("Cool", "snowflake") { space.run("/api/printer", ["action": "cool"]) }
                    }
                }
            }
        }
    }

    private var musicCard: some View {
        let sp = dict(s["spotify"])
        let playing = sp["playing"] as? Bool ?? false
        return Card("Music", symbol: "music.note", tint: Tint.music) {
            HStack(spacing: 12) {
                RoundedRectangle(cornerRadius: 10, style: .continuous).fill(.white.opacity(0.08))
                    .overlay(Image(systemName: "music.note").font(.system(size: 20)).foregroundStyle(.white.opacity(0.4)))
                    .frame(width: 52, height: 52)
                VStack(alignment: .leading, spacing: 2) {
                    Text(str(sp["title"]).isEmpty ? "Not playing" : str(sp["title"]))
                        .font(.system(size: 14, weight: .semibold)).lineLimit(1)
                    Text(str(sp["artist"]).isEmpty ? "Spotify" : str(sp["artist"]))
                        .font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 0)
            }
            HStack(spacing: 28) {
                Spacer()
                Plain("backward.fill", 17) { space.run("/api/spotify", ["action": "previous"]) }
                Plain(playing ? "pause.fill" : "play.fill", 24) { space.run("/api/spotify", ["action": "toggle"]) }
                Plain("forward.fill", 17) { space.run("/api/spotify", ["action": "next"]) }
                Spacer()
            }
            .padding(.top, 2)
        }
    }

    private var machinesCard: some View {
        let ms = list(s["machines"])
        return Card("Machines", symbol: "desktopcomputer", tint: Tint.machines) {
            if ms.isEmpty { Empty("No machines") }
            ForEach(Array(ms.enumerated()), id: \.offset) { i, m in
                let online = m["online"] as? Bool == true
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 8) {
                        Image(systemName: icon(for: str(m["kind"]))).font(.system(size: 12)).foregroundStyle(.secondary)
                            .frame(width: 18)
                        Text(str(m["name"])).font(.system(size: 14, weight: .semibold))
                        Spacer()
                        if let b = num(m["battery"]) {
                            Label("\(Int(b))%", systemImage: m["charging"] as? Bool == true ? "battery.100.bolt" : "battery.75")
                                .font(.system(size: 11)).foregroundStyle(.secondary)
                        } else if !online {
                            Text("Offline").font(.system(size: 11)).foregroundStyle(.tertiary)
                        }
                    }
                    if online {
                        HStack(spacing: 0) {
                            Mini(label: "CPU", value: num(m["cpu"]) ?? 0, text: "\(Int(num(m["cpu"]) ?? 0))")
                            Mini(label: "RAM", value: num(m["ram"]) ?? 0, text: "\(Int(num(m["ram"]) ?? 0))")
                            let t = num(m["temp"])
                            Mini(label: "°C", value: t ?? 0, text: t.map { "\(Int($0))" } ?? "–", hot: (t ?? 0) >= 90)
                            Mini(label: "Disk", value: num(m["disk"]) ?? 0, text: "\(Int(num(m["disk"]) ?? 0))")
                        }
                    }
                    if str(m["kind"]) == "pc" {
                        HStack(spacing: 8) {
                            if online {
                                Wide("Lock", "lock.fill") { space.run("/api/pc", ["action": "lock"]) }
                                Wide("Sleep", "moon.fill") { space.run("/api/pc", ["action": "sleep"]) }
                            } else {
                                Wide("Wake", "power") { space.run("/api/pc", ["action": "wake"]) }
                            }
                        }
                    }
                }
                if i < ms.count - 1 { Divider().overlay(.white.opacity(0.06)) }
            }
        }
    }

    private func icon(for kind: String) -> String {
        switch kind {
        case "laptop": return "laptopcomputer"
        case "pc": return "pc"
        case "ai": return "cpu"
        default: return "desktopcomputer"
        }
    }

    private var todayCard: some View {
        let today = list(batsy["today"]), coming = list(batsy["coming"])
        let next = dict(batsy["next_reminder"])
        return Card("Today", symbol: "checklist", tint: Tint.today) {
            if let at = num(next["at"]) {
                HStack(alignment: .top, spacing: 10) {
                    Text(clock(at)).font(.system(size: 12, weight: .semibold)).monospacedDigit().foregroundStyle(Tint.today)
                    Text(str(next["what"])).font(.system(size: 12)).lineLimit(2)
                }
            }
            ForEach(Array(today.prefix(4).enumerated()), id: \.offset) { _, t in
                Row(icon: t["done"] as? Bool == true ? "checkmark.circle.fill" : "circle", text: str(t["text"]))
            }
            ForEach(Array(coming.prefix(3).enumerated()), id: \.offset) { _, t in
                Row(icon: "calendar", text: str(t["text"]), detail: str(t["when"]))
            }
            if today.isEmpty && coming.isEmpty && next.isEmpty { Empty("Nothing due") }
        }
    }

    private var recentCard: some View {
        let ev = list(s["events"])
        return Card("Recent", symbol: "bell.fill", tint: Tint.recent) {
            if ev.isEmpty { Empty("All quiet") }
            ForEach(Array(ev.prefix(3).enumerated()), id: \.offset) { _, e in
                Row(icon: "circle.fill", text: str(e["text"]).isEmpty ? str(e["title"]) : str(e["text"]),
                    detail: num(e["t"]).map(ago) ?? "", small: true)
            }
        }
    }


    // --- the company ---------------------------------------------------------------------------------------------------
    private var companyCard: some View {
        let sh = model.shop
        return Card("Company", symbol: "building.2.fill", tint: Tint.company) {
            if sh.isEmpty {
                Empty("Loading the company…")
            } else {
                Text(str(sh["today"])).font(.system(size: 12)).foregroundStyle(.secondary)
                HStack(alignment: .top, spacing: 14) {
                    moneyPane.frame(width: 230)
                    Divider().overlay(.white.opacity(0.06))
                    ordersPane.frame(width: 400)
                    Divider().overlay(.white.opacity(0.06))
                    queuePane.frame(width: 360)
                    Divider().overlay(.white.opacity(0.06))
                    activityPane.frame(maxWidth: .infinity)
                }
            }
        }
    }

    private func rupees(_ v: Double?) -> String {
        let f = NumberFormatter()
        f.numberStyle = .decimal
        f.maximumFractionDigits = 0
        f.locale = Locale(identifier: "en_IN")
        return "₹" + (f.string(from: NSNumber(value: v ?? 0)) ?? "0")
    }

    private var moneyPane: some View {
        let m = dict(model.shop["month"])
        let fail = num(m["failure_rate"]) ?? 0
        return VStack(alignment: .leading, spacing: 12) {
            Pane("Last 30 days")
            VStack(alignment: .leading, spacing: 0) {
                Text(rupees(num(m["revenue"]))).font(.system(size: 30, weight: .semibold, design: .rounded))
                Text("revenue · \(Int(num(m["orders_delivered"]) ?? 0)) delivered").font(.system(size: 11)).foregroundStyle(.secondary)
            }
            HStack(spacing: 6) {
                Figure(rupees(num(m["profit"])), "profit")
                Figure(rupees(num(m["owed"])), "owed", tint: (num(m["owed"]) ?? 0) > 0 ? Tint.printer : nil)
            }
            HStack(spacing: 6) {
                Figure("\(Int((fail * 100).rounded()))%", "failed prints", tint: fail > 0.25 ? .orange : nil)
                Figure("\(Int((num(m["print_hours"]) ?? 0).rounded())) h", "printing")
            }
        }
    }

    private var ordersPane: some View {
        let os = model.orders
        return VStack(alignment: .leading, spacing: 10) {
            Pane("Open orders · \(os.count)")
            if os.isEmpty { Empty("No open orders") }
            ForEach(Array(os.prefix(4).enumerated()), id: \.offset) { _, o in
                let cust = str(dict(o["customer"])["name"])
                let due = str(o["due"])
                let late = !due.isEmpty && due < String(ISO8601DateFormatter().string(from: Date()).prefix(10))
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(str(o["code"]).replacingOccurrences(of: "PD-", with: ""))
                        .font(.system(size: 11, weight: .medium)).monospacedDigit().foregroundStyle(.secondary)
                        .frame(width: 58, alignment: .leading)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(cust.isEmpty ? "—" : cust).font(.system(size: 12, weight: .medium)).lineLimit(1)
                        Text(str(o["title"]).components(separatedBy: "\n").first ?? "").font(.system(size: 11))
                            .foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer(minLength: 4)
                    VStack(alignment: .trailing, spacing: 1) {
                        Text(rupees(num(o["charge"]) ?? num(o["price"]))).font(.system(size: 12, weight: .medium)).monospacedDigit()
                        Text(str(o["status"]) == "quote" ? "quote" : (due.isEmpty ? str(o["status"]) : "due \(due.suffix(5))"))
                            .font(.system(size: 10)).foregroundStyle(late ? Color.red : Color.secondary)
                    }
                }
            }
        }
    }

    private var queuePane: some View {
        let q = list(model.shop["queue"])
        let printing = dict(s["printer"])["printing"] as? Bool == true
        return VStack(alignment: .leading, spacing: 10) {
            Pane("Print queue · \(q.count)")
            if q.isEmpty { Empty("Nothing queued") }
            ForEach(Array(q.prefix(4).enumerated()), id: \.offset) { _, j in
                let jid = Int(num(j["id"]) ?? 0)
                let st = str(j["status"])
                HStack(alignment: .center, spacing: 8) {
                    Circle().fill(st == "failed" ? Color.red : (st == "printing" ? Tint.printer : Color.white.opacity(0.35)))
                        .frame(width: 6, height: 6)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(str(j["part"])).font(.system(size: 12, weight: .medium)).lineLimit(1)
                        Text("\(str(j["customer"])) · \(String(format: "%.1f", num(j["left_hours"]) ?? 0)) h · \(st)")
                            .font(.system(size: 10.5)).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer(minLength: 4)
                    if st == "failed" {
                        Small("Reprint") { space.run("/api/shop/queue", ["action": "reprint", "id": jid]); space.forceShop() }
                    } else if st != "printing" && !printing {
                        if model.confirmPrint == jid {
                            Small("Bed clear? Print", tint: Tint.printer) {
                                model.confirmPrint = nil
                                space.run("/api/shop/queue", ["action": "print", "id": jid])
                                space.forceShop()
                            }
                        } else {
                            Small("Print") { model.confirmPrint = jid }
                        }
                    }
                }
            }
        }
    }

    private var activityPane: some View {
        let ev = list(model.shop["events"])
        return VStack(alignment: .leading, spacing: 10) {
            Pane("Activity")
            if ev.isEmpty { Empty("Nothing yet") }
            ForEach(Array(ev.prefix(5).enumerated()), id: \.offset) { _, e in
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(str(e["text"])).font(.system(size: 11)).foregroundStyle(.white.opacity(0.85)).lineLimit(2)
                    Spacer(minLength: 2)
                    Text(num(e["t"]).map(ago) ?? "").font(.system(size: 10)).foregroundStyle(.tertiary)
                }
            }
        }
    }

    private var footer: some View {
        HStack {
            Text(model.toast).font(.system(size: 12)).foregroundStyle(.white.opacity(0.7)).lineLimit(1)
                .animation(.easeOut(duration: 0.2), value: model.toast)
            Spacer()
            Text("esc").font(.system(size: 10, weight: .semibold)).padding(.horizontal, 5).padding(.vertical, 2)
                .background(RoundedRectangle(cornerRadius: 4).strokeBorder(.white.opacity(0.25), lineWidth: 0.8))
                .foregroundStyle(.white.opacity(0.45))
            Text("to close").font(.system(size: 11)).foregroundStyle(.white.opacity(0.35))
        }
        .padding(.horizontal, 4)
    }
}

// --- pieces ---------------------------------------------------------------------------------------------------------
struct Card<Content: View>: View {
    let title: String
    let symbol: String
    let tint: Color
    @ViewBuilder let content: Content

    init(_ title: String, symbol: String, tint: Color, @ViewBuilder content: () -> Content) {
        self.title = title
        self.symbol = symbol
        self.tint = tint
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 8) {
                RoundedRectangle(cornerRadius: 6, style: .continuous).fill(tint)
                    .overlay(Image(systemName: symbol).font(.system(size: 11, weight: .semibold)).foregroundStyle(.white))
                    .frame(width: 22, height: 22)
                Text(title).font(.system(size: 12, weight: .semibold))
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 20, style: .continuous).fill(.white.opacity(0.075)))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).strokeBorder(.white.opacity(0.09), lineWidth: 0.5))
    }
}

/// A round control with its name under it (Control Center's buttons). White when it's on.
struct Toggle1: View {
    let title: String
    let symbol: String
    var on = false
    let action: () -> Void

    init(_ title: String, _ symbol: String, on: Bool = false, action: @escaping () -> Void) {
        self.title = title
        self.symbol = symbol
        self.on = on
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            VStack(spacing: 6) {
                Image(systemName: symbol).font(.system(size: 15, weight: .medium))
                    .foregroundStyle(on ? Color.black : Color.white)
                    .frame(width: 42, height: 42)
                    .background(Circle().fill(on ? Color.white : Color.white.opacity(0.12)))
                Text(title).font(.system(size: 10.5)).foregroundStyle(.white.opacity(0.75)).lineLimit(1)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(Press())
    }
}

/// A wide button: icon and words. Filled with its colour when it's the current state.
struct Wide: View {
    let title: String
    let symbol: String
    var on = false
    var tint: Color = .white
    let action: () -> Void

    init(_ title: String, _ symbol: String, on: Bool = false, tint: Color = .white, action: @escaping () -> Void) {
        self.title = title
        self.symbol = symbol
        self.on = on
        self.tint = tint
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            HStack(spacing: 7) {
                Image(systemName: symbol).font(.system(size: 12, weight: .medium))
                Text(title).font(.system(size: 12, weight: .medium)).lineLimit(1)
            }
            .foregroundStyle(on ? (tint == .white ? Color.black : Color.white) : Color.white)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 9)
            .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(on ? tint : Color.white.opacity(0.1)))
            .contentShape(Rectangle())
        }
        .buttonStyle(Press())
    }
}

struct Plain: View {
    let symbol: String
    let size: CGFloat
    let action: () -> Void

    init(_ symbol: String, _ size: CGFloat, action: @escaping () -> Void) {
        self.symbol = symbol
        self.size = size
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: size)).foregroundStyle(.white).frame(width: 34, height: 34)
                .contentShape(Rectangle())
        }
        .buttonStyle(Press())
    }
}

struct Press: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.94 : 1)
            .opacity(configuration.isPressed ? 0.8 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

struct Chip: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12, weight: .medium))
            .foregroundStyle(.white.opacity(0.85))
            .padding(.horizontal, 11).padding(.vertical, 6)
            .background(Capsule().fill(.white.opacity(configuration.isPressed ? 0.16 : 0.08)))
            .overlay(Capsule().strokeBorder(.white.opacity(0.08), lineWidth: 0.5))
    }
}

struct Ring<Inner: View>: View {
    let value: Double
    let tint: Color
    var width: CGFloat = 6
    @ViewBuilder let inner: Inner

    var body: some View {
        ZStack {
            Circle().stroke(.white.opacity(0.1), lineWidth: width)
            Circle().trim(from: 0, to: max(0.001, min(1, value)))
                .stroke(tint, style: StrokeStyle(lineWidth: width, lineCap: .round))
                .rotationEffect(.degrees(-90))
                .animation(.easeOut(duration: 0.5), value: value)
            inner
        }
    }
}

/// A small ring with a number in it and a word under it (CPU, RAM…).
struct Mini: View {
    let label: String
    let value: Double
    let text: String
    var hot = false

    var body: some View {
        VStack(spacing: 5) {
            Ring(value: value / 100, tint: hot ? .orange : .white.opacity(0.85), width: 3.5) {
                Text(text).font(.system(size: 12, weight: .semibold, design: .rounded)).monospacedDigit()
            }
            .frame(width: 40, height: 40)
            Text(label).font(.system(size: 10)).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
    }
}

struct Usage: View {
    let label: String
    let pct: Double
    let reset: Double?

    var body: some View {
        HStack(spacing: 10) {
            Ring(value: pct / 100, tint: pct >= 85 ? .orange : Color(red: 0.85, green: 0.47, blue: 0.34), width: 5) {
                Text("\(Int(pct.rounded()))").font(.system(size: 12, weight: .semibold, design: .rounded)).monospacedDigit()
            }
            .frame(width: 44, height: 44)
            VStack(alignment: .leading, spacing: 1) {
                Text(label).font(.system(size: 12, weight: .medium))
                Text(reset.map { "resets \(clock($0))" } ?? "%").font(.system(size: 10)).foregroundStyle(.secondary)
            }
        }
    }
}

struct Stat: View {
    let value: String
    let label: String
    init(_ value: String, _ label: String) {
        self.value = value
        self.label = label
    }

    var body: some View {
        HStack(spacing: 4) {
            Text(value).font(.system(size: 11, weight: .semibold)).monospacedDigit()
            Text(label).font(.system(size: 10)).foregroundStyle(.secondary)
        }
        .padding(.horizontal, 7).padding(.vertical, 3)
        .background(Capsule().fill(.white.opacity(0.08)))
    }
}

struct Row: View {
    let icon: String
    let text: String
    var detail = ""
    var small = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: icon).font(.system(size: small ? 5 : 11)).foregroundStyle(.secondary).frame(width: 12)
            Text(text).font(.system(size: 12)).foregroundStyle(.white.opacity(0.9)).lineLimit(2)
            Spacer(minLength: 4)
            if !detail.isEmpty { Text(detail).font(.system(size: 11)).foregroundStyle(.tertiary) }
        }
    }
}

struct Empty: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(.system(size: 12)).foregroundStyle(.white.opacity(0.35)) }
}

struct Pane: View {
    let title: String
    init(_ title: String) { self.title = title }
    var body: some View {
        Text(title.uppercased()).font(.system(size: 10, weight: .semibold)).tracking(0.4).foregroundStyle(.white.opacity(0.4))
    }
}

/// A number with a word under it, in a soft box.
struct Figure: View {
    let value: String
    let label: String
    var tint: Color?
    init(_ value: String, _ label: String, tint: Color? = nil) {
        self.value = value
        self.label = label
        self.tint = tint
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(value).font(.system(size: 14, weight: .semibold, design: .rounded)).monospacedDigit()
                .foregroundStyle(tint ?? .white)
            Text(label).font(.system(size: 10)).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 10).padding(.vertical, 7)
        .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(.white.opacity(0.06)))
    }
}

struct Small: View {
    let title: String
    var tint: Color?
    let action: () -> Void
    init(_ title: String, tint: Color? = nil, action: @escaping () -> Void) {
        self.title = title
        self.tint = tint
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            Text(title).font(.system(size: 11, weight: .medium)).foregroundStyle(.white)
                .padding(.horizontal, 9).padding(.vertical, 4)
                .background(Capsule().fill(tint ?? Color.white.opacity(0.12)))
        }
        .buttonStyle(Press())
    }
}

private struct Natural: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = max(value, nextValue()) }
}

