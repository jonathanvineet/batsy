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

        let opt = optionKey, optShift = optionKey | shiftKey
        Hotkeys.shared.register(kVK_Space, opt) { CommandBar.shared.toggle() }
        Hotkeys.shared.register(kVK_ANSI_S, optShift) { Task { await CommandBar.shared.attachScreen() } }
        Hotkeys.shared.register(kVK_ANSI_W, optShift) { Task { await CommandBar.shared.attachWindow() } }
        Hotkeys.shared.register(kVK_ANSI_A, optShift) { Task { await CommandBar.shared.attachRegion() } }
        Hotkeys.shared.register(kVK_ANSI_V, optShift) { CommandBar.shared.attachClipboard() }
        Hotkeys.shared.register(kVK_ANSI_T, optShift) { Task { await AppDelegate.regionToText() } }
        Hotkeys.shared.register(kVK_Escape, optShift) { Task { await Batsy.shared.stop(); Speech.shared.stop() } }

        PushToTalk.shared.install()
        PushToTalk.askPermissions()
        Ambient.shared.start()
        ClipboardWatch.shared.start()
        CommandLoop.shared.start()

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
        menu.addItem(action("Ask Batsy…", key: " ", mods: [.option]) { CommandBar.shared.show() })
        menu.addItem(action("Ask about my screen", key: "s", mods: [.option, .shift]) {
            Task { await CommandBar.shared.attachScreen() }
        })
        menu.addItem(action("Ask about this window", key: "w", mods: [.option, .shift]) {
            Task { await CommandBar.shared.attachWindow() }
        })
        menu.addItem(action("Ask about an area…", key: "a", mods: [.option, .shift]) {
            Task { await CommandBar.shared.attachRegion() }
        })
        menu.addItem(action("Send clipboard to Batsy", key: "v", mods: [.option, .shift]) {
            CommandBar.shared.attachClipboard()
        })
        menu.addItem(action("Send a file to the laptop…") { CommandBar.shared.chooseFile() })
        menu.addItem(action("Copy text from an area", key: "t", mods: [.option, .shift]) {
            Task { await AppDelegate.regionToText() }
        })
        menu.addItem(action("Stop Batsy talking", key: "\u{1b}", mods: [.option, .shift]) {
            Task { await Batsy.shared.stop(); Speech.shared.stop() }
        })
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
        let fn = action("Hold fn to talk") { Prefs.fnTalk.toggle() }
        fn.state = Prefs.fnTalk ? .on : .off
        menu.addItem(fn)
        menu.addItem(.separator())
        menu.addItem(action("Open Batsy's website") {
            if let u = try? Batsy.shared.url("/web/") { NSWorkspace.shared.open(u) }
        })
        menu.addItem(action("Settings…", key: ",") { self.openSettings() })
        menu.addItem(action("Quit Batsy", key: "q") { NSApp.terminate(nil) })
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
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 560),
                             styleMask: [.titled, .closable], backing: .buffered, defer: false)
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
    @State private var ambient = Prefs.ambient
    @State private var fnTalk = Prefs.fnTalk
    @State private var speakMac = Prefs.speakOnMac
    @State private var speakLaptop = Prefs.speakOnLaptop
    @State private var excluded = Prefs.excluded.joined(separator: "\n")
    @State private var test = ""
    @State private var atLogin = SMAppService.mainApp.status == .enabled

    var body: some View {
        Form {
            Section("The laptop") {
                TextField("Batsy's address", text: $host).onSubmit { Prefs.host = host }
                HStack {
                    Button("Test connection") {
                        Prefs.host = host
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
            Section("What Batsy may do") {
                Toggle("See what I'm working on (app, window, page, text read on this Mac)", isOn: $ambient)
                    .onChange(of: ambient) { _, v in Prefs.ambient = v }
                Toggle("Hold fn (🌐) to talk", isOn: $fnTalk).onChange(of: fnTalk) { _, v in Prefs.fnTalk = v }
                Toggle("Read answers aloud on this Mac", isOn: $speakMac).onChange(of: speakMac) { _, v in Prefs.speakOnMac = v }
                Toggle("Also say answers out loud on the laptop", isOn: $speakLaptop)
                    .onChange(of: speakLaptop) { _, v in Prefs.speakOnLaptop = v }
                Toggle("Start at login", isOn: $atLogin).onChange(of: atLogin) { _, v in
                    if v { try? SMAppService.mainApp.register() } else { try? SMAppService.mainApp.unregister() }
                }
            }
            Section("Never read these apps (bundle IDs, one per line)") {
                TextEditor(text: $excluded).font(.system(.caption, design: .monospaced)).frame(height: 90)
                    .onChange(of: excluded) { _, v in
                        Prefs.excluded = v.split(whereSeparator: \.isNewline).map { $0.trimmingCharacters(in: .whitespaces) }
                            .filter { !$0.isEmpty }
                    }
            }
            Section("Permissions") {
                permission("Screen Recording (seeing the screen)", "Privacy_ScreenCapture")
                permission("Accessibility (the fn key)", "Privacy_Accessibility")
                permission("Microphone (talking)", "Privacy_Microphone")
                Text("For fn: System Settings → Keyboard → “Press 🌐 key to” → Do Nothing.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("Shortcuts") {
                Text("⌥Space ask · ⌥⇧S screen · ⌥⇧W window · ⌥⇧A area · ⌥⇧V clipboard · ⌥⇧T copy text from an area · ⌥⇧Esc stop · hold fn talk")
                    .font(.caption)
            }
        }
        .formStyle(.grouped)
        .frame(width: 520, height: 560)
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
