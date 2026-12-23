import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// What goes with a question: a picture of the screen / a window / a region / the clipboard, a file, or some text.
struct Attachment {
    enum Kind: String { case screen, window, region, clipboard, photo, file, text }
    var kind: Kind
    var image: CGImage? = nil
    var file: URL? = nil
    var text: String = ""

    var label: String {
        switch kind {
        case .screen: return "Your screen"
        case .window: return Ambient.shared.current.app.isEmpty ? "This window" : Ambient.shared.current.app + " window"
        case .region: return "Selected area"
        case .clipboard: return image != nil ? "Clipboard image" : "Clipboard text"
        case .photo: return file?.lastPathComponent ?? "Picture"
        case .file: return file?.lastPathComponent ?? "File"
        case .text: return "“" + text.prefix(40) + (text.count > 40 ? "…”" : "”")
        }
    }

    var symbol: String {
        switch kind {
        case .screen: return "display"
        case .window: return "macwindow"
        case .region: return "crop"
        case .clipboard: return "doc.on.clipboard"
        case .photo: return "photo"
        case .file: return "doc"
        case .text: return "text.quote"
        }
    }

    var thumbnail: NSImage? {
        if let image { return NSImage(cgImage: image, size: NSSize(width: image.width, height: image.height)) }
        if let file { return NSWorkspace.shared.icon(forFile: file.path) }
        return nil
    }
}

struct Message: Identifiable {
    let id = UUID()
    let you: Bool
    let text: String
    var symbol: String? = nil
}

final class BarModel: ObservableObject {
    @Published var input = ""
    @Published var attachment: Attachment? = nil
    @Published var busy = false
    @Published var messages: [Message] = []
    @Published var confirm: (cid: String, question: String)? = nil
    @Published var ocrLocal = ""  // what the Mac read itself, shown with "Copy text"
}

/// ⌥Space: a Spotlight-style bar to type to Batsy, with what's on your screen attached when you want.
final class CommandBar: NSObject, NSWindowDelegate {
    static let shared = CommandBar()
    let model = BarModel()
    private var panel: KeyPanel?

    private func ensure() -> KeyPanel {
        if let panel { return panel }
        let p = KeyPanel(contentRect: NSRect(x: 0, y: 0, width: 680, height: 420),
                         styleMask: [.nonactivatingPanel, .titled, .fullSizeContentView, .resizable],
                         backing: .buffered, defer: false)
        p.titleVisibility = .hidden
        p.titlebarAppearsTransparent = true
        p.isMovableByWindowBackground = true
        p.level = .floating
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.standardWindowButton(.closeButton)?.isHidden = true
        p.standardWindowButton(.miniaturizeButton)?.isHidden = true
        p.standardWindowButton(.zoomButton)?.isHidden = true
        p.backgroundColor = .clear
        p.delegate = self
        p.contentView = NSHostingView(rootView: BarView(model: model, bar: self))
        p.minSize = NSSize(width: 520, height: 180)
        panel = p
        return p
    }

    var visible: Bool { panel?.isVisible == true }

    func toggle() { visible ? hide() : show() }

    func askConfirm(cid: String, question: String) {
        model.confirm = (cid, question)
        show()
    }

    func show(prefill: String = "", attach: Attachment? = nil) {
        let p = ensure()
        if !prefill.isEmpty { model.input = prefill }
        if let attach { model.attachment = attach }
        if !p.isVisible {
            let mouse = NSEvent.mouseLocation
            let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main!
            let f = screen.visibleFrame
            let h: CGFloat = model.messages.isEmpty ? 190 : 460
            p.setFrame(NSRect(x: f.midX - 340, y: f.maxY - h - f.height * 0.16, width: 680, height: h), display: true)
        }
        p.makeKeyAndOrderFront(nil)
        NotificationCenter.default.post(name: .batsyFocus, object: nil)
    }

    func hide() { panel?.orderOut(nil) }

    func windowDidResignKey(_ notification: Notification) {
        // clicking elsewhere hides it, unless it's still working (the answer then lands in the HUD too)
        if !model.busy { hide() }
    }

    func record(you: String, batsy: String) {
        if !you.isEmpty { model.messages.append(Message(you: true, text: you, symbol: "mic")) }
        model.messages.append(Message(you: false, text: batsy))
    }

    // --- attaching -------------------------------------------------------------------------------------------------
    @MainActor
    func attachScreen() async {
        let was = visible
        hide()
        try? await Task.sleep(nanoseconds: 180_000_000)
        do { show(attach: Attachment(kind: .screen, image: try await Capture.screen())) } catch {
            if was { show() }
            HUD.shared.flash(error.localizedDescription, symbol: "exclamationmark.triangle")
        }
    }

    @MainActor
    func attachWindow() async {
        do { show(attach: Attachment(kind: .window, image: try await Capture.frontWindow())) } catch {
            HUD.shared.flash(error.localizedDescription, symbol: "exclamationmark.triangle")
        }
    }

    @MainActor
    func attachRegion() async {
        let was = visible
        hide()
        if let img = await Capture.region() {
            show(attach: Attachment(kind: .region, image: img))
        } else if was { show() }
    }

    @MainActor
    func attachClipboard() {
        let pb = NSPasteboard.general
        if let urls = pb.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL],
           let u = urls.first {
            attachFile(u)
        } else if let img = NSImage(pasteboard: pb), let cg = Capture.image(from: img) {
            show(attach: Attachment(kind: .clipboard, image: cg))
        } else if let s = pb.string(forType: .string), !s.isEmpty {
            show(attach: Attachment(kind: .text, text: s))
        } else {
            HUD.shared.flash("The clipboard is empty.", symbol: "doc.on.clipboard")
        }
    }

    @MainActor
    func attachFile(_ u: URL) {
        let isImage = (UTType(filenameExtension: u.pathExtension)?.conforms(to: .image)) ?? false
        if isImage, let img = Capture.load(u) {
            show(attach: Attachment(kind: .photo, image: img, file: u))
        } else {
            show(attach: Attachment(kind: .file, file: u))
        }
    }

    @MainActor
    func chooseFile() {
        let o = NSOpenPanel()
        o.canChooseFiles = true
        o.canChooseDirectories = false
        o.allowsMultipleSelection = false
        NSApp.activate(ignoringOtherApps: true)
        if o.runModal() == .OK, let u = o.url { attachFile(u) }
    }

    // --- sending ----------------------------------------------------------------------------------------------------
    @MainActor
    func send() async {
        var text = model.input.trimmingCharacters(in: .whitespacesAndNewlines)
        let att = model.attachment
        if text.isEmpty && att == nil { return }
        if let c = model.confirm, ["yes", "y", "yeah", "yep", "no", "n", "nope"].contains(text.lowercased()) {
            await answer(cid: c.cid, yes: text.lowercased().hasPrefix("y"))
            model.input = ""
            return
        }
        model.input = ""
        model.attachment = nil
        model.busy = true
        defer { model.busy = false }
        var shown = text.isEmpty ? (att.map { "(\($0.label))" } ?? "") : text
        if let att, !text.isEmpty { shown += "  · \(att.label)" }
        model.messages.append(Message(you: true, text: shown, symbol: att?.symbol))
        let lower = text.lowercased()
        do {
            var say: String
            if lower.hasPrefix("/note ") || lower.hasPrefix("/remember ") || lower == "/note" {
                let body = String(text.drop(while: { $0 != " " })).trimmingCharacters(in: .whitespaces)
                say = try await Batsy.shared.note(body + (att?.kind == .text ? "\n\n" + att!.text : ""))
            } else if let att {
                switch att.kind {
                case .text:
                    if text.isEmpty { text = "Explain this." }
                    say = try await Batsy.shared.ask("\(text)\n\n---\n\(att.text.prefix(20000))")
                case .file:
                    guard let f = att.file else { return }
                    if text.isEmpty {  // just sending it: it arrives like a Taildrop file
                        let r = try await Batsy.shared.upload(f, to: "inbox")
                        say = r["say"] as? String ?? "Sent."
                    } else {
                        let r = try await Batsy.shared.upload(f, to: "ask")
                        say = try await Batsy.shared.ask(text, kind: "file", path: r["path"] as? String)
                    }
                default:
                    guard let img = att.image else { return }
                    say = try await Batsy.shared.ask(text, image: Capture.jpeg(img), kind: att.kind.rawValue)
                }
            } else {
                say = try await Batsy.shared.ask(text)
            }
            model.messages.append(Message(you: false, text: say))
            if Prefs.speakOnMac { Speech.shared.say(say) }
            if !visible { HUD.shared.answer(heard: text, say: say) }
        } catch {
            model.messages.append(Message(you: false, text: "⚠️ " + error.localizedDescription))
        }
    }

    @MainActor
    func answer(cid: String, yes: Bool) async {
        let id: Any = Int(cid) ?? cid
        let r = try? await Batsy.shared.call("/api/mac/answer", method: "POST", json: ["cid": id, "yes": yes])
        model.confirm = nil
        model.messages.append(Message(you: false, text: r?["say"] as? String ?? "Sent."))
    }

    /// Read the attached picture here (no Batsy call) and copy its text.
    @MainActor
    func copyText() async {
        guard let img = model.attachment?.image else { return }
        let text = await Capture.ocr(img, accurate: true)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        HUD.shared.flash(text.isEmpty ? "No text found." : "Copied \(text.split(separator: "\n").count) lines of text.",
                         symbol: "text.viewfinder")
    }
}

extension Notification.Name { static let batsyFocus = Notification.Name("batsyFocus") }

/// A panel that can take typing without making Batsy the active app (like Spotlight).
final class KeyPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { true }

    var onEscape: (() -> Void)?
    override func cancelOperation(_ sender: Any?) {  // Esc
        if let onEscape { onEscape() } else { orderOut(nil) }
    }
}

struct BarView: View {
    @ObservedObject var model: BarModel
    let bar: CommandBar
    @FocusState private var focused: Bool
    @State private var dropping = false

    var body: some View {
        VStack(spacing: 0) {
            if !model.messages.isEmpty || model.confirm != nil {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 10) {
                            ForEach(model.messages) { m in bubble(m).id(m.id) }
                            if let c = model.confirm { confirmCard(c) }
                            if model.busy {
                                HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Batsy is on it…").foregroundStyle(.secondary) }
                                    .id("busy")
                            }
                        }.padding(16)
                    }
                    .onChange(of: model.messages.count) { _, _ in
                        withAnimation { proxy.scrollTo(model.messages.last?.id, anchor: .bottom) }
                    }
                }
                Divider()
            }
            if let a = model.attachment { attachmentRow(a) }
            HStack(spacing: 10) {
                BatShape().fill(Color.primary.opacity(0.85)).frame(width: 26, height: 14)
                TextField(placeholder, text: $model.input, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(.system(size: 20))
                    .lineLimit(1...6)
                    .focused($focused)
                    .onSubmit { Task { await bar.send() } }
                if model.busy { ProgressView().controlSize(.small) }
            }
            .padding(.horizontal, 18).padding(.vertical, 14)
            Divider().opacity(0.5)
            toolbar
        }
        .background(.regularMaterial)
        .overlay(dropping ? RoundedRectangle(cornerRadius: 12).strokeBorder(Color.accentColor, lineWidth: 3) : nil)
        .onDrop(of: [.fileURL, .image], isTargeted: $dropping) { providers in drop(providers) }
        .onReceive(NotificationCenter.default.publisher(for: .batsyFocus)) { _ in focused = true }
        .onAppear { focused = true }
    }

    private var placeholder: String {
        if let a = model.attachment {
            return a.kind == .file ? "Ask about \(a.label), or press Enter to just send it" : "Ask about \(a.label.lowercased())…"
        }
        return "Ask Batsy anything…"
    }

    private var toolbar: some View {
        HStack(spacing: 4) {
            tool("display", "Screen", "⌥⇧S") { Task { await bar.attachScreen() } }
            tool("macwindow", "Window", "⌥⇧W") { Task { await bar.attachWindow() } }
            tool("crop", "Area", "⌥⇧A") { Task { await bar.attachRegion() } }
            tool("doc.on.clipboard", "Clipboard", "⌥⇧V") { bar.attachClipboard() }
            tool("paperclip", "File", "") { bar.chooseFile() }
            Spacer()
            if !model.messages.isEmpty {
                Button("Clear") { model.messages.removeAll() }.buttonStyle(.borderless).foregroundStyle(.secondary)
            }
            Text("↩ send · esc close · hold fn to talk").font(.caption).foregroundStyle(.tertiary)
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
    }

    private func tool(_ symbol: String, _ label: String, _ key: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(label, systemImage: symbol).labelStyle(.titleAndIcon).font(.system(size: 12))
        }
        .buttonStyle(.borderless)
        .padding(.horizontal, 6).padding(.vertical, 4)
        .help(key.isEmpty ? label : "\(label) (\(key))")
    }

    private func attachmentRow(_ a: Attachment) -> some View {
        HStack(spacing: 10) {
            if let t = a.thumbnail {
                Image(nsImage: t).resizable().aspectRatio(contentMode: .fit).frame(maxWidth: 90, maxHeight: 54)
                    .clipShape(RoundedRectangle(cornerRadius: 6))
            } else {
                Image(systemName: a.symbol).font(.system(size: 22)).frame(width: 40)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(a.label).font(.system(size: 13, weight: .medium)).lineLimit(1)
                Text(a.kind == .file ? "Ask a question, or Enter to send it to the laptop" : "Goes with your question")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if a.image != nil {
                Button { Task { await bar.copyText() } } label: { Label("Copy text", systemImage: "text.viewfinder") }
                    .buttonStyle(.borderless).help("Read the text in it on this Mac and copy it (nothing is sent)")
            }
            Button { model.attachment = nil } label: { Image(systemName: "xmark.circle.fill") }
                .buttonStyle(.borderless).foregroundStyle(.secondary)
        }
        .padding(.horizontal, 16).padding(.vertical, 8)
        .background(Color.primary.opacity(0.04))
    }

    private func bubble(_ m: Message) -> some View {
        HStack(alignment: .top, spacing: 8) {
            if m.you { Spacer(minLength: 80) }
            if !m.you { BatShape().fill(Color.primary.opacity(0.7)).frame(width: 20, height: 11).padding(.top, 5) }
            VStack(alignment: .leading, spacing: 4) {
                if let s = m.symbol, m.you {
                    Image(systemName: s).font(.caption).foregroundStyle(.secondary)
                }
                Text(markdown(m.text)).font(.system(size: 14)).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .background(m.you ? Color.accentColor.opacity(0.18) : Color.primary.opacity(0.06),
                        in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .contextMenu {
                Button("Copy") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(m.text, forType: .string)
                }
                Button("Read aloud") { Speech.shared.say(m.text) }
            }
            if !m.you { Spacer(minLength: 40) }
        }
    }

    private func confirmCard(_ c: (cid: String, question: String)) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("Batsy asks", systemImage: "questionmark.circle").font(.caption).foregroundStyle(.secondary)
            Text(c.question).font(.system(size: 14, weight: .medium))
            HStack {
                Button("Yes") { Task { await bar.answer(cid: c.cid, yes: true) } }.keyboardShortcut("y", modifiers: .command)
                Button("No") { Task { await bar.answer(cid: c.cid, yes: false) } }.keyboardShortcut("n", modifiers: .command)
            }
        }
        .padding(12)
        .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
    }

    private func drop(_ providers: [NSItemProvider]) -> Bool {
        guard let p = providers.first else { return false }
        if p.canLoadObject(ofClass: URL.self) {
            _ = p.loadObject(ofClass: URL.self) { url, _ in
                if let url { DispatchQueue.main.async { bar.attachFile(url) } }
            }
            return true
        }
        if p.canLoadObject(ofClass: NSImage.self) {
            _ = p.loadObject(ofClass: NSImage.self) { img, _ in
                if let img = img as? NSImage, let cg = Capture.image(from: img) {
                    DispatchQueue.main.async { bar.show(attach: Attachment(kind: .photo, image: cg)) }
                }
            }
            return true
        }
        return false
    }
}
