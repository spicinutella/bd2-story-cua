import AppKit
import XCTest
@testable import MAAStory

final class StorySessionTests: XCTestCase {
    // A private stand-in for the Python executable. It only writes into the test's
    // temporary project and communicates with StoryProcess through its real pipes.
    private let executable = #"""
    #!/bin/sh
    set -eu
    echo "$*" >> calls
    if [ "${3:-}" = "--init-atlas" ]; then
        [ -z "${BD2_STORY_GUI:-}" ] && [ "$4" = "--atlas-profile" ] || exit 13
        /bin/mkdir -p "runs/atlas/$5"
        : > "runs/atlas/$5/index.html"
        exit 0
    fi
    if [ "$*" = "-u -m unittest discover -s tests" ]; then
        [ -z "${BD2_CALIBRATED_SIZE:-}" ]
        [ -z "${BD2_STORY_GUI:-}" ]
        echo "Ran 3 tests in 0.001s" >&2
        exit 0
    fi
    [ "$BD2_STORY_GUI" = 1 ] && [ -n "$BD2_STORY_GUI_TOKEN" ] || exit 2
    [ -z "${_BD2_HOTFIX_FROM:-}" ] || exit 10
    case "$*" in
      *--check*|*--dry-run*) [ -z "${BD2_COLLECTION_SESSION:-}" ] || exit 11 ;;
      *--collect-map*) echo "$BD2_COLLECTION_SESSION" >> collection-sessions ;;
      *) [ -z "${BD2_COLLECTION_SESSION:-}" ] || exit 12 ;;
    esac
    if [ -f expect-new-model ]; then
        [ "$OMLX_MODEL" = new-model ] || exit 9
    fi
    event() { printf '@@BD2 {"token":"%s",%s}\n' "$BD2_STORY_GUI_TOKEN" "$1"; }
    case "$*" in
      *--check*)
        [ -z "${BD2_CALIBRATED_SIZE:-}" ]
        event '"event":"check","service":"local","status":"ok"'
        event '"event":"check","service":"expert","status":"disabled"'
        event '"event":"check","service":"game","status":"ok"'
        ;;
      *--dry-run*)
        [ -z "${BD2_CALIBRATED_SIZE:-}" ]
        case "$*" in *"--max-steps 3") ;; *) exit 3 ;; esac
        dir=runs/20260101_100000
        /bin/mkdir -p "$dir"
        : > "$dir/trace.jsonl"
        event '"event":"run","name":"20260101_100000","maxSteps":3'
        for n in 1 2 3; do
            fields='"action":"wait"'
            if [ "$n" = 1 ] && [ -f resized.png ]; then
                fields='"action":"wait","image":"step_001.png"'
                /bin/cp resized.png "$dir/step_001.png"
            fi
            if [ "$n" = 2 ] && [ -f target.jpg ]; then
                fields='"action":"click","x":300,"y":200,"image":"step_002.jpg"'
                /bin/cp target.jpg "$dir/step_002.jpg"
            fi
            printf '{"step":%s,"action_status":"simulated",%s}\n' "$n" "$fields" >> "$dir/trace.jsonl"
            event '"event":"step","step":'"$n"
        done
        ;;
      *)
        [ "${BD2_CALIBRATED_SIZE:-}" = 8x8 ] || exit 7
        case "$*" in *"--max-steps 9") ;; *) exit 4 ;; esac
        event '"event":"run","name":"20260101_100001","maxSteps":9'
        if [ -f invalidate ]; then
            event '"event":"calibration_invalid"'
            exit 8
        fi
        echo '@@BD2 {"token":"untrusted","event":"calibration_invalid"}'
        echo '@@BD2 {"token":"untrusted","event":"paused","reason":"invalid"}'
        event '"event":"step","step":1'
        read -r command && [ "$command" = pause ] || exit 5
        event '"event":"paused","reason":"等待手动操作"'
        read -r command && [ "$command" = resume ] || exit 6
        event '"event":"resumed"'
        read -r command || exit 0
        ;;
    esac
    """#

    @MainActor
    private func makeSession(noTarget: Bool = false) throws -> StorySession {
        let suite = UUID().uuidString
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(suite, isDirectory: true)
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        addTeardownBlock {
            UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
            try FileManager.default.removeItem(at: root)
        }
        let standIn = root.appendingPathComponent("fake-python")
        try Data(executable.utf8).write(to: standIn)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: standIn.path)
        try Data("BD2_CUA_PYTHON=\(standIn.path)\n".utf8).write(to: root.appendingPathComponent(".env"))
        if !noTarget {
            let bitmap = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 8, pixelsHigh: 8,
                                                        bitsPerSample: 8, samplesPerPixel: 3, hasAlpha: false,
                                                        isPlanar: false, colorSpaceName: .deviceRGB,
                                                        bytesPerRow: 0, bitsPerPixel: 0))
            // The size sent to the live child must use pixels, not this logical size.
            bitmap.size = NSSize(width: 4, height: 4)
            let data = try XCTUnwrap(bitmap.representation(using: .jpeg, properties: [:]))
            try data.write(to: root.appendingPathComponent("target.jpg"))
        }
        let session = StorySession(root: root, defaults: defaults)
        // A caller-provided interpreter must never be executed by this test.
        try XCTSkipUnless(session.project?.python?.path == standIn.path, "BD2_CUA_PYTHON overridden")
        session.options.expert = false
        session.options.limit = 9
        return session
    }

    @MainActor
    private func wait(_ session: StorySession, file: StaticString = #filePath, line: UInt = #line,
                      until ready: () -> Bool) async throws {
        let end = ContinuousClock.now + .seconds(6)
        while !ready() {
            guard ContinuousClock.now < end else {
                XCTFail("Timed out. " + session.log.suffix(8).joined(separator: "\n"), file: file, line: line)
                throw CancellationError()
            }
            try await Task.sleep(for: .milliseconds(10))
        }
    }

    @MainActor
    func testAtlasCreationAndIndependentPlayersPersistAfterRestart() async throws {
        let session = try makeSession()
        let root = try XCTUnwrap(session.project?.root)
        let defaults = try XCTUnwrap(UserDefaults(suiteName: root.lastPathComponent))
        XCTAssertEqual(session.players.selected, "default")
        session.updatePlayers { $0.create("  中文名字  ") }
        let id = session.players.selected
        XCTAssertNotNil(UUID(uuidString: id))
        XCTAssertEqual(id, id.lowercased())
        XCTAssertFalse(session.players.canCreate("中文名字"))
        XCTAssertFalse(session.players.canCreate("  "))
        var opened = [URL]()
        session.openAtlas { opened.append($0); return true }
        try await wait(session) { !session.busy }
        XCTAssertNil(session.atlasError)
        let other = StorySession(root: root, defaults: defaults)
        XCTAssertEqual(other.players.selected, id)
        XCTAssertEqual(other.players.name(id), "中文名字")
        other.openAtlas { opened.append($0); return true }
        let url = root.appendingPathComponent("runs/atlas/\(id)/index.html")
        XCTAssertEqual(opened, [url, url])
        XCTAssertEqual(try String(contentsOf: root.appendingPathComponent("calls"), encoding: .utf8),
                       "-u main.py --init-atlas --atlas-profile \(id)\n")
        other.updatePlayers { $0.select("default") }
        XCTAssertNotEqual(other.players.url(in: root), url)
        XCTAssertTrue(AtlasPlayers.load(in: root.appendingPathComponent("another"), defaults: defaults).names.isEmpty)
    }

    @MainActor
    func testSurveyBypassesExpertAndRotatesPlayerSessionWithoutRecalibration() async throws {
        let session = try makeSession()
        let root = try XCTUnwrap(session.project?.root)
        session.options.collection = .chapter
        session.options.selectedChapter = 3
        session.options.huntExpert = true
        for id in ["default", "new-player"] {
            if id != "default" { session.updatePlayers { $0.create(id) } }
            let selected = session.players.selected
            session.start(survey: true)
            defer { session.stop() }
            try await wait(session) { session.live && session.current == 1 }
            session.updatePlayers { $0.create("busy") }
            XCTAssertEqual(session.players.selected, selected)
            let calls = try String(contentsOf: root.appendingPathComponent("calls"), encoding: .utf8)
            XCTAssertTrue(calls.contains("--collect-map chapter --chapter 3 --atlas-profile \(selected) --survey-only --no-expert"))
            XCTAssertFalse(calls.contains("--hunt"))
            XCTAssertEqual(calls.components(separatedBy: "--dry-run").count, 2)
            session.stop()
            try await wait(session) { !session.busy }
            XCTAssertFalse(session.surveying)
            XCTAssertTrue(session.options.usesExpert)
            XCTAssertFalse(session.verified)
            XCTAssertEqual(session.calibratedSize, "8x8")
        }
        let ids = try String(contentsOf: root.appendingPathComponent("collection-sessions"), encoding: .utf8)
        XCTAssertEqual(Set(ids.split(separator: "\n")).count, 2)
    }

    @MainActor
    func testCheckOnlyThenLiveCommandsThroughPipes() async throws {
        let session = try makeSession()
        defer { session.stop() }
        session.check()
        try await wait(session) { !session.busy }
        XCTAssertNil(session.problem)
        XCTAssertEqual(session.passed, [.tests, .check, .calibration])
        XCTAssertEqual(session.history.steps.map(\.id), [1, 2, 3])
        XCTAssertFalse(session.showCheck)
        XCTAssertFalse(session.live)
        XCTAssertTrue(session.verified)

        session.start()
        try await wait(session) { session.live && session.current == 1 }
        XCTAssertEqual(session.playback, .running)
        XCTAssertEqual(session.budget, 9)
        session.pauseOrResume()
        try await wait(session) { session.playback == .paused }
        XCTAssertEqual(session.pauseReason, "等待手动操作")
        session.pauseOrResume()
        try await wait(session) { session.playback == .running }
        XCTAssertTrue(session.pauseReason.isEmpty)
        session.stop()
        try await wait(session) { !session.busy }
        XCTAssertNil(session.problem)
    }

    @MainActor
    func testOneClickStartsAfterAutomaticChecks() async throws {
        let session = try makeSession()
        defer { session.stop() }
        session.start()
        XCTAssertTrue(session.startAfterChecks)
        try await wait(session) { session.live && session.current == 1 }
        XCTAssertEqual(session.passed, [.tests, .check, .calibration])
        XCTAssertTrue(session.verified)
        XCTAssertFalse(session.showCheck)
        XCTAssertFalse(session.startAfterChecks)
        session.stop()
        try await wait(session) { !session.busy }
    }

    @MainActor
    func testStopCancelsPendingAutoStart() async throws {
        let session = try makeSession()
        session.start()
        session.stop()
        try await wait(session) { !session.busy }
        XCTAssertFalse(session.startAfterChecks)
        XCTAssertFalse(session.verified)
        XCTAssertTrue(session.passed.isEmpty)
    }

    func testRejectsInvalidActionCoordinates() throws {
        func valid(_ json: String) throws -> Bool {
            let line = try JSONDecoder().decode(TraceLine.self, from: Data(json.utf8))
            return line.storyStep(in: FileManager.default.temporaryDirectory).hasValidTarget
        }
        XCTAssertFalse(try valid(#"{"step":1,"action":"click","x":1020,"y":123}"#))
        XCTAssertFalse(try valid(#"{"step":1,"action":"swipe","x":500,"y":123}"#))
        XCTAssertTrue(try valid(#"{"step":1,"action":"swipe","x":500,"y":123,"x2":100,"y2":123}"#))
    }

    @MainActor
    func testOnlyWaitsDoNotStartLiveRun() async throws {
        let session = try makeSession(noTarget: true)
        defer { session.stop() }
        session.start()
        try await wait(session) { !session.busy }
        XCTAssertEqual(session.passed, [.tests, .check])
        XCTAssertEqual(session.history.steps.count, 3)
        XCTAssertNotNil(session.problem)
        XCTAssertFalse(session.startAfterChecks)
        XCTAssertFalse(session.verified)
        XCTAssertFalse(session.busy)
    }

    @MainActor
    func testExistingPreflightErrorChangesLanguageButLogStaysOriginal() async throws {
        let settings = LanguageSettings.shared
        let original = settings.language
        defer { settings.language = original }
        settings.language = .simplified
        let session = try makeSession(noTarget: true)
        defer { session.stop() }
        session.check()
        try await wait(session) { !session.busy }
        XCTAssertTrue(try XCTUnwrap(session.problem).hasPrefix("未检测到有效操作位置"))
        let log = session.log
        XCTAssertEqual(log.last, session.problem)
        settings.language = .traditional
        XCTAssertTrue(try XCTUnwrap(session.problem).hasPrefix("未偵測到有效操作位置"))
        settings.language = .english
        XCTAssertTrue(try XCTUnwrap(session.problem).hasPrefix("No valid target detected"))
        XCTAssertEqual(session.log, log)
        XCTAssertFalse(session.verified)
        XCTAssertFalse(session.busy)
    }

    @MainActor
    func testChangedStrategyKeepsCalibrationOnlyWhenIdle() async throws {
        let session = try makeSession()
        defer { session.stop() }
        session.check()
        let checked = session.options
        session.options.readStory.toggle()
        XCTAssertEqual(session.options, checked)
        try await wait(session) { !session.busy }
        XCTAssertEqual(session.passed.last, .calibration)
        session.options.readStory.toggle()
        XCTAssertFalse(session.startAfterChecks)
        XCTAssertTrue(session.verified)
        XCTAssertFalse(session.busy)
    }

    @MainActor
    func testMapScopeChangesReusePixelCalibrationAndSendItToLiveOnly() async throws {
        let session = try makeSession()
        defer { session.stop() }
        session.options.collection = .current
        session.check()
        try await wait(session) { !session.busy }
        XCTAssertEqual(session.calibratedSize, "8x8")
        session.options.collection = .all
        session.options.collection = .chapter
        session.options.selectedChapter = 6
        session.options.selectedChapter = 7
        session.options.unlimited = true
        session.options.unlimited = false
        XCTAssertTrue(session.verified)
        session.start()
        XCTAssertEqual(session.stage, .live)
        try await wait(session) { session.live && session.current == 1 }
        session.stop()
        try await wait(session) { !session.busy }
        XCTAssertTrue(session.verified)
        session.options.collection = nil
        session.options.fieldChests.toggle()
        session.options.knowledge.toggle()
        XCTAssertTrue(session.verified)
        XCTAssertEqual(session.calibratedSize, "8x8")
    }

    @MainActor
    func testSessionIDSharedOnlyByLiveCollectionsUntilAppOrGameChanges() async throws {
        let session = try makeSession()
        let root = try XCTUnwrap(session.project?.root)
        let ids = root.appendingPathComponent("collection-sessions")
        func run(_ session: StorySession) async throws -> UUID {
            defer { session.stop() }
            session.options.collection = .all
            session.start()
            try await wait(session) { session.live && session.current == 1 }
            session.stop()
            try await wait(session) { !session.busy }
            let latest = try String(contentsOf: ids, encoding: .utf8).split(separator: "\n").last
            return try XCTUnwrap(UUID(uuidString: String(try XCTUnwrap(latest))))
        }
        let first = try await run(session)
        let again = try await run(session)
        XCTAssertEqual(first, again)
        // Reopen exactly the same project and stored options.
        let other = StorySession(root: root, defaults: try XCTUnwrap(UserDefaults(suiteName: root.lastPathComponent)))
        let another = try await run(other)
        XCTAssertNotEqual(first, another)
        try XCTSkipIf(ProcessInfo.processInfo.environment["PLAYCOVER_ADDRESS"] != nil)
        let env = root.appendingPathComponent(".env")
        let updated = try String(contentsOf: env, encoding: .utf8) + "PLAYCOVER_ADDRESS=127.0.0.1:1719\n"
        try updated.write(to: env, atomically: true, encoding: .utf8)
        let changed = try await run(session)
        XCTAssertNotEqual(first, changed)
    }

    @MainActor
    func testDesktopAppIgnoresSavedPrototypeAndKeepsStorySettings() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        var old = RunOptions()
        old.collection = .chapter
        old.limit = 25
        var beta = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(old)) as? [String: Any])
        beta["surveyOnly"] = true
        beta["chapter"] = 8
        defaults.set(try JSONSerialization.data(withJSONObject: beta), forKey: "runOptions")
        let session = StorySession(root: nil, defaults: defaults)
        XCTAssertNil(session.options.huntChapter)
        XCTAssertNil(session.options.collection)
        XCTAssertEqual(session.options.limit, 25)
        for stage in [Stage.check, .calibration, .live] {
            let args = session.options.arguments(for: stage)
            XCTAssertTrue(Set(["--collect-map", "--chapter", "--survey-only", "--hunt-chests"]).isDisjoint(with: args))
        }
        session.options.hunting = true
        XCTAssertTrue(session.options.arguments(for: .live).contains("--hunt-chests"))
        session.options.huntScope = .chapter
        session.options.selectedChapter = 12
        let reopened = StorySession(root: nil, defaults: defaults)
        XCTAssertNil(reopened.options.collection)
        XCTAssertEqual(reopened.options.selectedChapter, 12)
    }

    @MainActor
    func testMixedCalibrationSizesPreventAutoStart() async throws {
        let session = try makeSession()
        defer { session.stop() }
        let root = try XCTUnwrap(session.project?.root)
        let frame = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 16, pixelsHigh: 9,
                                                   bitsPerSample: 8, samplesPerPixel: 3, hasAlpha: false,
                                                   isPlanar: false, colorSpaceName: .deviceRGB,
                                                   bytesPerRow: 0, bitsPerPixel: 0))
        let data = try XCTUnwrap(frame.representation(using: .png, properties: [:]))
        try data.write(to: root.appendingPathComponent("resized.png"))
        session.options.collection = .all
        session.start()
        try await wait(session) { !session.busy }
        XCTAssertNotNil(session.problem)
        XCTAssertNil(session.calibratedSize)
        XCTAssertEqual(session.passed, [.tests, .check])
        XCTAssertFalse(session.verified)
        XCTAssertFalse(session.startAfterChecks)
    }

    @MainActor
    func testMapPreflightIgnoresExpertAndTracksGuide() async throws {
        let session = try makeSession()
        defer { session.stop() }
        session.options.expert = true
        session.options.collection = .all
        session.check()
        try await wait(session) { !session.busy }
        XCTAssertNil(session.problem)
        XCTAssertTrue(session.verified)
        XCTAssertTrue(session.options.expert)
        XCTAssertFalse(session.options.usesExpert)
        let root = try XCTUnwrap(session.project?.root)
        let knowledge = root.appendingPathComponent("knowledge")
        try FileManager.default.createDirectory(at: knowledge, withIntermediateDirectories: true)
        try Data("{}".utf8).write(to: knowledge.appendingPathComponent("map_collection.json"))
        session.start()
        XCTAssertFalse(session.verified)
        XCTAssertEqual(session.stage, .tests)
        try await wait(session) { session.live && session.current == 1 }
        session.stop()
        try await wait(session) { !session.busy }
        XCTAssertNil(session.problem)
        session.options.collection = nil
        XCTAssertTrue(session.options.usesExpert)
        XCTAssertFalse(session.verified)
        XCTAssertEqual(session.calibratedSize, "8x8")
    }

    @MainActor
    func testScriptChangesRerunTestsAndChecksOnly() async throws {
        let session = try makeSession()
        defer { session.stop() }
        session.check()
        try await wait(session) { !session.busy }
        XCTAssertTrue(session.verified)
        let root = try XCTUnwrap(session.project?.root)
        try Data().write(to: root.appendingPathComponent("changed.py"))
        session.start()
        XCTAssertFalse(session.verified)
        XCTAssertEqual(session.stage, .tests)
        try await wait(session) { session.live && session.current == 1 }
        let calls = try String(contentsOf: root.appendingPathComponent("calls"), encoding: .utf8).split(separator: "\n")
        XCTAssertEqual(calls.filter { $0.contains("--dry-run") }.count, 1)
        XCTAssertEqual(calls.filter { $0.contains("--check") }.count, 2)
        XCTAssertEqual(calls.filter { $0.contains("unittest") }.count, 2)
        session.stop()
        try await wait(session) { !session.busy }
    }

    @MainActor
    func testModelRefreshAndExplicitRecalibration() async throws {
        let session = try makeSession()
        defer { session.stop() }
        let calls = try XCTUnwrap(session.project?.root).appendingPathComponent("calls")
        XCTAssertFalse(FileManager.default.fileExists(atPath: calls.path))
        session.check()
        try await wait(session) { !session.busy }
        try session.saveModel(source: .local, draft: ModelEndpoint(address: "http://localhost:1234", model: "new-model"),
                              key: "", removeKey: false)
        try Data().write(to: calls.deletingLastPathComponent().appendingPathComponent("expect-new-model"))
        XCTAssertFalse(session.verified)
        XCTAssertEqual(session.calibratedSize, "8x8")
        session.start()
        XCTAssertEqual(session.stage, .check)
        try await wait(session) { session.live && session.current == 1 }
        session.stop()
        try await wait(session) { !session.busy }
        session.check()
        try await wait(session) { !session.busy }
        let lines = try String(contentsOf: calls, encoding: .utf8).split(separator: "\n")
        XCTAssertEqual(lines.filter { $0.contains("--dry-run") }.count, 2)
        XCTAssertEqual(lines.filter { $0.contains("--check") }.count, 3)
        XCTAssertEqual(lines.filter { $0.contains("unittest") }.count, 2)
    }

    @MainActor
    func testChangedPlayCoverEndpointRequiresNewCalibration() async throws {
        let session = try makeSession()
        defer { session.stop() }
        try XCTSkipIf(ProcessInfo.processInfo.environment["PLAYCOVER_ADDRESS"] != nil)
        let root = try XCTUnwrap(session.project?.root)
        let env = root.appendingPathComponent(".env")
        session.check()
        try await wait(session) { !session.busy }
        XCTAssertEqual(session.calibratedSize, "8x8")
        let updated = try String(contentsOf: env, encoding: .utf8) + "PLAYCOVER_ADDRESS=127.0.0.1:1718\n"
        try updated.write(to: env, atomically: true, encoding: .utf8)
        session.start()
        XCTAssertNil(session.calibratedSize)
        try await wait(session) { session.live && session.current == 1 }
        let lines = try String(contentsOf: root.appendingPathComponent("calls"), encoding: .utf8).split(separator: "\n")
        XCTAssertEqual(lines.filter { $0.contains("--dry-run") }.count, 2)
        session.stop()
        try await wait(session) { !session.busy }
    }

    @MainActor
    func testLiveCaptureChangeInvalidatesCalibration() async throws {
        let session = try makeSession()
        defer { session.stop() }
        let root = try XCTUnwrap(session.project?.root)
        try Data().write(to: root.appendingPathComponent("invalidate"))
        session.start()
        try await wait(session) { !session.busy }
        XCTAssertFalse(session.verified)
        XCTAssertNil(session.calibratedSize)
        XCTAssertNotNil(session.problem)
        XCTAssertEqual(session.passed, [.tests, .check])
        try FileManager.default.removeItem(at: root.appendingPathComponent("invalidate"))
        session.start()
        try await wait(session) { session.live && session.current == 1 }
        let lines = try String(contentsOf: root.appendingPathComponent("calls"), encoding: .utf8).split(separator: "\n")
        XCTAssertEqual(lines.filter { $0.contains("--dry-run") }.count, 2)
        session.stop()
        try await wait(session) { !session.busy }
    }
}
