import Foundation

/// The app uses the checkout's Python code and .env in place. No private file is bundled.
struct StoryProject {
    let root: URL
    let python: URL?
    private let primaryModelID: String?
    var model: String { primaryModelID ?? tr("使用项目默认模型", "使用專案預設模型", "Project default model") }
    let playCover: String
    let gameBundle: String
    let primaryIsLocal: Bool
    private let expertModelID: String?
    var expertModel: String { expertModelID ?? tr("未配置模型", "尚未設定模型", "No model configured") }
    let expertUsesDeepSeek: Bool
    let hasExpertKey: Bool
    private let secrets: [String]

    static func isProject(_ url: URL) -> Bool {
        ["main.py", "config.py", "gui_control.py", "tests"].allSatisfy {
            FileManager.default.fileExists(atPath: url.appendingPathComponent($0).path)
        }
    }

    static func find() -> URL? {
        let parent = Bundle.main.bundleURL.deletingLastPathComponent()
        let candidates = [parent, parent.deletingLastPathComponent(),
                          UserDefaults.standard.url(forKey: "storyRoot")]
        return candidates.compactMap { $0 }.first(where: isProject)
    }

    init(_ root: URL, environment: [String: String] = ProcessInfo.processInfo.environment) {
        self.root = root
        var env = environment
        let contents = try? String(contentsOf: root.appendingPathComponent(".env"), encoding: .utf8)
        for line in (contents ?? "").split(whereSeparator: \.isNewline) {
            let pair = line.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            guard pair.count == 2 else { continue }
            let key = pair[0].trimmingCharacters(in: .whitespaces)
            guard !key.hasPrefix("#"), env[key] == nil else { continue }
            var value = pair[1].trimmingCharacters(in: .whitespaces)
            if value.count >= 2, value.first == value.last, value.first == "\"" || value.first == "'" {
                value = String(value.dropFirst().dropLast())
            }
            env[key] = value
        }
        let fm = FileManager.default
        func path(_ name: String) -> URL? {
            guard let raw = env[name], !raw.isEmpty else { return nil }
            return URL(fileURLWithPath: (raw as NSString).expandingTildeInPath, relativeTo: root).standardizedFileURL
        }
        let candidates: [URL?] = [
            path("BD2_CUA_PYTHON"),
            path("MFABD2_ROOT")?.appendingPathComponent("python/bin/python3"),
            fm.homeDirectoryForCurrentUser.appendingPathComponent("Applications/MFABD2/python/bin/python3"),
            URL(fileURLWithPath: "/Applications/MFABD2/python/bin/python3"),
            root.appendingPathComponent(".venv/bin/python3"),
            URL(fileURLWithPath: "/opt/homebrew/bin/python3"),
            URL(fileURLWithPath: "/usr/local/bin/python3"),
            URL(fileURLWithPath: "/usr/bin/python3")
        ]
        python = candidates.compactMap { $0 }.first { fm.isExecutableFile(atPath: $0.path) && !$0.hasDirectoryPath }
        primaryModelID = env["OMLX_MODEL"]
        let primary = env["OMLX_BASE_URL"] ?? "http://127.0.0.1:1109/v1"
        primaryIsLocal = URL(string: primary).map(ModelCatalog.isLocal) ?? false
        expertUsesDeepSeek = (env["EXPERT_PROVIDER"] ?? "deepseek").lowercased() == "deepseek"
        expertModelID = expertUsesDeepSeek ? env["DEEPSEEK_MODEL"] ?? "deepseek-flash" : env["EXPERT_MODEL"]
        let expertKey = env[expertUsesDeepSeek ? "DEEPSEEK_API_KEY" : "EXPERT_API_KEY"] ?? ""
        hasExpertKey = !expertKey.isEmpty && !expertKey.hasPrefix("your_")
        playCover = env["PLAYCOVER_ADDRESS"] ?? "127.0.0.1:1717"
        gameBundle = env["PLAYCOVER_BUNDLE_ID"] ?? "com.neowizgames.game.browndust2ios"
        secrets = ["OMLX_API_KEY", "DEEPSEEK_API_KEY", "EXPERT_API_KEY"].compactMap { env[$0] }.filter { !$0.isEmpty }
    }

    func redacted(_ line: String) -> String {
        secrets.reduce(line) { text, secret in text.replacingOccurrences(of: secret, with: "••••") }
    }

    // Track one set of inputs so changing routes alone cannot invalidate the test results.
    func revision() -> [String: Date] {
        let fm = FileManager.default
        let files = (try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? []
        var inputs = files.filter { $0.pathExtension == "py" || $0.lastPathComponent == ".env" } + [python].compactMap { $0 }
        inputs.append(root.appendingPathComponent("knowledge/map_collection.json"))
        inputs.append(root.appendingPathComponent("treasure_atlas.html"))
        return Dictionary(uniqueKeysWithValues: Set(inputs).map {
            ($0.path, (try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast)
        })
    }
}
