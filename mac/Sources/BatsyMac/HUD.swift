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

    private var pill: Bool { model.mode != .answer }
    private var radius: CGFloat { pill ? 22 : 16 }

    var body: some View {
        HStack(alignment: pill ? .center : .top, spacing: 10) {
            icon.frame(width: 18, height: 18).padding(.top, pill ? 0 : 1)
            VStack(alignment: .leading, spacing: 4) {
                if !model.heard.isEmpty {
                    Text(model.heard).font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(2)
                }
                Text(markdown(model.text))
                    .font(.system(size: 13, weight: pill ? .medium : .regular))
                    .foregroundStyle(model.mode == .listening || model.mode == .thinking ? .secondary : .primary)
                    .textSelection(.enabled)
                    .lineLimit(pill ? 2 : 14)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if model.mode == .listening {
                Spacer(minLength: 8)
                Bars(level: model.level).frame(width: 30, height: 14)
            }
        }
        .padding(.horizontal, pill ? 16 : 16).padding(.vertical, pill ? 11 : 13)
        .frame(width: model.mode == .answer ? 480 : nil, alignment: .leading)
        .frame(minWidth: pill ? 200 : nil, maxWidth: 380, alignment: .leading)
        .fixedSize(horizontal: model.mode != .answer, vertical: false)
        .background { surface }
    }

    @ViewBuilder private var surface: some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        if #available(macOS 26.0, *) {
            Color.clear.glassEffect(.regular, in: shape)
        } else {
            shape.fill(.regularMaterial)
                .overlay(shape.strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.5))
        }
    }

    @ViewBuilder var icon: some View {
        switch model.mode {
        case .listening:
            Circle().fill(Color.red).frame(width: 7, height: 7)
        case .thinking:
            ProgressView().controlSize(.small).scaleEffect(0.8)
        case .answer:
            BatShape().fill(Color.primary.opacity(0.8)).frame(width: 18, height: 10)
        default:
            Image(systemName: model.symbol).font(.system(size: 13)).foregroundStyle(.secondary)
        }
    }
}

/// Five thin bars that follow your voice.
struct Bars: View {
    let level: Float
    private let shape: [CGFloat] = [0.45, 0.75, 1.0, 0.7, 0.5]

    var body: some View {
        HStack(spacing: 2.5) {
            ForEach(0..<shape.count, id: \.self) { i in
                Capsule().fill(Color.primary.opacity(0.75))
                    .frame(width: 2.5, height: max(3, 14 * shape[i] * CGFloat(0.2 + 0.8 * level)))
            }
        }
        .animation(.easeOut(duration: 0.1), value: level)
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
