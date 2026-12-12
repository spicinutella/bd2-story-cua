import XCTest
@testable import MAAStory

final class RunOptionsTests: XCTestCase {
    func testOneClickSurveyIsAllChaptersUnlessOneChapterWasSelected() {
        var options = RunOptions()
        options.huntExpert = true
        for scope in [CollectionScope.current, .all] {
            options.collection = scope
            for stage in [Stage.check, .calibration, .live] {
                let args = options.arguments(for: stage, atlasProfile: "new", survey: true)
                XCTAssertTrue(args.joined(separator: " ").contains("--collect-map all --atlas-profile new --survey-only --no-expert"))
                XCTAssertTrue(Set(["--hunt-expert", "--hunt-chests", "--chapter"]).isDisjoint(with: args))
                XCTAssertTrue(options.arguments(for: stage).contains("--hunt-expert"))
            }
        }
    }

    func testHuntExpertRequiresSeparateOptInAndNeverUsesSearch() throws {
        var run = RunOptions()
        run.collection = .all
        let before = run
        run.usesExpert = true
        XCTAssertFalse(run.usesSameServices(as: before))
        XCTAssertFalse(run.expert)
        let saved = try JSONDecoder().decode(RunOptions.self, from: JSONEncoder().encode(run))
        for scope in CollectionScope.allCases {
            run.collection = scope
            XCTAssertTrue(run.usesSameServices(as: saved))
            for stage in [Stage.check, .calibration, .live] {
                let args = run.arguments(for: stage)
                XCTAssertTrue(args.contains("--hunt-expert"))
                XCTAssertFalse(args.contains("--no-expert"))
                if stage != .check { XCTAssertTrue(args.contains("--no-web-search")) }
            }
        }
        run.hunting = false
        XCTAssertFalse(run.usesExpert)
        XCTAssertFalse(run.arguments(for: .live).contains("--hunt-expert"))
        run.usesExpert = true
        run.hunting = true
        run.usesExpert = false
        XCTAssertTrue(run.expert)
        XCTAssertTrue(run.arguments(for: .live).contains("--no-expert"))
        XCTAssertFalse(run.arguments(for: .live).contains("--hunt-expert"))
    }

    func testHuntRequiresExplicitSelectionAndAlwaysUsesGuidesAndChests() {
        var options = RunOptions()
        options.fieldChests = false
        options.knowledge = false
        XCTAssertFalse(options.hunting)
        options.hunting = true
        XCTAssertEqual(options.collection, .all)
        for scope in CollectionScope.allCases {
            options.huntScope = scope
            for stage in [Stage.check, .calibration, .live] {
                let args = options.arguments(for: stage)
                XCTAssertTrue(args.contains("--hunt-chests"))
                XCTAssertTrue(args.joined(separator: " ").contains("--collect-map " + scope.rawValue))
                XCTAssertTrue(Set(["--survey-only", "--no-field-chests", "--no-knowledge-base"]).isDisjoint(with: args))
            }
        }
        options.hunting = false
        let args = options.arguments(for: .live)
        XCTAssertFalse(args.contains("--hunt-chests"))
        XCTAssertFalse(args.contains("--collect-map"))
        XCTAssertTrue(args.contains("--no-field-chests"))
        XCTAssertTrue(args.contains("--no-knowledge-base"))
    }

    func testCollectionMigratesOlderSettingsAndKeepsStoryPreferences() throws {
        let legacy = Data(#"""
        {"readStory":true,"pauseBattle":true,"fastPath":false,"expert":true,"fieldChests":false,
         "quickExplore":true,"autoPuzzle":true,"puzzleThinking":true,"knowledge":true,"learnGuides":true,
         "webSearch":true,"saveWait":false,"frames":"always","limit":99,"unlimited":false,"interval":1.1,"retention":21}
        """#.utf8)
        var options = try JSONDecoder().decode(RunOptions.self, from: legacy)
        XCTAssertFalse(options.collecting)
        XCTAssertTrue(options.usesExpert)
        XCTAssertFalse(options.fieldChests)
        XCTAssertEqual(options.limit, 99)
        let story = options
        XCTAssertFalse(story.arguments(for: .live).contains("--collect-map"))
        for scope in CollectionScope.allCases {
            options.collection = scope
            XCTAssertFalse(options.usesSameServices(as: story))
            XCTAssertFalse(options.usesExpert)
            XCTAssertTrue(options.expert)
            XCTAssertEqual(options.arguments(for: .tests), story.arguments(for: .tests))
            XCTAssertEqual(try JSONDecoder().decode(RunOptions.self, from: JSONEncoder().encode(options)), options)
            for stage in [Stage.check, .calibration, .live] {
                let args = options.arguments(for: stage)
                XCTAssertTrue(args.contains("--no-expert"))
                XCTAssertFalse(args.contains("--no-fast-path"))
                XCTAssertTrue(args.joined(separator: " ").contains("--collect-map " + scope.rawValue))
                if stage == .check { continue }
                for flag in ["--hunt-chests", "--no-auto-puzzle", "--no-puzzle-thinking",
                             "--no-quick-explore", "--no-web-search", "--no-guide-learning", "--save-wait-screenshots"] {
                    XCTAssertTrue(args.contains(flag), flag)
                }
                XCTAssertFalse(args.contains("--no-knowledge-base"))
                XCTAssertFalse(args.contains("always"))
                XCTAssertEqual(args.last, stage == .calibration ? "3" : "99")
            }
        }
        options.collection = nil
        XCTAssertEqual(options, story)
        XCTAssertTrue(options.arguments(for: .live).contains("--no-fast-path"))
    }

    func testCollectionRoutingAndRecognitionSettingsReuseServices() {
        var options = RunOptions()
        options.collection = .current
        XCTAssertFalse(options.arguments(for: .live).contains("--no-field-chests"))
        let current = options
        options.collection = .all
        options.unlimited = true
        options.limit = 470
        XCTAssertTrue(options.usesSameServices(as: current))
        let all = options
        options.knowledge = false
        XCTAssertTrue(options.usesSameServices(as: all))
        options = all
        options.fieldChests = false
        XCTAssertTrue(options.usesSameServices(as: all))
        options.knowledge = false
        for stage in [Stage.live, .calibration] {
            let args = options.arguments(for: stage)
            XCTAssertFalse(args.contains("--no-knowledge-base"))
            XCTAssertFalse(args.contains("--no-field-chests"))
            XCTAssertFalse(args.contains("--no-fast-path"))
            XCTAssertFalse(args.contains("skip"))
            XCTAssertFalse(args.contains("auto"))
        }
    }

    func testChapterSelectionIsScopedAndReusesCalibration() throws {
        var options = RunOptions()
        options.collection = .chapter
        XCTAssertNil(options.huntChapter)
        let first = options
        options.selectedChapter = 20
        XCTAssertTrue(options.usesSameServices(as: first))
        let restored = try JSONDecoder().decode(RunOptions.self, from: JSONEncoder().encode(options))
        for stage in [Stage.check, .calibration, .live] {
            for (run, chapter) in [(first, 1), (restored, 20)] {
                XCTAssertTrue(run.arguments(for: stage).joined(separator: " ")
                    .contains("--collect-map chapter --chapter \(chapter) "))
            }
        }
        options.huntChapter = 0
        XCTAssertEqual(options.selectedChapter, 1)
        options.huntChapter = 21
        XCTAssertEqual(options.selectedChapter, 20)
        for scope in [CollectionScope.current, .all, nil] {
            options.collection = scope
            XCTAssertFalse(options.arguments(for: .live).contains("--chapter"))
        }
    }

    func testOneFeatureAtATimeInSimulationAndLiveRun() {
        let switches: [(WritableKeyPath<RunOptions, Bool>, String)] = [
            (\.fieldChests, "--no-field-chests"), (\.quickExplore, "--no-quick-explore"),
            (\.autoPuzzle, "--no-auto-puzzle"), (\.puzzleThinking, "--no-puzzle-thinking"),
            (\.knowledge, "--no-knowledge-base"), (\.learnGuides, "--no-guide-learning"),
            (\.webSearch, "--no-web-search"), (\.fastPath, "--no-fast-path")
        ]
        for (key, flag) in switches {
            var options = RunOptions()
            options[keyPath: key] = false
            for stage in [Stage.live, Stage.calibration] {
                let args = options.arguments(for: stage)
                XCTAssertTrue(args.contains(flag), flag)
                XCTAssertEqual(args.contains("--dry-run"), stage == .calibration)
                XCTAssertEqual(args.contains("--no-field-chests"), key == \.fieldChests)
                XCTAssertEqual(args.contains("--no-quick-explore"), key == \.quickExplore)
            }
            XCTAssertTrue(options.usesSameServices(as: RunOptions()))
            options[keyPath: key] = true
            XCTAssertFalse(options.arguments(for: .live).contains(flag))
        }
    }

    func testLimitsAndModelSelection() {
        var run = RunOptions()
        run.readStory = true
        run.pauseBattle = true
        run.unlimited = true
        run.frames = "off"
        run.saveWait = true
        XCTAssertEqual(run.arguments(for: .calibration).last, "3")
        XCTAssertEqual(run.arguments(for: .live).last, "0")
        XCTAssertTrue(run.arguments(for: .check).contains("--no-expert"))
        run.expert = true
        let args = run.arguments(for: .live)
        XCTAssertFalse(args.contains("--no-expert"))
        for value in ["read", "pause", "off", "--save-wait-screenshots"] { XCTAssertTrue(args.contains(value)) }
    }
}
