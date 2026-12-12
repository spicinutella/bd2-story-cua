import Foundation
import Security

/// The account includes the exact base URL. Editing the address never forwards
/// the old key to a newly selected server.
struct ModelKeychain {
    let root: URL
    let source: ModelSource
    let address: String
    var isExpert = false

    var account: String {
        let role = isExpert ? "expert" : source.rawValue
        return ModelProfiles.key(for: root) + "|" + role + "|" + address
    }

    private var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "local.bd2.MAAStory.models",
         kSecAttrAccount as String: account]
    }

    func read() throws -> String {
        var request = query
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data, let value = String(data: data, encoding: .utf8) else {
            throw InterfaceError("无法读取钥匙串，请重新填写 API Key，或选择清除密钥。",
                                "無法讀取鑰匙圈，請重新填寫 API Key，或選擇清除金鑰。",
                                "Couldn’t read Keychain. Re-enter the API key or remove the saved key.")
        }
        return value
    }

    func save(_ key: String) throws {
        let payload: [String: Any] = [kSecValueData as String: Data(key.utf8)]
        var status = SecItemUpdate(query as CFDictionary, payload as CFDictionary)
        if status == errSecItemNotFound {
            var request = query.merging(payload) { _, new in new }
            let role = isExpert ? tr("专家模型", "專家模型", "Expert model") : tr("主模型", "主模型", "Primary model")
            request[kSecAttrLabel as String] = "MAA Story · \(role) · " + (URL(string: address)?.host ?? source.title)
            request[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            status = SecItemAdd(request as CFDictionary, nil)
        }
        guard status == errSecSuccess else {
            throw InterfaceError("无法将 API Key 保存到登录钥匙串。", "無法將 API Key 儲存到登入鑰匙圈。",
                                "Couldn’t save the API key to your login keychain.")
        }
    }

    func remove() throws {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw InterfaceError("无法清除钥匙串中已保存的密钥。", "無法清除鑰匙圈中已儲存的金鑰。",
                                "Couldn’t remove the saved key from Keychain.")
        }
    }
}
