import Foundation

enum Stage: Equatable {
    case tests, check, calibration, live

    var title: String { title(in: LanguageSettings.shared.language) }

    func title(in language: AppLanguage, collecting: Bool = false) -> String {
        switch self {
        case .tests: language.choose("单元测试", "單元測試", "Unit tests")
        case .check: language.choose("连接检查", "連線檢查", "Connection check")
        case .calibration: language.choose("模拟检查", "模擬檢查", "Dry run")
        case .live: collecting ? language.choose("攻略寻宝", "攻略尋寶", "Treasure hunt")
                              : language.choose("主线推图", "主線推圖", "Story run")
        }
    }
}

enum CollectionScope: String, Codable, CaseIterable {
    case current, chapter, all

    var title: String {
        switch self {
        case .current: tr("当前地图", "目前地圖", "Current map")
        case .chapter: tr("指定章节", "指定章節", "One chapter")
        case .all: tr("全部主线卡带", "全部主線卡帶", "All story packs")
        }
    }
}

struct RunOptions: Codable, Equatable {
    // Stored preferences from before map collection have no scope and still run the story.
    var collection: CollectionScope?
    var huntChapter: Int?
    var readStory = false
    var pauseBattle = false
    var fastPath = true
    var expert = false
    // Older installations never sent hunt screenshots to an expert.
    var huntExpert: Bool?
    var fieldChests = true
    var quickExplore = true
    var autoPuzzle = true
    var puzzleThinking = true
    var knowledge = true
    var learnGuides = true
    var webSearch = true
    var saveWait = false
    var frames = "adaptive"
    var limit = 15
    var unlimited = false
    var interval = 1.0
    var retention = 50

    var collecting: Bool { collection != nil }
    var hunting: Bool {
        get { collecting }
        set { collection = newValue ? collection ?? .all : nil }
    }
    var huntScope: CollectionScope {
        get { collection ?? .current }
        set { collection = newValue }
    }
    var selectedChapter: Int {
        get { min(20, max(1, huntChapter ?? 1)) }
        set { huntChapter = min(20, max(1, newValue)) }
    }
    var usesExpert: Bool {
        get { collecting ? huntExpert == true : expert }
        set {
            if collecting { huntExpert = newValue }
            else { expert = newValue }
        }
    }
    var maxSteps: Int { unlimited ? 0 : max(1, limit) }

    func arguments(for stage: Stage, atlasProfile: String = "default", survey: Bool = false) -> [String] {
        if stage == .tests { return ["-u", "-m", "unittest", "discover", "-s", "tests"] }
        var args = ["-u", "main.py"]
        if let collection {
            let scope: CollectionScope = survey && collection != .chapter ? .all : collection
            args += ["--collect-map", scope.rawValue]
            if scope == .chapter { args += ["--chapter", String(selectedChapter)] }
            args += ["--atlas-profile", atlasProfile, survey ? "--survey-only" : "--hunt-chests"]
            if !survey && usesExpert { args.append("--hunt-expert") }
        }
        if !usesExpert || (collecting && survey) { args.append("--no-expert") }
        if stage == .check { return args + ["--check"] }
        if !collecting && !fastPath { args.append("--no-fast-path") }
        if !collecting && !fieldChests { args.append("--no-field-chests") }
        if collecting || !quickExplore { args.append("--no-quick-explore") }
        if collecting || !autoPuzzle { args.append("--no-auto-puzzle") }
        args.append(!collecting && autoPuzzle && puzzleThinking ? "--puzzle-thinking" : "--no-puzzle-thinking")
        if !collecting && !knowledge { args.append("--no-knowledge-base") }
        if collecting || !learnGuides { args.append("--no-guide-learning") }
        if collecting || !webSearch { args.append("--no-web-search") }
        if collecting || saveWait { args.append("--save-wait-screenshots") }
        if stage == .calibration { args.append("--dry-run") }
        return args + [
            "--story-mode", collecting || readStory ? "read" : "skip",
            "--battle-mode", collecting || pauseBattle ? "pause" : "auto",
            "--dual-frame", collecting ? "off" : frames,
            "--step-interval", String(interval),
            "--keep-screenshots", String(stage == .calibration ? 3 : max(0, retention)),
            "--max-steps", String(stage == .calibration ? 3 : maxSteps)
        ]
    }

    // Gameplay flags do not affect calibration. An expert toggle changes the required services.
    func usesSameServices(as other: Self) -> Bool { usesExpert == other.usesExpert }
}
