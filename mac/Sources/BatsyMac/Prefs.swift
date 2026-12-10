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
    /// Hold fn (🌐) to talk to Batsy.
    static var fnTalk: Bool {
        get { d.object(forKey: "fnTalk") as? Bool ?? true }
        set { d.set(newValue, forKey: "fnTalk") }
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
