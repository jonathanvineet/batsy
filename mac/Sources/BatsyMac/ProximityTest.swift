import AppKit
import CoreBluetooth
import SwiftUI

/// A test: can this Mac hear your iPhone's Bluetooth, and how does the signal change as you walk around?
/// Lists the Apple devices nearby by signal strength. Pick yours, then walk away and back and watch the graph.
/// Nothing is connected or sent anywhere; the pick is remembered (proximity.phone) for the real feature later.
final class ProximityModel: NSObject, ObservableObject, CBCentralManagerDelegate {
    struct Device: Identifiable {
        let id: UUID
        var name: String
        var kind: String
        var rssi: [(t: Date, v: Double)] = []
        var last = Date()
        var smooth: Double = -100
    }

    @Published var devices: [UUID: Device] = [:]
    @Published var state = "Starting Bluetooth…"
    @Published var picked: UUID? = UserDefaults.standard.string(forKey: "proximity.phone").flatMap(UUID.init)
    private var central: CBCentralManager?
    private var tick: Timer?

    func start() {
        if central == nil { central = CBCentralManager(delegate: self, queue: .main) }
        tick?.invalidate()
        tick = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.prune() }
    }

    func stop() {
        central?.stopScan()
        tick?.invalidate()
    }

    func pick(_ id: UUID?) {
        picked = id
        UserDefaults.standard.set(id?.uuidString, forKey: "proximity.phone")
    }

    func centralManagerDidUpdateState(_ c: CBCentralManager) {
        switch c.state {
        case .poweredOn:
            state = "Listening…"
            c.scanForPeripherals(withServices: nil, options: [CBCentralManagerScanOptionAllowDuplicatesKey: true])
        case .unauthorized: state = "Batsy isn't allowed to use Bluetooth: System Settings → Privacy & Security → Bluetooth → Batsy."
        case .poweredOff: state = "Bluetooth is off. Turn it on in Control Center."
        case .unsupported: state = "This Mac's Bluetooth can't scan."
        default: state = "Waiting for Bluetooth…"
        }
    }

    func centralManager(_ c: CBCentralManager, didDiscover p: CBPeripheral, advertisementData ad: [String: Any],
                        rssi RSSI: NSNumber) {
        let v = RSSI.doubleValue
        guard v < 0, v > -110 else { return }  // 127 = not available
        guard let kind = Self.appleKind(ad[CBAdvertisementDataManufacturerDataKey] as? Data) else { return }  // Apple only
        let now = Date()
        var d = devices[p.identifier] ?? Device(id: p.identifier, name: "", kind: kind, smooth: v)
        if let n = p.name ?? ad[CBAdvertisementDataLocalNameKey] as? String, !n.isEmpty { d.name = n }
        d.kind = kind
        d.last = now
        d.rssi.append((now, v))
        d.rssi.removeAll { now.timeIntervalSince($0.t) > 90 }
        d.smooth = d.smooth * 0.8 + v * 0.2  // the signal jumps: a moving average is what you'd act on
        devices[p.identifier] = d
    }

    private func prune() {
        let now = Date()
        for (k, d) in devices where now.timeIntervalSince(d.last) > 20 && k != picked { devices[k] = nil }
        objectWillChange.send()
    }

    /// Apple's own advertisement (company 0x004C) and what kind it says it is.
    static func appleKind(_ data: Data?) -> String? {
        guard let data, data.count >= 3, data[data.startIndex] == 0x4C, data[data.startIndex + 1] == 0x00 else { return nil }
        let b = [UInt8](data)
        var i = 2
        var kinds: [UInt8] = []
        while i + 1 < b.count {
            kinds.append(b[i])
            i += 2 + Int(b[i + 1])
        }
        if kinds.contains(0x07) { return "AirPods / Beats" }
        if kinds.contains(0x12) { return "Find My item (AirTag, or a device away from its owner)" }
        if kinds.contains(0x10) { return kinds.contains(0x0C) ? "iPhone / iPad / Mac (in use)" : "iPhone / iPad / Mac / Watch" }
        if kinds.contains(0x0C) { return "Apple device (Handoff)" }
        if kinds.contains(0x09) { return "AirPlay device" }
        return "Apple device"
    }

    /// A guess only: walls, pockets and bodies move it by metres.
    static func metres(_ rssi: Double) -> Double { pow(10, (-59 - rssi) / 25) }

    static func zone(_ rssi: Double) -> String {
        switch rssi {
        case (-60)...: return "Right here"
        case (-72)...: return "Near (same desk)"
        case (-85)...: return "In the room"
        default: return "Far / another room"
        }
    }
}

final class ProximityTest: NSObject, NSWindowDelegate {
    static let shared = ProximityTest()
    let model = ProximityModel()
    private var window: NSWindow?

    func show() {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 720, height: 560),
                             styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
            w.title = "Phone proximity test"
            w.isReleasedWhenClosed = false
            w.delegate = self
            w.contentView = NSHostingView(rootView: ProximityView(model: model))
            w.center()
            window = w
        }
        model.start()
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    func windowWillClose(_ notification: Notification) { model.stop() }
}

struct ProximityView: View {
    @ObservedObject var model: ProximityModel

    private var list: [ProximityModel.Device] {
        model.devices.values.sorted { $0.smooth > $1.smooth }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Keep your iPhone next to the Mac, then click the device whose signal is strongest (and moves when you move the phone). Then walk away, leave the room, and come back, watching the graph.")
                .font(.system(size: 12)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let id = model.picked, let d = model.devices[id] {
                chosen(d)
            } else if model.picked != nil {
                HStack {
                    Image(systemName: "antenna.radiowaves.left.and.right.slash")
                    Text("Your pick hasn't been heard for a while: out of range, or its Bluetooth address changed. Pick it again below.")
                }
                .font(.system(size: 12)).foregroundStyle(.orange)
            }
            HStack {
                Text("Apple devices nearby · \(list.count)").font(.system(size: 12, weight: .semibold))
                Spacer()
                Text(model.state).font(.system(size: 11)).foregroundStyle(.secondary)
            }
            List(list) { d in
                Button { model.pick(d.id) } label: {
                    HStack(spacing: 10) {
                        Image(systemName: model.picked == d.id ? "checkmark.circle.fill" : "circle")
                            .foregroundStyle(model.picked == d.id ? Color.accentColor : .secondary)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(d.name.isEmpty ? d.kind : d.name).font(.system(size: 12, weight: .medium))
                            Text("\(d.name.isEmpty ? "" : d.kind + " · ")\(d.id.uuidString.prefix(8))")
                                .font(.system(size: 10)).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Bars(level: Float(max(0, min(1, (d.smooth + 100) / 55)))).frame(width: 30, height: 14)
                        Text("\(Int(d.smooth)) dBm").font(.system(size: 11)).monospacedDigit().frame(width: 64, alignment: .trailing)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(18)
        .frame(minWidth: 600, minHeight: 460)
    }

    private func chosen(_ d: ProximityModel.Device) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(ProximityModel.zone(d.smooth)).font(.system(size: 22, weight: .semibold))
                    Text("about \(String(format: "%.1f", ProximityModel.metres(d.smooth))) m (a rough guess) · \(Int(d.smooth)) dBm smoothed · last heard \(Int(Date().timeIntervalSince(d.last))) s ago")
                        .font(.system(size: 11)).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Forget pick") { model.pick(nil) }
            }
            Graph(points: d.rssi).frame(height: 140)
            Text("Graph: the last 90 s. Dots = each signal heard; line = smoothed. Up = closer.")
                .font(.system(size: 10)).foregroundStyle(.tertiary)
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 12).fill(Color.primary.opacity(0.05)))
    }
}

/// Signal over the last 90 seconds: -100 dBm (far) at the bottom, -40 (touching) at the top, with the zone lines.
struct Graph: View {
    let points: [(t: Date, v: Double)]

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { tl in
            Canvas { ctx, size in
                let now = tl.date
                func y(_ v: Double) -> CGFloat { size.height * CGFloat(1 - (max(-100, min(-40, v)) + 100) / 60) }
                func x(_ t: Date) -> CGFloat { size.width * CGFloat(1 - now.timeIntervalSince(t) / 90) }
                for (v, label) in [(-60.0, "right here"), (-72.0, "near"), (-85.0, "in the room")] {
                    var line = Path()
                    line.move(to: CGPoint(x: 0, y: y(v)))
                    line.addLine(to: CGPoint(x: size.width, y: y(v)))
                    ctx.stroke(line, with: .color(.secondary.opacity(0.25)), style: StrokeStyle(lineWidth: 0.5, dash: [3, 3]))
                    ctx.draw(Text(label).font(.system(size: 9)).foregroundColor(.secondary), at: CGPoint(x: 4, y: y(v) - 7),
                             anchor: .leading)
                }
                var smooth: Double?
                var path = Path()
                for p in points {
                    let pt = CGPoint(x: x(p.t), y: y(p.v))
                    ctx.fill(Path(ellipseIn: CGRect(x: pt.x - 1.5, y: pt.y - 1.5, width: 3, height: 3)),
                             with: .color(.accentColor.opacity(0.35)))
                    smooth = smooth.map { $0 * 0.8 + p.v * 0.2 } ?? p.v
                    let sp = CGPoint(x: pt.x, y: y(smooth!))
                    if path.isEmpty { path.move(to: sp) } else { path.addLine(to: sp) }
                }
                ctx.stroke(path, with: .color(.accentColor), lineWidth: 2)
            }
        }
        .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.04)))
    }
}
