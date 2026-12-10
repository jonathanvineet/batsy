import AppKit
import AVFoundation
import Carbon.HIToolbox

/// Hold fn (🌐) and talk; let go and Batsy answers. A tap (under 0.35 s) or fn + another key (fn+arrow, fn+F5…) is
/// not a request. Needs Accessibility (to see fn in other apps) and the microphone.
/// Set System Settings → Keyboard → "Press 🌐 key to" → "Do Nothing", or macOS also opens emoji / dictation.
final class PushToTalk: NSObject, AVAudioRecorderDelegate {
    static let shared = PushToTalk()

    private var recorder: AVAudioRecorder?
    private var started = Date.distantPast
    private var fnDown = false
    private var cancelled = false
    private var meterTimer: Timer?
    private var file: URL { FileManager.default.temporaryDirectory.appendingPathComponent("batsy-ptt.m4a") }

    func install() {
        NSEvent.addGlobalMonitorForEvents(matching: .flagsChanged) { [weak self] e in self?.flags(e) }
        NSEvent.addLocalMonitorForEvents(matching: .flagsChanged) { [weak self] e in self?.flags(e); return e }
        NSEvent.addGlobalMonitorForEvents(matching: .keyDown) { [weak self] _ in self?.otherKey() }
        NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            if self?.fnDown == true { self?.otherKey() }
            return e
        }
    }

    static func askPermissions() {
        let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        _ = AXIsProcessTrustedWithOptions(opts)
        AVCaptureDevice.requestAccess(for: .audio) { _ in }
    }

    private func flags(_ e: NSEvent) {
        guard Prefs.fnTalk, e.keyCode == UInt16(kVK_Function) || e.keyCode == 179 else { return }
        // fn alone: no other modifier held with it
        let others: NSEvent.ModifierFlags = [.command, .option, .control, .shift]
        let down = e.modifierFlags.contains(.function) && e.modifierFlags.intersection(others).isEmpty
        if down && !fnDown {
            fnDown = true
            start()
        } else if !down && fnDown {
            fnDown = false
            stop()
        }
    }

    private func otherKey() {
        guard fnDown, recorder != nil else { return }
        cancelled = true  // fn was a modifier for another key, not "talk"
        finishRecording()
        HUD.shared.hide()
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
        // shown only once it's clearly a hold, so a tap doesn't flash anything
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { [weak self] in
            guard let self, self.fnDown, self.recorder != nil else { return }
            HUD.shared.listening()
            self.meterTimer = Timer.scheduledTimer(withTimeInterval: 0.08, repeats: true) { [weak self] _ in
                guard let r = self?.recorder else { return }
                r.updateMeters()
                HUD.shared.level(max(0, min(1, (r.averagePower(forChannel: 0) + 50) / 50)))
            }
        }
    }

    private func finishRecording() {
        meterTimer?.invalidate()
        meterTimer = nil
        recorder?.stop()
        recorder = nil
    }

    private func stop() {
        guard recorder != nil else { return }
        let held = Date().timeIntervalSince(started)
        finishRecording()
        if cancelled || held < 0.35 {
            HUD.shared.hide()
            return
        }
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

/// Global shortcuts (Carbon hot keys: they work in every app and need no permission).
final class Hotkeys {
    static let shared = Hotkeys()
    private var actions: [UInt32: () -> Void] = [:]
    private var refs: [EventHotKeyRef?] = []
    private var installed = false

    func register(_ key: Int, _ mods: Int, _ action: @escaping () -> Void) {
        if !installed { install() }
        let id = UInt32(actions.count + 1)
        actions[id] = action
        var ref: EventHotKeyRef?
        let hk = EventHotKeyID(signature: OSType(0x4254_5359), id: id)  // 'BTSY'
        RegisterEventHotKey(UInt32(key), UInt32(mods), hk, GetApplicationEventTarget(), 0, &ref)
        refs.append(ref)
    }

    private func install() {
        installed = true
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
            var hk = EventHotKeyID()
            GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil,
                              MemoryLayout<EventHotKeyID>.size, nil, &hk)
            let id = hk.id
            DispatchQueue.main.async { Hotkeys.shared.actions[id]?() }
            return noErr
        }, 1, &spec, nil, nil)
    }
}
