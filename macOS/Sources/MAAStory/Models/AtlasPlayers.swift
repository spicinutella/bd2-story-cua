import Foundation

/// Local names never become command-line arguments or path components.
struct AtlasPlayers: Codable {
    private(set) var selected = "default"
    private(set) var names = [String: String]()

    var ids: [String] {
        ["default"] + names.keys.sorted { (names[$0] ?? "") < (names[$1] ?? "") }
    }

    func name(_ id: String) -> String {
        names[id] ?? tr("默认玩家", "預設玩家", "Default player")
    }

    func canCreate(_ raw: String) -> Bool {
        let name = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return (1...40).contains(name.count) &&
            !(Array(names.values) + ["默认玩家", "預設玩家", "Default player"]).contains {
                $0.localizedCaseInsensitiveCompare(name) == .orderedSame
            }
    }

    mutating func create(_ raw: String) {
        guard canCreate(raw) else { return }
        selected = UUID().uuidString.lowercased()
        names[selected] = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    mutating func select(_ id: String) {
        if ids.contains(id) { selected = id }
    }

    func url(in root: URL) -> URL {
        root.appendingPathComponent("runs/atlas/\(selected)/index.html")
    }

    private static func key(_ root: URL) -> String {
        "atlasPlayers." + root.standardizedFileURL.path
    }

    static func load(in root: URL?, defaults: UserDefaults) -> Self {
        guard let root, let data = defaults.data(forKey: key(root)),
              let players = try? JSONDecoder().decode(Self.self, from: data),
              players.ids.contains(players.selected),
              players.names.keys.allSatisfy({ $0.wholeMatch(of: #/[a-z0-9][a-z0-9_-]{0,47}/#) != nil && $0 != "default" })
        else { return Self() }
        return players
    }

    func save(in root: URL, defaults: UserDefaults) {
        defaults.set(try? JSONEncoder().encode(self), forKey: Self.key(root))
    }
}
