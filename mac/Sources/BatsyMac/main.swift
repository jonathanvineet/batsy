import AppKit
import Carbon.HIToolbox
import ServiceManagement
import SwiftUI

/// Batsy for Mac: the menu bar bat. See mac/README.md.
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var item: NSStatusItem!
    private var settings: NSWindow?

    func applicationDidFinishLaunching(_ n: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.image = BatShape.image()
        item.button?.toolTip = "Batsy"
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu

        Notifier.shared.setUp()
        NSApp.servicesProvider = Services()
        NSUpdateDynamicServices()

        Hotkeys.shared.reload()  // every shortcut, as set in Settings → Shortcuts

        PushToTalk.shared.install()
        PushToTalk.askPermissions()
        Ambient.shared.start()
        ClipboardWatch.shared.start()
        CommandLoop.shared.start()
        HotCorner.shared.start()  // top-right corner: Batsy Space
        PhoneNear.shared.start()  // your iPhone leaving / coming back: away, screens dark / on

        if !UserDefaults.standard.bool(forKey: "welcomed") {
            UserDefaults.standard.set(true, forKey: "welcomed")
            try? SMAppService.mainApp.register()  // start at login
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.openSettings() }
        }
    }

    /// ⌥⇧T: drag over anything, its text is on the clipboard (read here, nothing sent).
    @MainActor
    static func regionToText() async {
        guard let img = await Capture.region() else { return }
        let text = await Capture.ocr(img, accurate: true)
        guard !text.isEmpty else { return HUD.shared.flash("No text there.", symbol: "text.viewfinder") }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        let n = text.split(separator: "\n").count
        HUD.shared.flash("Copied \(n) line\(n == 1 ? "" : "s"): \(text.prefix(50))", symbol: "text.viewfinder")
    }

    // --- the menu ---------------------------------------------------------------------------------------------------
    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        let st = AppState.shared
        let head = st.connected
            ? "Batsy: " + (st.status.isEmpty ? (st.batsy.isEmpty ? "connected" : st.batsy) : st.status)
            : "Not connected to the laptop"
        menu.addItem(disabled(head))
        if !st.connected && !st.error.isEmpty { menu.addItem(disabled("  " + st.error.prefix(70))) }
        if !st.playing.isEmpty {
            menu.addItem(disabled("♪ " + st.playing.prefix(60)))
            let sp = NSMenu()
            sp.addItem(action("Play / pause") { Task { _ = await Batsy.shared.spotify("toggle") } })
            sp.addItem(action("Next") { Task { _ = await Batsy.shared.spotify("next") } })
            sp.addItem(action("Previous") { Task { _ = await Batsy.shared.spotify("previous") } })
            let m = NSMenuItem(title: "Music", action: nil, keyEquivalent: "")
            m.submenu = sp
            menu.addItem(m)
        }
        menu.addItem(.separator())
        menu.addItem(hot("Batsy Space", .space))
        menu.addItem(hot("Ask Batsy…", .bar))
        menu.addItem(hot("Ask about my screen", .screen))
        menu.addItem(hot("Ask about this window", .window))
        menu.addItem(hot("Ask about an area…", .area))
        menu.addItem(hot("Send clipboard to Batsy", .clipboard))
        menu.addItem(action("Send a file to the laptop…") { CommandBar.shared.chooseFile() })
        menu.addItem(hot("Copy text from an area", .text))
        menu.addItem(hot("Stop Batsy talking", .stop))
        menu.addItem(.separator())

        let aware = action(Prefs.ambient ? "Batsy can see what I'm working on" : "Let Batsy see what I'm working on") {
            Prefs.ambient.toggle()
        }
        aware.state = Prefs.ambient ? .on : .off
        menu.addItem(aware)
        if Prefs.ambient {
            if Date() < Prefs.pausedUntil {
                let f = DateFormatter()
                f.timeStyle = .short
                menu.addItem(action("  Paused until \(f.string(from: Prefs.pausedUntil)), resume") {
                    Prefs.pausedUntil = .distantPast
                })
            } else {
                menu.addItem(action("  Pause for 30 minutes") { Prefs.pausedUntil = Date().addingTimeInterval(1800) })
                menu.addItem(action("  Pause for 2 hours") { Prefs.pausedUntil = Date().addingTimeInterval(7200) })
            }
            let cur = Ambient.shared.current
            if !cur.app.isEmpty {
                menu.addItem(disabled("  Sees: \(cur.app)\(cur.title.isEmpty ? "" : " — " + cur.title.prefix(40))"))
            }
        }
        if Watcher.shared.count > 0 {
            menu.addItem(action("Stop watching the screen (\(Watcher.shared.count))") { Watcher.shared.clear() })
        }
        let clip = action("Offer to explain errors I copy") { Prefs.smartClipboard.toggle() }
        clip.state = Prefs.smartClipboard ? .on : .off
        menu.addItem(clip)
        let tk = Prefs.talkKey
        let talk = action(tk == .off ? "Push to talk is off" : (Prefs.talkToggle ? "Press " : "Hold ") + tk.short + " to talk") {
            Prefs.talkKey = Prefs.talkKey == .off ? .fn : .off
            Hotkeys.shared.reload()
        }
        talk.state = tk == .off ? .off : .on
        menu.addItem(talk)
        menu.addItem(.separator())
        menu.addItem(action("Open Batsy's website") {
            if let u = try? Batsy.shared.url("/web/") { NSWorkspace.shared.open(u) }
        })
        menu.addItem(disabled(PhoneNear.shared.summary))
        menu.addItem(action("Phone proximity test…") { ProximityTest.shared.show() })
        menu.addItem(action("Update Batsy (pull and restart)") { self.remote("update", "arrow.down.circle") })
        menu.addItem(action("Restart Batsy") { self.remote("restart", "arrow.clockwise") })
        menu.addItem(.separator())
        menu.addItem(action("Settings…", key: ",") { self.openSettings() })
        menu.addItem(action("Quit Batsy", key: "q") { NSApp.terminate(nil) })
    }

    /// Update / restart Batsy on the laptop (the website's Remote buttons). It's back in a few seconds.
    private func remote(_ what: String, _ symbol: String) {
        Task {
            let say: String
            do {
                let r = try await Batsy.shared.call("/api/web/remote", method: "POST", json: ["action": what], timeout: 20)
                say = r["say"] as? String ?? "Done."
            } catch {
                say = "Couldn't reach Batsy: \(error.localizedDescription)"
            }
            await MainActor.run { HUD.shared.flash(say, symbol: symbol) }
        }
    }

    /// A menu item for a shortcut action, showing its keys as set in Settings.
    private func hot(_ title: String, _ a: HotAction) -> NSMenuItem {
        let sc = a.shortcut
        let i = action(title, key: sc.menuKey, mods: sc.menuMods) { MainActor.assumeIsolated { a.run() } }
        if !sc.isNone && sc.menuKey.isEmpty { i.title = "\(title)    \(sc.display)" }
        return i
    }

    private func disabled(_ s: some StringProtocol) -> NSMenuItem {
        let i = NSMenuItem(title: String(s), action: nil, keyEquivalent: "")
        i.isEnabled = false
        return i
    }

    private func action(_ title: String, key: String = "", mods: NSEvent.ModifierFlags = [.command],
                        _ run: @escaping () -> Void) -> NSMenuItem {
        let i = ClosureItem(title: title, run: run)
        i.keyEquivalent = key
        i.keyEquivalentModifierMask = key.isEmpty ? [] : mods
        return i
    }

    func openSettings() {
        if settings == nil {
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 560, height: 680),
                             styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
            w.title = "Batsy for Mac"
            w.isReleasedWhenClosed = false
            w.contentView = NSHostingView(rootView: SettingsView())
            w.center()
            settings = w
        }
        NSApp.activate(ignoringOtherApps: true)
        settings?.makeKeyAndOrderFront(nil)
    }
}

final class ClosureItem: NSMenuItem {
    private let run: () -> Void

    init(title: String, run: @escaping () -> Void) {
        self.run = run
        super.init(title: title, action: #selector(fire), keyEquivalent: "")
        target = self
    }

    required init(coder: NSCoder) { fatalError() }

    @objc private func fire() { run() }
}

/// Right-click selected text in any app → Services → Ask Batsy / Remember with Batsy.
final class Services: NSObject {
    @objc func askBatsy(_ pb: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        guard let s = pb.string(forType: .string), !s.isEmpty else { return }
        DispatchQueue.main.async { CommandBar.shared.show(attach: Attachment(kind: .text, text: s)) }
    }

    @objc func rememberBatsy(_ pb: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        guard let s = pb.string(forType: .string), !s.isEmpty else { return }
        let src = Ambient.shared.current
        Task {
            let say = (try? await Batsy.shared.note(s + "\n\n(from \(src.app)\(src.url.isEmpty ? "" : ", " + src.url))"))
                ?? "Couldn't reach Batsy."
            await MainActor.run { HUD.shared.flash(say, symbol: "brain") }
        }
    }

    @objc func sendFileBatsy(_ pb: NSPasteboard, userData: String?, error: AutoreleasingUnsafeMutablePointer<NSString?>) {
        let urls = pb.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
        Task {
            for u in urls {
                let r = try? await Batsy.shared.upload(u, to: "inbox")
                await MainActor.run { HUD.shared.flash(r?["say"] as? String ?? "Couldn't send \(u.lastPathComponent).") }
            }
        }
    }
}

struct SettingsView: View {
    @State private var host = Prefs.host
    @State private var deviceName = Prefs.deviceName
    @State private var ambient = Prefs.ambient
    @State private var talkKey = Prefs.talkKey
    @State private var talkToggle = Prefs.talkToggle
    @State private var minHold = Prefs.minHold
    @State private var speakMac = Prefs.speakOnMac
    @State private var speakLaptop = Prefs.speakOnLaptop
    @State private var speechRate = Prefs.speechRate
    @State private var smartClip = Prefs.smartClipboard
    @State private var hudPlace = Prefs.hudPlace
    @State private var hudSeconds = Prefs.hudSeconds
    @State private var spaceCorner = Prefs.spaceCorner
    @State private var phonePresence = Prefs.phonePresence
    @State private var phoneBlackout = Prefs.phoneBlackout
    @State private var phoneQuick = Prefs.phoneQuick
    @State private var excluded = Prefs.excluded.joined(separator: "\n")
    @State private var test = ""
    @State private var atLogin = SMAppService.mainApp.status == .enabled

    var body: some View {
        Form {
            Section("The laptop") {
                TextField("Batsy's address", text: $host).onSubmit { Prefs.host = host }
                TextField("What Batsy calls this Mac", text: $deviceName).onSubmit { Prefs.deviceName = deviceName }
                HStack {
                    Button("Test connection") {
                        Prefs.host = host
                        Prefs.deviceName = deviceName
                        test = "Testing…"
                        Task {
                            do {
                                _ = try await Batsy.shared.call("/api/mac/state", timeout: 8)
                                test = "✅ Connected. Batsy knows this Mac is you."
                            } catch { test = "❌ " + error.localizedDescription }
                        }
                    }
                    Text(test).font(.caption).foregroundStyle(.secondary)
                }
            }
            Section("Talking") {
                Picker("Talk key", selection: $talkKey) {
                    ForEach(TalkKey.allCases) { Text($0.title).tag($0) }
                }
                .onChange(of: talkKey) { _, v in
                    Prefs.talkKey = v
                    Hotkeys.shared.reload()
                }
                Picker("How", selection: $talkToggle) {
                    Text("Hold it while you talk").tag(false)
                    Text("Press to start, press again to send").tag(true)
                }
                .onChange(of: talkToggle) { _, v in Prefs.talkToggle = v }
                if !talkToggle {
                    HStack {
                        Text("Ignore taps shorter than")
                        Slider(value: $minHold, in: 0.05...1.0, step: 0.05).onChange(of: minHold) { _, v in Prefs.minHold = v }
                        Text(String(format: "%.2f s", minHold)).monospacedDigit().frame(width: 52)
                    }
                }
                Text("Esc while recording cancels. Using the key with another key (fn+→) isn't talking.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("Answers") {
                Toggle("Read answers aloud on this Mac", isOn: $speakMac).onChange(of: speakMac) { _, v in Prefs.speakOnMac = v }
                if speakMac {
                    HStack {
                        Text("Speed")
                        Slider(value: $speechRate, in: 0.3...0.65).onChange(of: speechRate) { _, v in Prefs.speechRate = v }
                        Button("Try") { Speech.shared.say("This is how fast I'll talk.") }
                    }
                }
                Toggle("Also say answers out loud on the laptop", isOn: $speakLaptop)
                    .onChange(of: speakLaptop) { _, v in Prefs.speakOnLaptop = v }
                Picker("Answer card", selection: $hudPlace) {
                    Text("Top").tag("top")
                    Text("Top right").tag("topRight")
                    Text("Bottom").tag("bottom")
                    Text("Bottom right").tag("bottomRight")
                }
                .onChange(of: hudPlace) { _, v in
                    Prefs.hudPlace = v
                    HUD.shared.flash("The answer card shows up here.", symbol: "rectangle.on.rectangle")
                }
                HStack {
                    Text("Keep long answers up for")
                    Slider(value: $hudSeconds, in: 8...120, step: 1).onChange(of: hudSeconds) { _, v in Prefs.hudSeconds = v }
                    Text("\(Int(hudSeconds)) s").monospacedDigit().frame(width: 44)
                }
            }
            Section("My iPhone") {
                Toggle("When my iPhone leaves the room, mark me away", isOn: $phonePresence)
                    .onChange(of: phonePresence) { _, v in Prefs.phonePresence = v }
                Toggle("…and black out the screens (this Mac and the laptop), back on when I return", isOn: $phoneBlackout)
                    .onChange(of: phoneBlackout) { _, v in Prefs.phoneBlackout = v }
                    .disabled(!phonePresence)
                Toggle("Quick (reacts in seconds; for testing, a quiet phone can trip it)", isOn: $phoneQuick)
                    .onChange(of: phoneQuick) { _, v in Prefs.phoneQuick = v }
                    .disabled(!phonePresence)
                Text("Pick your phone once in the menu → Phone proximity test…. Nothing locks, and it never counts you away while you're using this Mac.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("Batsy Space") {
                Toggle("Open it when the mouse rests in the top-right corner", isOn: $spaceCorner)
                    .onChange(of: spaceCorner) { _, v in Prefs.spaceCorner = v }
                Text("Esc closes it. Also in the menu, and with its shortcut (Shortcuts above).")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("What Batsy may do") {
                Toggle("See what I'm working on (app, window, page, text read on this Mac)", isOn: $ambient)
                    .onChange(of: ambient) { _, v in Prefs.ambient = v }
                Toggle("Offer to explain errors I copy", isOn: $smartClip)
                    .onChange(of: smartClip) { _, v in Prefs.smartClipboard = v }
                Toggle("Start at login", isOn: $atLogin).onChange(of: atLogin) { _, v in
                    if v { try? SMAppService.mainApp.register() } else { try? SMAppService.mainApp.unregister() }
                }
            }
            Section {
                ForEach(HotAction.allCases) { ShortcutRecorder($0) }
                HStack {
                    Text("Click one, then press the new keys. Esc cancels, ⌫ turns it off.")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Reset all") {
                        HotAction.resetAll()
                        NotificationCenter.default.post(name: .batsyShortcutsChanged, object: nil)
                    }
                }
            } header: { Text("Shortcuts (work in every app)") }
            Section("Never read these apps (bundle IDs, one per line)") {
                TextEditor(text: $excluded).font(.system(.caption, design: .monospaced)).frame(height: 90)
                    .onChange(of: excluded) { _, v in
                        Prefs.excluded = v.split(whereSeparator: \.isNewline).map { $0.trimmingCharacters(in: .whitespaces) }
                            .filter { !$0.isEmpty }
                    }
            }
            Section("Permissions") {
                permission("Screen Recording (seeing the screen)", "Privacy_ScreenCapture")
                permission("Accessibility (the talk key)", "Privacy_Accessibility")
                permission("Microphone (talking)", "Privacy_Microphone")
                Text("For fn: System Settings → Keyboard → “Press 🌐 key to” → Do Nothing.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .frame(minWidth: 560, minHeight: 680)
    }

    private func permission(_ label: String, _ pane: String) -> some View {
        HStack {
            Text(label)
            Spacer()
            Button("Open") {
                NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)")!)
            }
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
