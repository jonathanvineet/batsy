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
        let blur = NSVisualEffectView()
        blur.material = .fullScreenUI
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
        }
    }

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
    if s < 60 { return "just now" }
    if s < 3600 { return "\(Int(s / 60)) min ago" }
    if s < 86400 { return "\(Int(s / 3600)) h ago" }
    return "\(Int(s / 86400)) d ago"
}

private func clock(_ t: Double) -> String {
    let f = DateFormatter()
    f.dateFormat = Calendar.current.isDateInToday(Date(timeIntervalSince1970: t)) ? "HH:mm" : "EEE HH:mm"
    return f.string(from: Date(timeIntervalSince1970: t))
}

struct SpaceView: View {
    @ObservedObject var model: SpaceModel
    let space: Space
    @FocusState private var typing: Bool

    private var s: [String: Any] { model.status }
    private var batsy: [String: Any] { dict(s["batsy"]) }

    var body: some View {
        ZStack {
            Color.black.opacity(0.25).contentShape(Rectangle()).onTapGesture { space.hide() }
            VStack(alignment: .leading, spacing: 18) {
                header
                askBox
                HStack(alignment: .top, spacing: 14) {
                    VStack(spacing: 14) { controlsCard; todayCard }.frame(maxWidth: .infinity)
                    VStack(spacing: 14) { printerCard; musicCard; homeCard }.frame(maxWidth: .infinity)
                    VStack(spacing: 14) { machinesCard; claudeCard; eventsCard }.frame(maxWidth: .infinity)
                }
                footer
            }
            .padding(28)
            .frame(maxWidth: 1180)
            .background(RoundedRectangle(cornerRadius: 22, style: .continuous).fill(Color(nsColor: .windowBackgroundColor).opacity(0.72)))
            .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.5))
            .shadow(color: .black.opacity(0.25), radius: 30, y: 12)
            .padding(40)
        }
        .onReceive(NotificationCenter.default.publisher(for: .batsySpaceFocus)) { _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { typing = true }
        }
    }

    // --- top ---------------------------------------------------------------------------------------------------------
    private var header: some View {
        HStack(alignment: .center, spacing: 12) {
            BatShape().fill(Color.primary.opacity(0.85)).frame(width: 30, height: 16)
            VStack(alignment: .leading, spacing: 2) {
                Text("Batsy").font(.system(size: 20, weight: .semibold))
                Text(stateLine).font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            if !model.connected {
                Label("Can't reach the laptop", systemImage: "wifi.exclamationmark").font(.system(size: 12))
                    .foregroundStyle(.orange)
            }
            Text("Esc to close").font(.system(size: 11)).foregroundStyle(.tertiary)
        }
    }

    private var stateLine: String {
        let st = str(batsy["state"]), status = str(batsy["status"])
        var bits = [status.isEmpty ? (st.isEmpty ? "connected" : st.capitalized) : status]
        if batsy["voice_muted"] as? Bool == true { bits.append("voice muted") }
        if batsy["listening_paused"] as? Bool == true { bits.append("mic off") }
        return bits.joined(separator: " · ")
    }

    private var askBox: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Image(systemName: "sparkle").foregroundStyle(.secondary)
                TextField("Ask Batsy, or start something…", text: $model.input)
                    .textFieldStyle(.plain).font(.system(size: 16))
                    .focused($typing)
                    .onSubmit { space.ask() }
                if model.busy { ProgressView().controlSize(.small) }
            }
            .padding(.horizontal, 14).padding(.vertical, 11)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color.primary.opacity(0.06)))
            HStack(spacing: 8) {
                ForEach(["Research ", "Remind me to ", "Play ", "Find the file ", "Print ", "What's my status?"], id: \.self) { p in
                    Button(p.trimmingCharacters(in: .whitespaces)) {
                        model.input = p
                        typing = true
                        if p.hasSuffix("?") { space.ask() }
                    }
                    .buttonStyle(Chip())
                }
            }
            if !model.reply.isEmpty {
                Text(markdown(model.reply)).font(.system(size: 13)).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color.primary.opacity(0.04)))
            } else if !str(batsy["said"]).isEmpty {
                HStack(alignment: .top, spacing: 6) {
                    Text("Last:").foregroundStyle(.tertiary)
                    Text("\(str(batsy["you"]).isEmpty ? "" : "“\(str(batsy["you"]))” → ")\(str(batsy["said"]))")
                        .foregroundStyle(.secondary).lineLimit(2)
                }.font(.system(size: 12))
            }
        }
    }

    // --- cards -------------------------------------------------------------------------------------------------------
    private var controlsCard: some View {
        Card("Batsy", symbol: "slider.horizontal.3") {
            let muted = batsy["voice_muted"] as? Bool == true, micOff = batsy["listening_paused"] as? Bool == true
            Grid(horizontalSpacing: 8, verticalSpacing: 8) {
                GridRow {
                    Ctl("Stop talking", "stop.fill") { space.run("/api/batsy", ["action": "stop"]) }
                    Ctl(muted ? "Unmute voice" : "Mute voice", muted ? "speaker.wave.2" : "speaker.slash") {
                        space.run("/api/web/remote", ["action": "self", "what": muted ? "unmute" : "mute"])
                    }
                }
                GridRow {
                    Ctl(micOff ? "Mic on" : "Mic off", micOff ? "mic" : "mic.slash") {
                        space.run("/api/web/remote", ["action": "self", "what": micOff ? "mic_on" : "mic_off"])
                    }
                    Ctl("Quieter / louder", "speaker.wave.1") {
                        space.run("/api/web/remote", ["action": "self", "what": "quieter"])
                    }
                }
                GridRow {
                    Ctl("Update", "arrow.down.circle") { space.run("/api/web/remote", ["action": "update"]) }
                    Ctl("Restart", "arrow.clockwise") { space.run("/api/web/remote", ["action": "restart"]) }
                }
                GridRow {
                    Ctl("Website", "safari") {
                        if let u = try? Batsy.shared.url("/web/") { NSWorkspace.shared.open(u) }
                        space.hide()
                    }
                    Ctl("Settings", "gearshape") {
                        space.hide()
                        (NSApp.delegate as? AppDelegate)?.openSettings()
                    }
                }
            }
        }
    }

    private var todayCard: some View {
        Card("Today", symbol: "checklist") {
            let today = list(batsy["today"]), coming = list(batsy["coming"])
            let next = dict(batsy["next_reminder"])
            if let at = num(next["at"]) {
                Row(icon: "bell", text: str(next["what"]), detail: clock(at))
            }
            ForEach(Array(today.prefix(5).enumerated()), id: \.offset) { _, t in
                Row(icon: t["done"] as? Bool == true ? "checkmark.circle.fill" : "circle", text: str(t["text"]))
            }
            ForEach(Array(coming.prefix(4).enumerated()), id: \.offset) { _, t in
                Row(icon: "calendar", text: str(t["text"]), detail: str(t["when"]))
            }
            if today.isEmpty && coming.isEmpty && next.isEmpty { Empty("Nothing due.") }
        }
    }

    private var printerCard: some View {
        Card("Printer", symbol: "cube") {
            let p = dict(s["printer"])
            if p.isEmpty || p["connected"] as? Bool == false {
                Empty(p.isEmpty ? "No printer." : "The printer isn't connected.")
            } else {
                let printing = p["printing"] as? Bool == true, paused = p["paused"] as? Bool == true
                if printing {
                    let job = str(p["job"]).components(separatedBy: " · ").last ?? ""
                    Text(job.isEmpty ? "Printing" : job).font(.system(size: 13, weight: .medium)).lineLimit(1)
                    ProgressView(value: (num(p["progress"]) ?? 0) / 100).tint(.primary)
                    HStack {
                        Text("\(Int(num(p["progress"]) ?? 0)) %\(paused ? " · paused" : "")")
                        Spacer()
                        if let r = num(p["remaining_s"]) { Text("\(dur(r)) left") }
                    }.font(.system(size: 11)).foregroundStyle(.secondary)
                } else {
                    Text(p["done"] as? Bool == true ? "Finished" : "Idle").font(.system(size: 13, weight: .medium))
                }
                Text("Nozzle \(Int(num(p["hotend"]) ?? 0))° / \(Int(num(p["hotend_target"]) ?? 0))°  ·  Bed \(Int(num(p["bed"]) ?? 0))° / \(Int(num(p["bed_target"]) ?? 0))°")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
                HStack(spacing: 8) {
                    if printing {
                        Ctl(paused ? "Resume" : "Pause", paused ? "play.fill" : "pause.fill") {
                            space.run("/api/printer", ["action": paused ? "resume" : "pause"])
                        }
                        if model.confirmCancel {
                            Ctl("Really cancel?", "xmark.octagon", role: .destructive) {
                                model.confirmCancel = false
                                space.run("/api/printer", ["action": "cancel"])
                            }
                        } else {
                            Ctl("Cancel", "xmark") { model.confirmCancel = true }
                        }
                    } else {
                        Ctl("Preheat", "flame") { space.run("/api/printer", ["action": "preheat"]) }
                        Ctl("Cool down", "snowflake") { space.run("/api/printer", ["action": "cool"]) }
                    }
                }
            }
        }
    }

    private var musicCard: some View {
        Card("Music", symbol: "music.note") {
            let sp = dict(s["spotify"])
            if str(sp["title"]).isEmpty {
                Empty("Nothing playing.")
            } else {
                Text(str(sp["title"])).font(.system(size: 13, weight: .medium)).lineLimit(1)
                Text(str(sp["artist"])).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
            }
            HStack(spacing: 8) {
                Ctl("", "backward.fill") { space.run("/api/spotify", ["action": "previous"]) }
                Ctl("", (sp["playing"] as? Bool ?? false) ? "pause.fill" : "play.fill") {
                    space.run("/api/spotify", ["action": "toggle"])
                }
                Ctl("", "forward.fill") { space.run("/api/spotify", ["action": "next"]) }
            }
        }
    }

    private var homeCard: some View {
        Card("Room", symbol: "lightbulb") {
            HStack(spacing: 8) {
                Ctl("Lights on", "lightbulb.fill") { space.lights(true) }
                Ctl("Lights off", "lightbulb.slash") { space.lights(false) }
            }
        }
    }

    private var machinesCard: some View {
        Card("Machines", symbol: "desktopcomputer") {
            let ms = list(s["machines"])
            if ms.isEmpty { Empty("No machines.") }
            ForEach(Array(ms.enumerated()), id: \.offset) { _, m in
                VStack(alignment: .leading, spacing: 3) {
                    HStack {
                        Circle().fill(m["online"] as? Bool == true ? Color.green : Color.secondary.opacity(0.5))
                            .frame(width: 6, height: 6)
                        Text(str(m["name"])).font(.system(size: 13, weight: .medium))
                        Spacer()
                        if let b = num(m["battery"]) {
                            Text("\(Int(b)) %\(m["charging"] as? Bool == true ? " ⚡︎" : "")")
                                .font(.system(size: 11)).foregroundStyle(.secondary)
                        }
                    }
                    if m["online"] as? Bool == true {
                        let bits = [num(m["cpu"]).map { "CPU \(Int($0)) %" }, num(m["ram"]).map { "RAM \(Int($0)) %" },
                                    num(m["temp"]).map { "\(Int($0))°C" }, num(m["disk_free_gb"]).map { "\(Int($0)) GB free" }]
                        Text(bits.compactMap { $0 }.joined(separator: "  ·  ")).font(.system(size: 11))
                            .foregroundStyle((num(m["temp"]) ?? 0) >= 90 ? Color.orange : Color.secondary)
                    }
                    if str(m["kind"]) == "pc" {
                        HStack(spacing: 8) {
                            if m["online"] as? Bool == true {
                                Ctl("Lock", "lock") { space.run("/api/pc", ["action": "lock"]) }
                                Ctl("Sleep", "moon") { space.run("/api/pc", ["action": "sleep"]) }
                            } else {
                                Ctl("Wake", "power") { space.run("/api/pc", ["action": "wake"]) }
                            }
                        }
                    }
                }
            }
        }
    }

    private var claudeCard: some View {
        Card("Claude", symbol: "gauge.medium") {
            let c = dict(s["claude"])
            let ses = dict(c["session"]), wk = dict(c["week"])
            Meter(label: "This session", pct: num(ses["pct"]) ?? 0, reset: num(ses["resets_at"]))
            Meter(label: "This week", pct: num(wk["pct"]) ?? 0, reset: num(wk["resets_at"]))
            let running = list(c["running"]), sessions = list(c["sessions"])
            if !running.isEmpty || !sessions.isEmpty {
                Text("\(running.count) running · \(sessions.count) open session\(sessions.count == 1 ? "" : "s")")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
            }
        }
    }

    private var eventsCard: some View {
        Card("Recent", symbol: "bell.badge") {
            let ev = list(s["events"])
            if ev.isEmpty { Empty("Nothing new.") }
            ForEach(Array(ev.prefix(4).enumerated()), id: \.offset) { _, e in
                Row(icon: "exclamationmark.circle", text: str(e["text"]).isEmpty ? str(e["title"]) : str(e["text"]),
                    detail: num(e["t"]).map(ago) ?? "")
            }
        }
    }

    private var footer: some View {
        HStack {
            Text(model.toast).font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(1)
            Spacer()
            Text("Top-right corner opens this · \(HotAction.space.shortcut.isNone ? "" : HotAction.space.shortcut.display + " · ")menu bar bat → Batsy Space")
                .font(.system(size: 11)).foregroundStyle(.tertiary)
        }
    }
}

// --- pieces ---------------------------------------------------------------------------------------------------------
struct Card<Content: View>: View {
    let title: String
    let symbol: String
    @ViewBuilder let content: Content

    init(_ title: String, symbol: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.symbol = symbol
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            Label(title, systemImage: symbol).font(.system(size: 11, weight: .semibold)).foregroundStyle(.secondary)
                .textCase(.uppercase)
            content
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color.primary.opacity(0.05)))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Color.primary.opacity(0.06), lineWidth: 0.5))
    }
}

struct Ctl: View {
    let title: String
    let symbol: String
    var role: ButtonRole?
    let action: () -> Void

    init(_ title: String, _ symbol: String, role: ButtonRole? = nil, action: @escaping () -> Void) {
        self.title = title
        self.symbol = symbol
        self.role = role
        self.action = action
    }

    var body: some View {
        Button(role: role, action: action) {
            HStack(spacing: 6) {
                Image(systemName: symbol).frame(width: 14)
                if !title.isEmpty { Text(title).lineLimit(1) }
            }
            .font(.system(size: 12))
            .frame(maxWidth: title.isEmpty ? nil : .infinity, alignment: .leading)
            .padding(.horizontal, 10).padding(.vertical, 7)
            .contentShape(Rectangle())
        }
        .buttonStyle(CtlStyle(destructive: role == .destructive))
    }
}

struct CtlStyle: ButtonStyle {
    var destructive = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(destructive ? Color.red : Color.primary)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(Color.primary.opacity(configuration.isPressed ? 0.14 : 0.07)))
    }
}

struct Chip: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12))
            .padding(.horizontal, 10).padding(.vertical, 5)
            .background(Capsule().fill(Color.primary.opacity(configuration.isPressed ? 0.14 : 0.06)))
    }
}

struct Row: View {
    let icon: String
    let text: String
    var detail = ""

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: icon).font(.system(size: 11)).foregroundStyle(.secondary).frame(width: 14)
            Text(text).font(.system(size: 12)).lineLimit(2)
            Spacer(minLength: 4)
            if !detail.isEmpty { Text(detail).font(.system(size: 11)).foregroundStyle(.tertiary) }
        }
    }
}

struct Empty: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(.system(size: 12)).foregroundStyle(.tertiary) }
}

struct Meter: View {
    let label: String
    let pct: Double
    let reset: Double?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(label).font(.system(size: 12))
                Spacer()
                Text("\(Int(pct.rounded())) %").font(.system(size: 12)).monospacedDigit()
            }
            ProgressView(value: min(1, pct / 100)).tint(pct >= 85 ? .orange : .primary)
            if let r = reset { Text("Resets \(clock(r))").font(.system(size: 10)).foregroundStyle(.tertiary) }
        }
    }
}
