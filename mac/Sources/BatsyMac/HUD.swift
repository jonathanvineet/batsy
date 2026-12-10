import AppKit
import SwiftUI

/// A small floating card at the top of the screen: listening (with a level meter), thinking, the answer, or a
/// one-line confirmation. Never takes focus away from what you're doing.
final class HUDModel: ObservableObject {
    enum Mode { case hidden, listening, thinking, answer, flash }
    @Published var mode: Mode = .hidden
    @Published var heard = ""
    @Published var text = ""
    @Published var symbol = "sparkles"
    @Published var level: Float = 0
}

final class HUD {
    static let shared = HUD()
    let model = HUDModel()
    private var panel: NSPanel?
    private var hideWork: DispatchWorkItem?
    private var onTap: (() -> Void)?

    private func ensure() -> NSPanel {
        if let panel { return panel }
        let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 460, height: 80),
                        styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
        p.level = .statusBar
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        p.hidesOnDeactivate = false
        let host = NSHostingView(rootView: HUDView(model: model).onTapGesture { [weak self] in
            let act = self?.onTap
            self?.hide()
            act?()
        })
        p.contentView = host
        panel = p
        return p
    }

    private func present(autoHide: Double?) {
        onTap = nil
        let p = ensure()
        hideWork?.cancel()
        p.contentView?.layoutSubtreeIfNeeded()
        let size = p.contentView?.fittingSize ?? NSSize(width: 460, height: 80)
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main!
        let f = screen.visibleFrame
        let place = Prefs.hudPlace
        let x = place.hasSuffix("Right") ? f.maxX - size.width - 16 : f.midX - size.width / 2
        let y = place.hasPrefix("bottom") ? f.minY + 24 : f.maxY - size.height - 12
        p.setFrame(NSRect(x: x, y: y, width: size.width, height: size.height), display: true)
        p.orderFrontRegardless()
        if let s = autoHide {
            let w = DispatchWorkItem { [weak self] in self?.hide() }
            hideWork = w
            DispatchQueue.main.asyncAfter(deadline: .now() + s, execute: w)
        }
    }

    func listening() {
        model.mode = .listening
        model.heard = ""
        model.text = "Listening…"
        model.level = 0
        present(autoHide: nil)
    }

    func level(_ v: Float) { model.level = v }

    func thinking(_ heard: String) {
        model.mode = .thinking
        model.heard = heard
        model.text = "Thinking…"
        present(autoHide: 120)
    }

    func answer(heard: String, say: String) {
        model.mode = .answer
        model.heard = heard
        model.text = say.isEmpty ? "Done." : say
        present(autoHide: min(Prefs.hudSeconds, 5 + Double(say.count) / 18))
    }

    func flash(_ text: String, symbol: String = "checkmark.circle") {
        model.mode = .flash
        model.heard = ""
        model.symbol = symbol
        model.text = text
        present(autoHide: 2.8)
    }

    /// A suggestion: click it to do it (it goes away by itself otherwise).
    func offer(_ text: String, symbol: String = "lightbulb", _ action: @escaping () -> Void) {
        model.mode = .flash
        model.heard = ""
        model.symbol = symbol
        model.text = text
        present(autoHide: 7)
        onTap = action
    }

    func hide() {
        onTap = nil
        hideWork?.cancel()
        model.mode = .hidden
        panel?.orderOut(nil)
    }
}

struct HUDView: View {
    @ObservedObject var model: HUDModel

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            icon.frame(width: 26, height: 26)
            VStack(alignment: .leading, spacing: 4) {
                if !model.heard.isEmpty {
                    Text("“\(model.heard)”").font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(2)
                }
                Text(markdown(model.text))
                    .font(.system(size: model.mode == .answer ? 14 : 13, weight: model.mode == .answer ? .regular : .medium))
                    .textSelection(.enabled)
                    .lineLimit(model.mode == .answer ? 14 : 2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
        .frame(width: model.mode == .answer ? 520 : 380, alignment: .leading)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(.white.opacity(0.12)))
    }

    @ViewBuilder var icon: some View {
        switch model.mode {
        case .listening:
            ZStack {
                Circle().fill(Color.red.opacity(0.25)).scaleEffect(0.6 + CGFloat(model.level) * 0.8)
                Image(systemName: "mic.fill").foregroundStyle(.red)
            }.animation(.easeOut(duration: 0.08), value: model.level)
        case .thinking:
            ProgressView().controlSize(.small)
        case .answer:
            BatShape().fill(Color.primary).frame(width: 24, height: 13)
        default:
            Image(systemName: model.symbol).foregroundStyle(.secondary)
        }
    }
}

func markdown(_ s: String) -> AttributedString {
    (try? AttributedString(markdown: s, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
        ?? AttributedString(s)
}

/// Batsy's mark: a bat, drawn (also the menu bar icon).
struct BatShape: Shape {
    func path(in r: CGRect) -> Path {
        Path(BatShape.cgPath(in: r))
    }

    static func cgPath(in r: CGRect) -> CGPath {
        let p = CGMutablePath()
        func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: r.minX + x * r.width, y: r.minY + y * r.height) }
        // y grows downward (SwiftUI); the menu bar icon flips it
        p.move(to: pt(0.5, 0.28))
        p.addLine(to: pt(0.455, 0.12)); p.addLine(to: pt(0.43, 0.3))
        p.addQuadCurve(to: pt(0.0, 0.18), control: pt(0.2, 0.05))
        p.addQuadCurve(to: pt(0.12, 0.62), control: pt(0.12, 0.35))
        p.addQuadCurve(to: pt(0.3, 0.68), control: pt(0.22, 0.55))
        p.addQuadCurve(to: pt(0.5, 1.0), control: pt(0.42, 0.7))
        p.addQuadCurve(to: pt(0.7, 0.68), control: pt(0.58, 0.7))
        p.addQuadCurve(to: pt(0.88, 0.62), control: pt(0.78, 0.55))
        p.addQuadCurve(to: pt(1.0, 0.18), control: pt(0.88, 0.35))
        p.addQuadCurve(to: pt(0.57, 0.3), control: pt(0.8, 0.05))
        p.addLine(to: pt(0.545, 0.12))
        p.closeSubpath()
        return p
    }

    /// A template image for the menu bar.
    static func image(width: CGFloat = 22, height: CGFloat = 12) -> NSImage {
        let img = NSImage(size: NSSize(width: width, height: height), flipped: true) { rect in
            guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
            ctx.addPath(BatShape.cgPath(in: rect.insetBy(dx: 0.5, dy: 0.5)))
            ctx.setFillColor(NSColor.black.cgColor)
            ctx.fillPath()
            return true
        }
        img.isTemplate = true
        return img
    }
}
