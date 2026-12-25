import AppKit
import IOKit.pwr_mgt

/// You're away (batsy/roomwatch.py decided): a plain black picture over every screen. The display itself stays on,
/// nothing sleeps or locks. Touch a key or the mouse and it lifts at once, and Batsy hears you're back.
final class Blackout {
    static let shared = Blackout()
    private var windows: [NSWindow] = []
    private var watch: Timer?
    private var shownAt = Date()
    private var awake: IOPMAssertionID = 0  // the display stays on (black) while you're away: no sleep, so it fades back in

    func set(_ on: Bool) { on ? show() : hide() }

    private func show() {
        guard windows.isEmpty else { return }
        HUD.shared.hide()
        Space.shared.hide()
        for screen in NSScreen.screens {
            let w = NSWindow(contentRect: screen.frame, styleMask: .borderless, backing: .buffered, defer: false)
            w.backgroundColor = .black
            w.isOpaque = true
            w.level = .screenSaver
            w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
            w.isReleasedWhenClosed = false
            w.alphaValue = 1
            w.setFrame(screen.frame, display: true)
            w.orderFrontRegardless()
            windows.append(w)
        }
        NSCursor.hide()
        shownAt = Date()
        if awake == 0 {
            IOPMAssertionCreateWithName(kIOPMAssertionTypeNoDisplaySleep as CFString, IOPMAssertionLevel(kIOPMAssertionLevelOn),
                                        "Batsy: away, the screen is black" as CFString, &awake)
        }
        watch = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            guard let self else { return }
            // touched since it went black: lift it now and tell Batsy straight away (it lifts the laptop's too)
            if Date().timeIntervalSince(self.shownAt) > 1.5, PhoneNear.idle < 1 {
                self.hide()
                PhoneNear.shared.send(touched: true)
            }
        }
    }

    /// The black lifts slowly (3 s), and the mouse and keys are yours straight away while it does.
    private func hide() {
        guard !windows.isEmpty else { return }
        watch?.invalidate()
        watch = nil
        let going = windows
        windows = []
        if awake != 0 { IOPMAssertionRelease(awake); awake = 0 }
        NSCursor.unhide()
        going.forEach { $0.ignoresMouseEvents = true }
        NSAnimationContext.runAnimationGroup({ ctx in
            ctx.duration = 3
            ctx.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            going.forEach { $0.animator().alphaValue = 0 }
        }, completionHandler: {
            going.forEach { $0.orderOut(nil) }
        })
    }
}
