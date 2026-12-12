import Foundation
import CryptoKit

enum ModelSource: String, Codable, CaseIterable {
    case project = "项目配置"
    case local = "本地模型"
    case api = "兼容 API"

    // rawValue is part of saved profiles and Keychain account names.
    var title: String {
        switch self {
        case .project: tr("项目配置", "專案設定", "Project settings")
        case .local: tr("本地模型", "本機模型", "Local model")
        case .api: tr("兼容 API", "相容 API", "Compatible API")
        }
    }
}

struct ModelEndpoint: Codable, Equatable {
    var address = ""
    var model = ""
    var sendThinking = false
    var hasKey = false

    func validatedURL(for source: ModelSource, isExpert: Bool) throws -> URL {
        let base = try ModelCatalog.baseURL(address)
        if isExpert && !ModelCatalog.isLocal(base) && base.scheme != "https" {
            throw InterfaceError("远程专家模型需要 HTTPS 地址。本机服务可使用 HTTP。",
                                "遠端專家模型需要 HTTPS 位址。本機服務可使用 HTTP。",
                                "Use HTTPS for a remote expert model. Local services can use HTTP.")
        }
        if source == .local && !ModelCatalog.isLocal(base) {
            throw InterfaceError("本地模型需使用本机地址。局域网或云端请选「兼容 API」。",
                                "本機模型需使用本機位址。區域網路或雲端請選「相容 API」。",
                                "Local models require a loopback address. For LAN or cloud services, choose Compatible API.")
        }
        return base
    }

    func normalized(for source: ModelSource, isExpert: Bool = false) throws -> ModelEndpoint {
        let base = try validatedURL(for: source, isExpert: isExpert)
        var copy = self
        copy.address = base.absoluteString
        copy.model = model.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !copy.model.isEmpty, copy.model.rangeOfCharacter(from: .controlCharacters) == nil else {
            throw InterfaceError("请选择模型，或填写服务端的模型 ID。",
                                "請選擇模型，或填寫伺服器的模型 ID。",
                                "Choose a model or enter its model ID from the server.")
        }
        return copy
    }

    func expertEnvironment(key: String) -> [String: String] {
        ["EXPERT_PROVIDER": "openai", "EXPERT_BASE_URL": address,
         "EXPERT_MODEL": model, "EXPERT_API_KEY": key]
    }

    func environment(key: String) -> [String: String] {
        // Deliberately override an existing .env key even for a keyless server.
        ["OMLX_BASE_URL": address, "OMLX_MODEL": model, "OMLX_API_KEY": key,
         "OMLX_SEND_THINKING_KWARG": sendThinking ? "true" : "false"]
    }
}

struct ModelProfiles: Codable, Equatable {
    var source = ModelSource.project
    var local = ModelEndpoint(address: "http://127.0.0.1:1109/v1", sendThinking: true)
    var api = ModelEndpoint()

    // Optional so preferences saved before expert selection remain readable.
    var expert: ExpertProfile?

    func environment(expertEnabled: Bool, readKey: (ModelSource, String, Bool) throws -> String) throws -> [String: String] {
        var env: [String: String] = [:]
        if source != .project {
            let endpoint = try active.normalized(for: source)
            let key = endpoint.hasKey ? try readKey(source, endpoint.address, false) : ""
            env = endpoint.environment(key: key)
        }
        if expertEnabled, let expert, expert.custom {
            let endpoint = try expert.endpoint.normalized(for: .api, isExpert: true)
            let key = endpoint.hasKey ? try readKey(.api, endpoint.address, true) : ""
            env.merge(endpoint.expertEnvironment(key: key)) { _, new in new }
        }
        return env
    }

    var active: ModelEndpoint {
        get { source == .local ? local : api }
        set {
            if source == .local { local = newValue }
            if source == .api { api = newValue }
        }
    }

    static func key(for root: URL) -> String {
        "models." + SHA256.hash(data: Data(root.standardizedFileURL.path.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    static func load(root: URL?, defaults: UserDefaults) -> Self {
        guard let root, let data = defaults.data(forKey: key(for: root)) else { return Self() }
        return (try? JSONDecoder().decode(Self.self, from: data)) ?? Self()
    }
}

struct ExpertProfile: Codable, Equatable {
    var custom = false
    var endpoint = ModelEndpoint()
}

/// Ephemeral editing state. Only endpoint metadata gets encoded in preferences.
struct ModelEdit {
    var source: ModelSource
    var draft: ModelEndpoint
    var key = ""
    var clearKey = false
    var models: [String] = []

    mutating func resetCredentials() {
        key = ""
        clearKey = false
        models = []
    }

    func validated(isExpert: Bool) throws -> ModelEdit {
        if source == .project { return self }
        var edit = self
        edit.draft = try draft.normalized(for: source, isExpert: isExpert)
        edit.key = key.trimmingCharacters(in: .whitespacesAndNewlines)
        if edit.key.rangeOfCharacter(from: .controlCharacters) != nil {
            throw InterfaceError("密钥包含换行或控制字符。", "金鑰包含換行或控制字元。",
                                "The API key contains line breaks or control characters.")
        }
        return edit
    }

    func saveEndpoint(root: URL, original: ModelEndpoint, isExpert: Bool) throws -> ModelEndpoint {
        var endpoint = draft
        let vault = ModelKeychain(root: root, source: source, address: endpoint.address, isExpert: isExpert)
        let sameServer = endpoint.address == original.address
        endpoint.hasKey = sameServer && original.hasKey
        if !key.isEmpty {
            try vault.save(key)
            endpoint.hasKey = true
        } else if clearKey && endpoint.hasKey {
            try vault.remove()
            endpoint.hasKey = false
        }
        if !sameServer && original.hasKey {
            try ModelKeychain(root: root, source: source, address: original.address, isExpert: isExpert).remove()
        }
        return endpoint
    }
}
