import AppKit
import Carbon.HIToolbox
import SwiftUI

/// A key combination: a Carbon virtual key code and Carbon modifiers (cmdKey, optionKey…). key < 0: none.
struct Shortcut: Equatable {
    var key: Int
    var mods: Int

    static let none = Shortcut(key: -1, mods: 0)
    var isNone: Bool { key < 0 }

    init(key: Int, mods: Int) {
        self.key = key
        self.mods = mods
    }

    /// From a key press (the shortcut recorder).
    init(event e: NSEvent) {
        key = Int(e.keyCode)
        var m = 0
        let f = e.modifierFlags
        if f.contains(.command) { m |= cmdKey }
        if f.contains(.option) { m |= optionKey }
        if f.contains(.control) { m |= controlKey }
        if f.contains(.shift) { m |= shiftKey }
        mods = m
    }

    var display: String {
        if isNone { return "None" }
        var s = ""
        if mods & controlKey != 0 { s += "⌃" }
        if mods & optionKey != 0 { s += "⌥" }
        if mods & shiftKey != 0 { s += "⇧" }
        if mods & cmdKey != 0 { s += "⌘" }
        return s + Shortcut.keyName(key)
    }

    /// For a menu item (only shown there; the shortcut itself works everywhere).
    var menuKey: String {
        if isNone { return "" }
        switch key {
        case kVK_Space: return " "
        case kVK_Escape: return "\u{1b}"
        case kVK_Return: return "\r"
        case kVK_Tab: return "\t"
        case kVK_Delete: return "\u{8}"
        default:
            if let f = Shortcut.fKeys[key] { return String(UnicodeScalar(NSF1FunctionKey + f - 1)!) }
            let n = Shortcut.keyName(key)
            return n.count == 1 ? n.lowercased() : ""
        }
    }

    var menuMods: NSEvent.ModifierFlags {
        var f: NSEvent.ModifierFlags = []
        if mods & cmdKey != 0 { f.insert(.command) }
        if mods & optionKey != 0 { f.insert(.option) }
        if mods & controlKey != 0 { f.insert(.control) }
        if mods & shiftKey != 0 { f.insert(.shift) }
        return f
    }

    var stored: [Int] { [key, mods] }

    static let fKeys: [Int: Int] = [
        kVK_F1: 1, kVK_F2: 2, kVK_F3: 3, kVK_F4: 4, kVK_F5: 5, kVK_F6: 6, kVK_F7: 7, kVK_F8: 8, kVK_F9: 9,
        kVK_F10: 10, kVK_F11: 11, kVK_F12: 12, kVK_F13: 13, kVK_F14: 14, kVK_F15: 15, kVK_F16: 16, kVK_F17: 17,
        kVK_F18: 18, kVK_F19: 19, kVK_F20: 20,
    ]
    private static let named: [Int: String] = [
        kVK_Space: "Space", kVK_Escape: "Esc", kVK_Return: "↩", kVK_Tab: "⇥", kVK_Delete: "⌫", kVK_ForwardDelete: "⌦",
        kVK_LeftArrow: "←", kVK_RightArrow: "→", kVK_UpArrow: "↑", kVK_DownArrow: "↓", kVK_Home: "↖", kVK_End: "↘",
        kVK_PageUp: "⇞", kVK_PageDown: "⇟", kVK_ANSI_KeypadEnter: "⌤",
    ]

    /// The key's name on this keyboard's layout ("S", "Ä", "F5", "Space").
    static func keyName(_ key: Int) -> String {
        if let n = named[key] { return n }
        if let f = fKeys[key] { return "F\(f)" }
        guard let src = TISCopyCurrentKeyboardLayoutInputSource()?.takeRetainedValue(),
              let ptr = TISGetInputSourceProperty(src, kTISPropertyUnicodeKeyLayoutData)
        else { return "#\(key)" }
        let data = Unmanaged<CFData>.fromOpaque(ptr).takeUnretainedValue() as Data
        var dead: UInt32 = 0
        var chars = [UniChar](repeating: 0, count: 4)
        var len = 0
        let err = data.withUnsafeBytes { buf -> OSStatus in
            let layout = buf.bindMemory(to: UCKeyboardLayout.self).baseAddress!
            return UCKeyTranslate(layout, UInt16(key), UInt16(kUCKeyActionDisplay), 0, UInt32(LMGetKbdType()),
                                  OptionBits(kUCKeyTranslateNoDeadKeysBit), &dead, 4, &len, &chars)
        }
        guard err == noErr, len > 0 else { return "#\(key)" }
        return String(utf16CodeUnits: chars, count: len).uppercased()
    }
}

/// Everything a shortcut can do. Each one is changeable (or off) in Settings → Shortcuts.
enum HotAction: String, CaseIterable, Identifiable {
    case bar, space, screen, window, area, clipboard, text, stop, talk

    var id: String { rawValue }

    var title: String {
        switch self {
        case .bar: return "Ask Batsy (the command bar)"
        case .space: return "Batsy Space"
        case .screen: return "Ask about my screen"
        case .window: return "Ask about this window"
        case .area: return "Ask about an area"
        case .clipboard: return "Send the clipboard"
        case .text: return "Copy text from an area"
        case .stop: return "Stop Batsy talking"
        case .talk: return "Talk (when the talk key is “A shortcut”)"
        }
    }

    var defaultShortcut: Shortcut {
        let o = optionKey, os = optionKey | shiftKey
        switch self {
        case .bar: return Shortcut(key: kVK_Space, mods: o)
        case .space: return Shortcut(key: kVK_ANSI_B, mods: os)
        case .screen: return Shortcut(key: kVK_ANSI_S, mods: os)
        case .window: return Shortcut(key: kVK_ANSI_W, mods: os)
        case .area: return Shortcut(key: kVK_ANSI_A, mods: os)
        case .clipboard: return Shortcut(key: kVK_ANSI_V, mods: os)
        case .text: return Shortcut(key: kVK_ANSI_T, mods: os)
        case .stop: return Shortcut(key: kVK_Escape, mods: os)
        case .talk: return Shortcut(key: kVK_F5, mods: 0)
        }
    }

    var shortcut: Shortcut {
        get {
            guard let a = UserDefaults.standard.array(forKey: "shortcut." + rawValue) as? [Int], a.count == 2
            else { return defaultShortcut }
            return Shortcut(key: a[0], mods: a[1])
        }
        nonmutating set {
            UserDefaults.standard.set(newValue.stored, forKey: "shortcut." + rawValue)
        }
    }

    /// What it does (the talk action is pressed and released: PushToTalk handles it).
    @MainActor
    func run() {
        switch self {
        case .bar: CommandBar.shared.toggle()
        case .space: Space.shared.toggle()
        case .screen: Task { await CommandBar.shared.attachScreen() }
        case .window: Task { await CommandBar.shared.attachWindow() }
        case .area: Task { await CommandBar.shared.attachRegion() }
        case .clipboard: CommandBar.shared.attachClipboard()
        case .text: Task { await AppDelegate.regionToText() }
        case .stop: Task { await Batsy.shared.stop(); Speech.shared.stop() }
        case .talk: break
        }
    }

    /// Set one, taking it off any other action that had the same keys. Re-registers everything.
    static func set(_ a: HotAction, _ s: Shortcut) {
        if !s.isNone {
            for o in allCases where o != a && o.shortcut == s { o.shortcut = .none }
        }
        a.shortcut = s
        Hotkeys.shared.reload()
    }

    static func resetAll() {
        for a in allCases { UserDefaults.standard.removeObject(forKey: "shortcut." + a.rawValue) }
        Hotkeys.shared.reload()
    }
}

/// Global shortcuts (Carbon hot keys: they work in every app and need no permission). Pressed and released.
final class Hotkeys {
    static let shared = Hotkeys()
    private var actions: [UInt32: (down: () -> Void, up: (() -> Void)?)] = [:]
    private var refs: [EventHotKeyRef] = []
    private var installed = false
    private var suspended = false
    /// Shortcuts macOS refused (another app or the system already owns them), as of the last reload.
    private(set) var taken: [Shortcut] = []

    /// Why a shortcut can't be used, in words (nil when it works). ⌘Space is Spotlight's, so it needs Spotlight's key off first.
    func problem(_ s: Shortcut) -> String? {
        guard !s.isNone, taken.contains(s) else { return nil }
        if s.key == kVK_Space && s.mods == cmdKey {
            return "macOS Spotlight owns ⌘Space. Turn Spotlight's key off: System Settings → Keyboard → Keyboard Shortcuts → Spotlight → untick “Show Spotlight search”. Come back to Batsy and it works. (Or keep ⌥Space.)"
        }
        if s.key == kVK_Space && s.mods == cmdKey | optionKey {
            return "macOS uses ⌘⌥Space for the Finder search. Turn it off in Keyboard Shortcuts → Spotlight, or pick another."
        }
        if s.key == kVK_Space && s.mods == controlKey {
            return "macOS uses ⌃Space to switch keyboards. Turn it off in Keyboard Shortcuts → Input Sources, or pick another."
        }
        return "Another app or macOS already uses \(s.display). Pick other keys."
    }

    /// (Re)register every shortcut from the settings.
    func reload() {
        unregisterAll()
        taken.removeAll()
        guard !suspended else { return }
        for a in HotAction.allCases where a != .talk {
            register(a.shortcut) { MainActor.assumeIsolated { a.run() } }
        }
        if Prefs.talkKey == .shortcut {
            register(HotAction.talk.shortcut, up: { PushToTalk.shared.keyUp() }) { PushToTalk.shared.keyDown() }
        }
        NotificationCenter.default.post(name: .batsyShortcutsChanged, object: nil)  // Settings rows show what failed
    }

    /// While a shortcut is being recorded in Settings, none of them fire.
    func suspend(_ on: Bool) {
        suspended = on
        reload()
    }

    private func register(_ s: Shortcut, up: (() -> Void)? = nil, _ down: @escaping () -> Void) {
        guard !s.isNone else { return }
        if !installed { install() }
        let id = UInt32(actions.count + 1)
        actions[id] = (down, up)
        var ref: EventHotKeyRef?
        let hk = EventHotKeyID(signature: OSType(0x4254_5359), id: id)  // 'BTSY'
        let err = RegisterEventHotKey(UInt32(s.key), UInt32(s.mods), hk, GetApplicationEventTarget(), 0, &ref)
        if err == noErr, let ref { refs.append(ref) } else {
            taken.append(s)
            NSLog("Batsy: shortcut \(s.display) is taken (\(err))")
        }
    }

    private func unregisterAll() {
        for r in refs { UnregisterEventHotKey(r) }
        refs.removeAll()
        actions.removeAll()
    }

    private func install() {
        // After you turn Spotlight's key off in System Settings and come back, the shortcut starts working
        NotificationCenter.default.addObserver(forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { [weak self] _ in
            if self?.taken.isEmpty == false { self?.reload() }
        }
        installed = true
        var specs = [EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed)),
                     EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased))]
        InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
            var hk = EventHotKeyID()
            GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil,
                              MemoryLayout<EventHotKeyID>.size, nil, &hk)
            let id = hk.id
            let pressed = GetEventKind(event) == UInt32(kEventHotKeyPressed)
            DispatchQueue.main.async {
                guard let a = Hotkeys.shared.actions[id] else { return }
                if pressed { a.down() } else { a.up?() }
            }
            return noErr
        }, 2, &specs, nil, nil)
    }
}

/// Click, then press the keys you want. Esc cancels, ⌫ clears it (no shortcut).
struct ShortcutRecorder: View {
    let action: HotAction
    @State private var value: Shortcut
    @State private var recording = false
    @State private var monitor: Any?
    @State private var refresh = 0  // bumped when the shortcuts were re-registered, so a warning appears or goes

    init(_ a: HotAction) {
        action = a
        _value = State(initialValue: a.shortcut)
    }

    var body: some View {
        let _ = refresh  // re-draw when the shortcuts were re-registered
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(action.title)
                Spacer()
                Button(recording ? "Press keys…" : value.display) { recording ? stop() : start() }
                    .frame(minWidth: 110)
                    .foregroundStyle(recording ? Color.accentColor : (value.isNone ? .secondary : .primary))
                Button {
                    HotAction.set(action, action.defaultShortcut)
                    value = action.shortcut
                } label: { Image(systemName: "arrow.uturn.backward") }
                    .buttonStyle(.borderless).help("Back to \(action.defaultShortcut.display)")
            }
            if !recording, let why = Hotkeys.shared.problem(value) {
                Text("⚠︎ Not working: \(why)").font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .batsyShortcutsChanged)) { _ in
            value = action.shortcut
            refresh += 1
        }
        .onDisappear { stop() }
    }

    private func start() {
        recording = true
        Hotkeys.shared.suspend(true)
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { e in
            let s = Shortcut(event: e)
            switch Int(e.keyCode) {
            case kVK_Escape where s.mods == 0:
                stop()
            case kVK_Delete where s.mods == 0, kVK_ForwardDelete where s.mods == 0:
                HotAction.set(action, .none)
                stop()
            default:
                // a plain letter would fire every time you type it: needs ⌘ ⌥ or ⌃ (F-keys may go alone)
                let fkey = Shortcut.fKeys[s.key] != nil
                guard fkey || s.mods & (cmdKey | optionKey | controlKey) != 0 else {
                    NSSound.beep()
                    return nil
                }
                HotAction.set(action, s)
                stop()
            }
            return nil
        }
    }

    private func stop() {
        if let monitor { NSEvent.removeMonitor(monitor) }
        monitor = nil
        if recording { Hotkeys.shared.suspend(false) }
        recording = false
        value = action.shortcut
        NotificationCenter.default.post(name: .batsyShortcutsChanged, object: nil)
    }
}

extension Notification.Name {
    static let batsyShortcutsChanged = Notification.Name("batsyShortcutsChanged")
}
