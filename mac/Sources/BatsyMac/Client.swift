import Foundation

enum BatsyError: LocalizedError {
    case http(Int, String)
    case badURL

    var errorDescription: String? {
        switch self {
        case .http(403, _): return "Batsy refused this Mac. It only answers your own Tailscale login."
        case .http(404, _): return "The laptop is running older Batsy code (no Mac support yet). Update Batsy there."
        case let .http(code, msg): return "Batsy said \(code)\(msg.isEmpty ? "" : ": \(msg)")"
        case .badURL: return "The laptop's address in Settings isn't a valid URL."
        }
    }
}

/// Talks to Batsy's hub on the laptop (batsy/macapi.py and the phone API), over Tailscale. No token: the hub knows
/// this Mac is you by its Tailscale login.
final class Batsy {
    static let shared = Batsy()

    private let session: URLSession = {
        let c = URLSessionConfiguration.default
        c.timeoutIntervalForRequest = 300
        c.timeoutIntervalForResource = 600
        c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }()

    func url(_ path: String) throws -> URL {
        var base = Prefs.host
        while base.hasSuffix("/") { base.removeLast() }
        if !base.contains("://") { base = "http://" + base }
        guard let u = URL(string: base + path) else { throw BatsyError.badURL }
        return u
    }

    @discardableResult
    func call(_ path: String, method: String = "GET", json: [String: Any]? = nil, raw: Data? = nil,
              timeout: TimeInterval = 300) async throws -> [String: Any] {
        var r = URLRequest(url: try url(path))
        r.httpMethod = method
        r.timeoutInterval = timeout
        r.setValue("BatsyMac/1.0", forHTTPHeaderField: "User-Agent")
        r.setValue("1.1", forHTTPHeaderField: "X-Batsy-Mac")
        r.setValue("mac", forHTTPHeaderField: "X-Batsy-Device")
        r.setValue(Prefs.deviceName.isEmpty ? "Mac" : Prefs.deviceName, forHTTPHeaderField: "X-Batsy-Name")
        if let json {
            r.httpBody = try JSONSerialization.data(withJSONObject: json)
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        } else if let raw {
            r.httpBody = raw
            r.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        }
        let (data, resp) = try await session.data(for: r)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        if code >= 400 && obj["say"] == nil {
            throw BatsyError.http(code, obj["error"] as? String ?? "")
        }
        return obj
    }

    // --- asking --------------------------------------------------------------------------------------------------
    func ask(_ text: String, image: Data? = nil, kind: String? = nil, path: String? = nil) async throws -> String {
        var body: [String: Any] = ["text": text, "speak": Prefs.speakOnLaptop]
        if let image { body["image"] = image.base64EncodedString() }
        if let kind { body["kind"] = kind }
        if let path { body["path"] = path }
        let r = try await call("/api/mac/ask", method: "POST", json: body)
        return r["say"] as? String ?? "Done."
    }

    func voice(_ audio: Data) async throws -> (heard: String, say: String) {
        let r = try await call("/api/mac/voice?speak=\(Prefs.speakOnLaptop ? 1 : 0)", method: "POST", raw: audio)
        return (r["heard"] as? String ?? "", r["say"] as? String ?? "")
    }

    /// to: "inbox" (arrives like a Taildrop file: filed under you and announced) or "ask" (kept for a question).
    func upload(_ file: URL, to: String) async throws -> [String: Any] {
        let data = try Data(contentsOf: file)
        let name = file.lastPathComponent.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? "file"
        return try await call("/api/mac/upload?name=\(name)&to=\(to)", method: "POST", raw: data, timeout: 900)
    }

    func note(_ text: String) async throws -> String {
        let r = try await call("/api/brain", method: "POST", json: ["text": text])
        return r["say"] as? String ?? "Noted."
    }

    /// The talk key, mirrored on the laptop's overlay (fire and forget: never holds up talking).
    func listening(_ body: [String: Any]) {
        Task.detached(priority: .utility) {
            _ = try? await self.call("/api/mac/listening", method: "POST", json: body, timeout: 3)
        }
    }

    func status() async throws -> [String: Any] { try await call("/api/status", timeout: 15) }

    func stop() async { _ = try? await call("/api/batsy", method: "POST", json: ["action": "stop"], timeout: 10) }

    func spotify(_ action: String) async -> String {
        let r = try? await call("/api/spotify", method: "POST", json: ["action": action], timeout: 15)
        return r?["say"] as? String ?? ""
    }
}
