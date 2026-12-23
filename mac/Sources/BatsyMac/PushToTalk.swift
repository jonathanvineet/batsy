import AppKit
import AVFoundation
import Carbon.HIToolbox

/// Which key talks to Batsy. The modifier keys work alone (hold right ⌥ and talk); "A shortcut" is any key combo
/// (Settings → Shortcuts → Talk).
enum TalkKey: String, CaseIterable, Identifiable {
    case fn, rightOption, rightCommand, rightControl, rightShift, shortcut, off

    var id: String { rawValue }
    var title: String {
        switch self {
        case .fn: return "fn (🌐)"
        case .rightOption: return "Right ⌥ Option"
        case .rightCommand: return "Right ⌘ Command"
        case .rightControl: return "Right ⌃ Control"
        case .rightShift: return "Right ⇧ Shift"
        case .shortcut: return "A shortcut (set below)"
        case .off: return "Off"
        }
    }
    var short: String {
        switch self {
        case .fn: return "fn"
        case .rightOption: return "right ⌥"
        case .rightCommand: return "right ⌘"
        case .rightControl: return "right ⌃"
        case .rightShift: return "right ⇧"
        case .shortcut: return HotAction.talk.shortcut.display
        case .off: return ""
        }
    }
    fileprivate var codes: [UInt16] {
        switch self {
        case .fn: return [UInt16(kVK_Function), 179]
        case .rightOption: return [UInt16(kVK_RightOption)]
        case .rightCommand: return [UInt16(kVK_RightCommand)]
        case .rightControl: return [UInt16(kVK_RightControl)]
        case .rightShift: return [UInt16(kVK_RightShift)]
        default: return []
        }
    }
    /// This exact key's bit in the event's flags (the device-dependent bits tell left from right).
    fileprivate var bit: UInt {
        switch self {
        case .fn: return NSEvent.ModifierFlags.function.rawValue
        case .rightOption: return 0x40
        case .rightCommand: return 0x10
        case .rightControl: return 0x2000
        case .rightShift: return 0x04
        default: return 0
        }
    }
    fileprivate var family: NSEvent.ModifierFlags {
        switch self {
        case .fn: return .function
        case .rightOption: return .option
        case .rightCommand: return .command
        case .rightControl: return .control
        case .rightShift: return .shift
        default: return []
        }
    }
}

/// Hold the talk key (fn by default) and talk; let go and Batsy answers. Or, in "press to start, press again to
/// send" mode, tap it twice. A tap (shorter than Settings' minimum) or the key used with another key (fn+arrow…) is
/// not a request. Needs Accessibility (to see modifier keys in other apps) and the microphone.
/// For fn: System Settings → Keyboard → "Press 🌐 key to" → "Do Nothing", or macOS also opens emoji / dictation.
final class PushToTalk: NSObject, AVAudioRecorderDelegate {
    static let shared = PushToTalk()

    private var recorder: AVAudioRecorder?
    private var started = Date.distantPast
    private var keyHeld = false
    private var cancelled = false
    private var meterTimer: Timer?
    private var limit: DispatchWorkItem?
    private var file: URL { FileManager.default.temporaryDirectory.appendingPathComponent("batsy-ptt.m4a") }

    func install() {
        NSEvent.addGlobalMonitorForEvents(matching: .flagsChanged) { [weak self] e in self?.flags(e) }
        NSEvent.addLocalMonitorForEvents(matching: .flagsChanged) { [weak self] e in self?.flags(e); return e }
        NSEvent.addGlobalMonitorForEvents(matching: .keyDown) { [weak self] e in self?.otherKey(e) }
        NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            self?.otherKey(e)
            return e
        }
    }

    static func askPermissions() {
        let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        _ = AXIsProcessTrustedWithOptions(opts)
        AVCaptureDevice.requestAccess(for: .audio) { _ in }
    }

    private func flags(_ e: NSEvent) {
        let k = Prefs.talkKey
        guard k.codes.contains(e.keyCode) else { return }
        // the key alone: no other modifier held with it
        let all: NSEvent.ModifierFlags = [.command, .option, .control, .shift, .function]
        let down = e.modifierFlags.rawValue & k.bit != 0
            && e.modifierFlags.intersection(all.subtracting(k.family)).isEmpty
        NSLog("Batsy: talk key \(k.rawValue) code=\(e.keyCode) flags=0x\(String(e.modifierFlags.rawValue, radix: 16)) down=\(down) held=\(keyHeld)")
        if down && !keyHeld {
            keyDown()
        } else if !down && keyHeld {
            // The 🌐 key sends two events (codes 63 and 179) and the second can come without the fn flag while the
            // key is still held: that used to "let go" at once (mic on, no card, nothing sent). Check the keyboard's
            // real state a moment later before calling it a release.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.06) { [weak self] in
                guard let self, self.keyHeld else { return }
                let live = NSEvent.modifierFlags
                let stillDown = live.contains(k.family) && (k != .fn || live.contains(.function))
                if stillDown {
                    NSLog("Batsy: talk key still held (stray release ignored)")
                } else {
                    self.keyUp()
                }
            }
        }
    }

    /// The talk key went down (a modifier key above, or the talk shortcut: Hotkeys).
    func keyDown() {
        guard !keyHeld else { return }
        keyHeld = true
        if Prefs.talkToggle && recorder != nil {
            send(force: true)  // second press: done talking
        } else {
            start()
        }
    }

    func keyUp() {
        guard keyHeld else { return }
        keyHeld = false
        if !Prefs.talkToggle { send(force: false) }
    }

    private func otherKey(_ e: NSEvent) {
        guard recorder != nil else { return }
        if Prefs.talkKey.codes.contains(e.keyCode) { return }  // the 🌐 key's own key event: still just talking
        if e.keyCode == UInt16(kVK_Escape) || keyHeld {
            cancelled = true  // the talk key was a modifier for another key, not "talk" (or Esc: never mind)
            finishRecording()
            HUD.shared.hide()
            Batsy.shared.listening(["cancel": true])
        }
    }

    private func start() {
        guard AVCaptureDevice.authorizationStatus(for: .audio) == .authorized else {
            AVCaptureDevice.requestAccess(for: .audio) { _ in }
            HUD.shared.flash("Batsy needs the microphone: allow it in System Settings → Privacy & Security.",
                             symbol: "mic.slash")
            return
        }
        Speech.shared.stop()
        cancelled = false
        try? FileManager.default.removeItem(at: file)
        let settings: [String: Any] = [AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 16000,
                                       AVNumberOfChannelsKey: 1, AVEncoderAudioQualityKey: AVAudioQuality.high.rawValue]
        guard let r = try? AVAudioRecorder(url: file, settings: settings) else { return }
        r.isMeteringEnabled = true
        r.record()
        recorder = r
        started = Date()
        let w = DispatchWorkItem { [weak self] in self?.send(force: true) }  // two minutes at most
        limit = w
        DispatchQueue.main.asyncAfter(deadline: .now() + 120, execute: w)
        // shown only once it's clearly a hold, so a tap doesn't flash anything
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) { [weak self] in
            guard let self, self.recorder != nil, self.keyHeld || Prefs.talkToggle else { return }
            HUD.shared.listening()
            Batsy.shared.listening(["on": true])  // the laptop's overlay shows it too
            var tick = 0
            self.meterTimer = Timer.scheduledTimer(withTimeInterval: 0.08, repeats: true) { [weak self] _ in
                guard let r = self?.recorder else { return }
                r.updateMeters()
                let v = max(0, min(1, (r.averagePower(forChannel: 0) + 50) / 50))
                HUD.shared.level(v)
                tick += 1
                if tick % 4 == 0 { Batsy.shared.listening(["level": Double(v)]) }  // ~3 a second is plenty there
            }
        }
    }

    private func finishRecording() {
        limit?.cancel()
        limit = nil
        meterTimer?.invalidate()
        meterTimer = nil
        recorder?.stop()
        recorder = nil
    }

    private func send(force: Bool) {
        guard recorder != nil else { return }
        let held = Date().timeIntervalSince(started)
        finishRecording()
        if cancelled || held < (force ? 0.3 : Prefs.minHold) {
            HUD.shared.hide()
            if held >= 0.12 { Batsy.shared.listening(["cancel": true]) }  // the laptop had been told
            return
        }
        Batsy.shared.listening([:])  // let go: the laptop shows it's working on it
        guard let audio = try? Data(contentsOf: file), audio.count > 1000 else {
            HUD.shared.hide()
            return
        }
        HUD.shared.thinking("")
        Task {
            do {
                let (heard, say) = try await Batsy.shared.voice(audio)
                await MainActor.run {
                    HUD.shared.answer(heard: heard, say: say)
                    if Prefs.speakOnMac { Speech.shared.say(say) }
                    CommandBar.shared.record(you: heard, batsy: say)
                }
            } catch {
                await MainActor.run { HUD.shared.answer(heard: "", say: error.localizedDescription) }
            }
        }
    }
}
