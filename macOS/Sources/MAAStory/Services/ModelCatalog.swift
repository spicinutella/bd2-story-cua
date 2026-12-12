import Foundation

enum ModelCatalog {
    static func baseURL(_ input: String) throws -> URL {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        let invalid = InterfaceError("请输入完整的 http:// 或 https:// 服务地址，地址中不能包含账号、密码、查询参数或片段。",
                                 "請輸入完整的 http:// 或 https:// 服務位址，位址中不能包含帳號、密碼、查詢參數或片段。",
                                 "Enter a full HTTP or HTTPS URL without a username, password, query, or fragment.")
        guard text.rangeOfCharacter(from: .whitespacesAndNewlines.union(.controlCharacters)) == nil,
              var parts = URLComponents(string: text),
              let scheme = parts.scheme?.lowercased(), ["http", "https"].contains(scheme),
              let host = parts.encodedHost, !host.isEmpty, !host.contains("%"),
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.rangeOfPort == nil || (1...65535).contains(parts.port ?? 0),
              !text.dropFirst(scheme.count + 3).prefix(while: { $0 != "/" }).hasSuffix(":")
        else { throw invalid }

        // 支持粘贴完整接口地址，保留反向代理的路径前缀和原始转义。
        parts.scheme = scheme
        var path = parts.percentEncodedPath
        while path.hasSuffix("/") { path.removeLast() }
        if let suffix = ["/chat/completions", "/models"].first(where: { path.hasSuffix($0) }) {
            path.removeLast(suffix.count)
            while path.hasSuffix("/") { path.removeLast() }
        }
        parts.percentEncodedPath = path.isEmpty ? "/v1" : path
        guard let result = parts.url else { throw invalid }
        return result
    }

    static func isLocal(_ base: URL) -> Bool {
        guard let host = base.host?.lowercased() else { return false }
        return ["localhost", "127.0.0.1", "[::1]", "::1"].contains(host)
    }

    static func request(base: URL, key: String) throws -> URLRequest {
        let url = try baseURL(base.absoluteString).appendingPathComponent("models")
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 8)
        request.httpMethod = "GET"
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        let token = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard token.rangeOfCharacter(from: .controlCharacters) == nil else {
            throw InterfaceError("API 密钥包含换行或控制字符，请重新填写。",
                             "API 金鑰包含換行或控制字元，請重新填寫。",
                             "Re-enter the API key without line breaks or control characters.")
        }
        if !token.isEmpty { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        return request
    }

    static func fetch(base: URL, key: String) async throws -> [String] {
        let request = try request(base: base, key: key)
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.timeoutIntervalForResource = 15
        if isLocal(base) { config.connectionProxyDictionary = [:] }
        let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            if Task.isCancelled { throw CancellationError() }
            switch (error as? URLError)?.code {
            case .timedOut:
                throw InterfaceError("请求超时，请确认模型服务已启动。", "請求逾時，請確認模型服務已啟動。",
                                 "The request timed out. Check that the model service is running.")
            case .appTransportSecurityRequiresSecureConnection:
                throw InterfaceError("macOS 已阻止此 HTTP 连接，请使用 HTTPS 地址。", "macOS 已阻擋此 HTTP 連線，請使用 HTTPS 位址。",
                                 "macOS blocked this HTTP connection. Use an HTTPS URL.")
            default:
                throw InterfaceError("无法连接模型服务，请检查地址、端口和网络。", "無法連線至模型服務，請檢查位址、連接埠和網路。",
                                 "Couldn’t reach the model service. Check the URL, port, and network.")
            }
        }
        guard let http = response as? HTTPURLResponse else {
            throw InterfaceError("服务没有返回 HTTP 响应。", "服務未傳回 HTTP 回應。", "The service returned no HTTP response.")
        }
        return try parse(data, status: http.statusCode)
    }

    static func parse(_ data: Data, status: Int) throws -> [String] {
        // 不把响应正文或请求地址带进错误提示，服务端可能会回显认证信息。
        switch status {
        case 200..<300: break
        case 300..<400:
            throw InterfaceError("服务要求重定向，请直接填写最终 API 地址。", "服務要求重新導向，請直接填寫最終 API 位址。",
                             "The service requested a redirect. Enter the final API URL directly.")
        case 401, 403:
            throw InterfaceError("认证失败，请检查 API 密钥及模型访问权限。", "驗證失敗，請檢查 API 金鑰及模型存取權限。",
                             "Authentication failed. Check the API key and model permissions.")
        case 404:
            throw InterfaceError("未找到 /models 接口，请检查地址中的 API 路径。", "找不到 /models 端點，請檢查位址中的 API 路徑。",
                             "The /models endpoint was not found. Check the API path in the URL.")
        case 429:
            throw InterfaceError("请求过于频繁或配额已用完，请稍后重试。", "請求過於頻繁或配額已用完，請稍後再試。",
                             "Rate limit or quota reached. Try again later.")
        default:
            throw InterfaceError("获取模型列表失败（HTTP \(status)）。", "無法取得模型列表（HTTP \(status)）。",
                             "Couldn’t fetch the model list (HTTP \(status)).")
        }
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let entries = object["data"] as? [[String: Any]] else {
            throw InterfaceError("返回的模型列表不符合 OpenAI /models 格式。", "傳回的模型列表不符合 OpenAI /models 格式。",
                             "The model list doesn’t match the OpenAI /models format.")
        }
        let names = entries.compactMap { ($0["id"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty && $0.rangeOfCharacter(from: .controlCharacters) == nil }
        return Set(names).sorted()
    }

    private final class NoRedirect: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask,
                        willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest,
                        completionHandler: @escaping (URLRequest?) -> Void) {
            completionHandler(nil)
        }
    }
}
