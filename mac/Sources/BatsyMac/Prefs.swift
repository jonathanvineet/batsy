import Foundation

/// Settings, kept in UserDefaults (dev.batsy.mac).
enum Prefs {
    private static let d = UserDefaults.standard

    /// Batsy's hub on the laptop, over Tailscale.
    static var host: String {
        get { d.string(forKey: "host") ?? "http://workstation:8765" }
        set { d.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: "host") }
    }
    /// Tell Batsy what's on the screen (app, window title, URL, on-device OCR text). Never a picture.
    static var ambient: Bool {
        get { d.object(forKey: "ambient") as? Bool ?? true }
        set { d.set(newValue, forKey: "ambient") }
    }
    static var pausedUntil: Date {
        get { d.object(forKey: "pausedUntil") as? Date ?? .distantPast }
        set { d.set(newValue, forKey: "pausedUntil") }
    }
    /// The key you hold (or press) to talk to Batsy. fn by default.
    static var talkKey: TalkKey {
        get {
            if let s = d.string(forKey: "talkKey"), let k = TalkKey(rawValue: s) { return k }
            return d.object(forKey: "fnTalk") as? Bool == false ? .off : .fn  // (the first version's on/off switch)
        }
        set { d.set(newValue.rawValue, forKey: "talkKey") }
    }
    /// Hold the key while you talk, or press once to start and again to send.
    static var talkToggle: Bool {
        get { d.bool(forKey: "talkToggle") }
        set { d.set(newValue, forKey: "talkToggle") }
    }
    /// Shorter holds are taps, not talking (seconds).
    static var minHold: Double {
        get { d.object(forKey: "minHold") as? Double ?? 0.15 }
        set { d.set(newValue, forKey: "minHold") }
    }
    /// Your iPhone leaving the room marks you away (PhoneNear).
    static var phonePresence: Bool {
        get { d.object(forKey: "phonePresence") as? Bool ?? true }
        set { d.set(newValue, forKey: "phonePresence") }
    }
    /// …and darkens the screens (this Mac's display sleeps, the laptop's goes dark); back on when you return.
    static var phoneBlackout: Bool {
        get { d.object(forKey: "phoneBlackout") as? Bool ?? true }
        set { d.set(newValue, forKey: "phoneBlackout") }
    }
    /// Quick: react to the phone leaving in seconds (testing). Off: the careful timing (75 s / 30 s).
    static var phoneQuick: Bool {
        get { d.bool(forKey: "phoneQuick") }
        set { d.set(newValue, forKey: "phoneQuick") }
    }
    /// Resting the mouse in the top-right corner opens Batsy Space.
    static var spaceCorner: Bool {
        get { d.object(forKey: "spaceCorner") as? Bool ?? true }
        set { d.set(newValue, forKey: "spaceCorner") }
    }
    /// Where the answer card shows up: top, bottom, topRight, bottomRight.
    static var hudPlace: String {
        get { d.string(forKey: "hudPlace") ?? "top" }
        set { d.set(newValue, forKey: "hudPlace") }
    }
    /// The longest an answer stays up (seconds); short ones go sooner.
    static var hudSeconds: Double {
        get { d.object(forKey: "hudSeconds") as? Double ?? 30 }
        set { d.set(newValue, forKey: "hudSeconds") }
    }
    /// How fast the Mac reads answers aloud (0.3 slow – 0.65 fast).
    static var speechRate: Double {
        get { d.object(forKey: "speechRate") as? Double ?? 0.52 }
        set { d.set(newValue, forKey: "speechRate") }
    }
    /// What Batsy calls this computer ("Mac", "work Mac"...).
    static var deviceName: String {
        get { d.string(forKey: "deviceName") ?? "Mac" }
        set { d.set(newValue.trimmingCharacters(in: .whitespaces), forKey: "deviceName") }
    }
    /// Read Batsy's answers aloud on the Mac / on the laptop.
    static var speakOnMac: Bool {
        get { d.object(forKey: "speakOnMac") as? Bool ?? false }
        set { d.set(newValue, forKey: "speakOnMac") }
    }
    static var speakOnLaptop: Bool {
        get { d.object(forKey: "speakOnLaptop") as? Bool ?? false }
        set { d.set(newValue, forKey: "speakOnLaptop") }
    }
    /// Apps whose screens Batsy never reads (password managers, banking...). Bundle IDs.
    static var excluded: [String] {
        get {
            d.stringArray(forKey: "excluded") ?? [
                "com.1password.1password", "com.agilebits.onepassword7", "com.apple.keychainaccess",
                "com.apple.Passwords", "com.bitwarden.desktop", "com.lastpass.LastPass", "org.keepassxc.keepassxc",
            ]
        }
        set { d.set(newValue, forKey: "excluded") }
    }

    /// Copy an error and Batsy offers to explain it.
    static var smartClipboard: Bool {
        get { d.object(forKey: "smartClipboard") as? Bool ?? true }
        set { d.set(newValue, forKey: "smartClipboard") }
    }

    static var ambientPaused: Bool { !ambient || Date() < pausedUntil }
}
