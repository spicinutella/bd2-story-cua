import Foundation

/// An observation from the latest collection step, not a list of completed objectives.
struct CollectionReport: Decodable, Sendable {
    let dryRun: Bool
    let scope: String
    let survey: Bool?
    let huntChests: Bool?
    let chapter: Int?
    let currentPack: Int?
    let physical: String?
    let scannedPacks: [Int]?
    let fieldChests: Bool
    let step: Int
    let historicalWarnings: [String: String]
    let areas: [Area]

    struct Area: Decodable, Sendable {
        let area: String
        let pack: Int?
        let gate: String?
        let chests: [Int]?
        let guideChests: Int?
        let countIncreases: Int?
        let unconfirmedInteractions: Int?
        let visited: Bool?
        let previewed: Bool?
        let safeZone: Bool?
        let mapIcons: [[Double]]?
        let dimGates: [[Double]]?
        let pendingReason: String?
        let litIcons: [[Double]]?
        let activatedIcons: [[Double]]?
        let priorActivations: Int?
        let itinerary: [Stop]?

        struct Stop: Decodable, Sendable {
            let kind: String
        }

        // The UI describes the plan only. Coordinates belong to the live navigator.
        func routePreview(in language: AppLanguage) -> String? {
            let stops = (itinerary ?? []).compactMap { stop -> String? in
                switch stop.kind {
                case "chest": return language.choose("宝箱", "寶箱", "Chest")
                case "gate": return language.choose("阵点", "陣點", "Gate")
                default: return nil
                }
            }
            guard !stops.isEmpty else { return nil }
            return stops.prefix(5).joined(separator: " → ") + (stops.count > 5 ? " → …" : "")
        }

        // Previously lit icons are observations. Only confirmed dim-to-lit changes count as new.
        var activations: Int {
            let prior = priorActivations.flatMap { (0...1000).contains($0) ? $0 : nil } ?? 0
            let valid = (activatedIcons ?? []).filter { xy in
                xy.count == 2 && xy.allSatisfy { (0...1000).contains($0) }
            }
            return prior + Set(valid).count
        }
        var sawLitGate: Bool { gate == "lit_on_site" || activations > 0 }
        var reached: Bool { visited == true || sawLitGate }
        var locationLabel: String {
            if reached { return tr("已到达", "已到達", "Visited") }
            if previewed == true || safeZone != nil || reading != nil {
                return tr("仅预览", "僅預覽", "Preview only")
            }
            return tr("待定位", "待定位", "Not located")
        }
        var gateLabel: String {
            sawLitGate ? tr("现场见到已点亮的传送阵", "現場見到已點亮的傳送陣", "Lit gate seen on site")
                       : tr("传送阵待核实", "傳送陣待核實", "Gate unverified")
        }

        // Only show a counter read from the map. Guide totals cannot fill in missing readings.
        var reading: (opened: Int, total: Int)? {
            guard let chests, chests.count == 2, (1...99).contains(chests[1]),
                  (0...chests[1]).contains(chests[0]) else { return nil }
            return (chests[0], chests[1])
        }

        var counter: String? { reading.map { "\($0.opened) / \($0.total)" } }

        var pendingChests: Bool {
            if (unconfirmedInteractions ?? 0) > 0 { return true }
            if let reading { return reading.opened < reading.total }
            return (guideChests ?? 0) > 0
        }

        private var issues: [Substring] { (pendingReason ?? "").split(separator: "，") }

        var pendingGates: Bool {
            // Resumed runs retain the dim-gate warning without carrying over old coordinates.
            dimGates?.isEmpty == false || issues.contains("仍有灰色阵点") || issues.contains("上次巡查仍有灰色阵点")
        }

        var needsReview: Bool {
            if pendingReason?.isEmpty == false || pendingChests || pendingGates { return true }
            // Legacy surveys counted all map icons. Hunts only target dim gates.
            let confirmed = sawLitGate ? max(1, litIcons?.count ?? 0) : 0
            return (mapIcons?.count ?? 0) > confirmed
        }

        // The gate row already shows dim icons. Keep independent chest or navigation issues.
        func reviewNotes(in language: AppLanguage) -> [String] {
            issues.compactMap { issue in
                switch issue {
                case "仍有灰色阵点", "上次巡查仍有灰色阵点", "上次巡查有阵点未实地核实":
                    return nil
                case "攻略宝箱尚待复查", "宝箱尚未收齐":
                    return language.choose("宝箱尚待复查", "寶箱尚待複查", "Chests still need checking")
                case "阵图标未触发寻路":
                    return language.choose("阵图标未触发寻路", "陣圖示未觸發尋路", "Gate icon did not start navigation")
                case "多次重新定位后没有前进":
                    return language.choose("多次重新定位后没有前进", "多次重新定位後沒有前進", "No movement after repeated position checks")
                default:
                    return String(issue)
                }
            }
        }
    }

    struct Summary {
        let visits: Int
        let litAreas: Int
        let activations: Int
        let pendingChestAreas: Int
        let pendingGateAreas: Int
        let pending: Int
        let chestCounter: String?
        let readings: Int
        let gained: Int

        init(_ areas: [Area]) {
            visits = areas.filter(\.reached).count
            litAreas = areas.filter(\.sawLitGate).count
            activations = areas.reduce(0) { $0 + $1.activations }
            pendingChestAreas = areas.filter(\.pendingChests).count
            pendingGateAreas = areas.filter(\.pendingGates).count
            pending = areas.filter(\.needsReview).count
            let counts = areas.compactMap(\.reading)
            readings = counts.count
            let opened = counts.reduce(0) { $0 + $1.opened }
            let total = counts.reduce(0) { $0 + $1.total }
            chestCounter = total > 0 ? "\(opened) / \(total)" : nil
            gained = areas.reduce(0) { sum, row in
                guard let reading = row.reading, let delta = row.countIncreases,
                      (0...reading.opened).contains(delta) else { return sum }
                return sum + delta
            }
        }
    }

    var groups: [(pack: Int?, rows: [Area])] {
        let groups = Dictionary(grouping: areas, by: \.pack)
        return groups.keys.sorted { ($0 ?? Int.max) < ($1 ?? Int.max) }.map { pack in
            (pack, groups[pack] ?? [])
        }
    }

    // Scanned packs only completed a page sweep. The game may have locked or hidden other packs.
    var unscanned: [Int] {
        guard !dryRun, scope == "all", let scannedPacks else { return [] }
        return (1...20).filter { !scannedPacks.contains($0) }
    }

    var warningsByDate: [String] {
        historicalWarnings.keys.sorted {
            let lhs = historicalWarnings[$0] ?? "", rhs = historicalWarnings[$1] ?? ""
            return lhs == rhs ? $0 < $1 : lhs > rhs
        }
    }

    static func read(from file: URL) async -> Self? {
        let directory = file.deletingLastPathComponent()
        guard file.lastPathComponent == "collection.json", file.isLocalFile,
              (try? FileManager.default.attributesOfItem(atPath: directory.path)[.type] as? FileAttributeType) == .typeDirectory,
              let handle = try? FileHandle(forReadingFrom: file) else { return nil }
        defer { try? handle.close() }
        let limit = 4 * 1024 * 1024
        guard let data = try? handle.read(upToCount: limit + 1), data.count <= limit else { return nil }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try? decoder.decode(Self.self, from: data)
    }
}
