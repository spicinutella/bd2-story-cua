import Foundation
import XCTest
@testable import MAAStory

final class TraceReaderTests: XCTestCase {
    private let files = FileManager.default
    private let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    private let reader = TraceReader()

    override func tearDownWithError() throws {
        if files.fileExists(atPath: root.path) { try files.removeItem(at: root) }
    }

    private func makeRun(_ name: String = "20261211_100000", trace: String? = "") throws -> URL {
        let run = root.appendingPathComponent("runs").appendingPathComponent(name, isDirectory: true)
        try files.createDirectory(at: run, withIntermediateDirectories: true)
        try trace?.write(to: run.appendingPathComponent("trace.jsonl"), atomically: true, encoding: .utf8)
        return run
    }

    func testRunDiscoveryAndCollisions() async throws {
        let names = ["20261212_000000", "20261211_120000_100", "20261211_120000_99", "20261211_120000"]
        for name in names.reversed() { _ = try makeRun(name) }
        _ = try makeRun("regression_frames")
        _ = try makeRun("20261212_010000", trace: nil)
        let other = try makeRun("20261212_020000", trace: nil)
        try files.createSymbolicLink(at: other.appendingPathComponent("trace.jsonl"),
                                     withDestinationURL: try makeRun("other").appendingPathComponent("trace.jsonl"))
        let result = await reader.runs(in: root)
        XCTAssertEqual(result.map(\.lastPathComponent), names)
        // Reopening history must preserve the exact URL used by StorySession's run event.
        XCTAssertEqual(result, names.map { root.appendingPathComponent("runs/\($0)", isDirectory: true) })
    }

    @MainActor
    func testCollectionReportTracksSelectedHistoryAndIgnoresSymlinks() async throws {
        let history = History()
        let run = try makeRun()
        let report = run.appendingPathComponent("collection.json")
        history.begin(run)
        await history.refresh()
        XCTAssertNil(history.collectionReport)
        try Data(#"{"dry_run":true}"#.utf8).write(to: report)
        await history.refresh()
        XCTAssertEqual(history.collectionReport, report)
        let other = try makeRun("20261211_101010")
        try files.createSymbolicLink(at: other.appendingPathComponent("collection.json"), withDestinationURL: report)
        history.begin(other)
        XCTAssertNil(history.collectionReport)
        await history.refresh()
        XCTAssertNil(history.collectionReport)
        let linked = await CollectionReport.read(from: other.appendingPathComponent("collection.json"))
        XCTAssertNil(linked)
    }

    func testHuntReportSeparatesMissingChestsFromDimGates() async throws {
        let file = try makeRun().appendingPathComponent("collection.json")
        let sample = #"""
            {"dry_run":false,"scope":"chapter","step":16,"field_chests":true,"hunt_chests":true,
             "historical_warnings":{},"areas":[
               {"area":"甲区","chests":[3,3],"dim_gates":[[322,410]]},
               {"area":"乙区","chests":[1,4]},
               {"area":"丙区","guide_chests":3},
               {"area":"丁区","unconfirmed_interactions":1}
             ]}
            """#
        try Data(sample.utf8).write(to: file)
        let result = await CollectionReport.read(from: file)
        let report = try XCTUnwrap(result)
        XCTAssertEqual(report.huntChests, true)
        XCTAssertEqual(report.areas.map(\.pendingChests), [false, true, true, true])
        let summary = CollectionReport.Summary(report.areas)
        XCTAssertEqual(summary.chestCounter, "4 / 7")
        XCTAssertEqual(summary.pendingChestAreas, 3)
        XCTAssertEqual(summary.pendingGateAreas, 1)
    }

    func testHuntCountsOnlyNewActivationsAndKeepsDimGatesPending() async throws {
        let file = try makeRun().appendingPathComponent("collection.json")
        let sample = #"""
            {"dry_run":false,"scope":"all","step":31,"field_chests":true,"hunt_chests":true,
             "historical_warnings":{},"areas":[
               {"area":"甲区","chests":[3,3],"gate":"lit_on_site","lit_icons":[[240,417]],
                "map_icons":[[240,417],[350,517]]},
               {"area":"乙区","chests":[1,2],"gate":"lit_on_site","dim_gates":[[290,356]],
                "pending_reason":"攻略宝箱尚待复查，仍有灰色阵点","activated_icons":[[220,410],[220,410],[402,510]]},
               {"area":"丙区","gate":"lit_on_site","map_icons":[[241,461]],"lit_icons":[[241,461]]},
               {"area":"丁区","pending_reason":"上次巡查仍有灰色阵点","prior_activations":1},
               {"area":"戊区","gate":"unverified","previewed":true,"map_icons":[[224,511]],"activated_icons":[[],[1001,340]]}
             ]}
            """#
        try Data(sample.utf8).write(to: file)
        let result = await CollectionReport.read(from: file)
        let report = try XCTUnwrap(result)
        let summary = CollectionReport.Summary(report.areas)
        XCTAssertEqual(summary.litAreas, 4)
        XCTAssertEqual(summary.activations, 3)
        XCTAssertEqual(summary.pendingGateAreas, 2)
        XCTAssertEqual(summary.pendingChestAreas, 1)
        XCTAssertEqual(report.areas.map(\.activations), [0, 2, 0, 1, 0])
        XCTAssertEqual(report.areas.map(\.pendingGates), [false, true, false, true, false])
        XCTAssertEqual(report.areas[1].reviewNotes(in: .simplified), ["宝箱尚待复查"])
        XCTAssertEqual(report.areas[1].reviewNotes(in: .traditional), ["寶箱尚待複查"])
        XCTAssertEqual(report.areas[1].reviewNotes(in: .english), ["Chests still need checking"])
    }

    func testHuntItineraryPreservesOrderWithoutCountingPlannedStops() async throws {
        let file = try makeRun().appendingPathComponent("collection.json")
        let sample = #"""
            {"dry_run":false,"scope":"all","step":12,"field_chests":true,"hunt_chests":true,
             "historical_warnings":{},"areas":[
               {"area":"甲区","itinerary":[{"kind":"chest","point":[211,401]},{"kind":"gate","point":[311,500]},
                {"kind":"chest","point":[402,511]}]},
               {"area":"乙区","itinerary":[{"kind":"unknown"}]},
               {"area":"丙区","itinerary":[{"kind":"gate"},{"kind":"chest"},{"kind":"chest"},{"kind":"gate"},
                {"kind":"gate"},{"kind":"chest"}]},
               {"area":"丁区"}
             ]}
            """#
        try Data(sample.utf8).write(to: file)
        let result = await CollectionReport.read(from: file)
        let report = try XCTUnwrap(result)
        let first = report.areas[0]
        XCTAssertEqual(first.routePreview(in: .simplified), "宝箱 → 阵点 → 宝箱")
        XCTAssertEqual(first.routePreview(in: .traditional), "寶箱 → 陣點 → 寶箱")
        XCTAssertEqual(first.routePreview(in: .english), "Chest → Gate → Chest")
        XCTAssertNil(report.areas[1].routePreview(in: .english))
        XCTAssertEqual(report.areas[2].routePreview(in: .english), "Gate → Chest → Chest → Gate → Gate → …")
        XCTAssertNil(report.areas[3].routePreview(in: .english))
        let summary = CollectionReport.Summary(report.areas)
        XCTAssertEqual(summary.activations, 0)
        XCTAssertEqual(summary.litAreas, 0)
        XCTAssertNil(summary.chestCounter)
    }

    func testCollectionReportDistinguishesGateEvidenceAndGuideTotals() async throws {
        let file = try makeRun().appendingPathComponent("collection.json")
        let sample = #"""
            {"dry_run":false, "scope":"all", "step":16, "field_chests":true,
             "historical_warnings":{"安全区":"2026-12-01 11:23:02","卢戈森林":"2026-12-02 11:23:02"},
             "areas":[
               {"pack":1,"area":"卢戈森林","gate":"lit_on_site","chests":[1,3],"guide_chests":4,"count_increases":1},
               {"pack":1,"area":"卢戈森林深处","gate":"unverified","chests":null,"guide_chests":3,"checked":true},
               {"pack":null,"area":"城镇","gate":"unverified","chests":[4,3],"unconfirmed_interactions":2}
             ]}
            """#
        try Data(sample.utf8).write(to: file)
        let result = await CollectionReport.read(from: file)
        let report = try XCTUnwrap(result)
        XCTAssertFalse(report.dryRun)
        XCTAssertEqual(report.warningsByDate, ["卢戈森林", "安全区"])
        XCTAssertEqual(report.areas.map(\.sawLitGate), [true, false, false])
        XCTAssertEqual(report.areas.map(\.counter), ["1 / 3", nil, nil])
        XCTAssertEqual(report.areas.map(\.guideChests), [4, 3, nil])
        XCTAssertEqual(report.areas.first?.countIncreases, 1)
        XCTAssertEqual(report.areas.last?.unconfirmedInteractions, 2)
    }

    func testSurveySeparatesMapCountersFromVisitsAndUnscannedPacks() async throws {
        let file = try makeRun().appendingPathComponent("collection.json")
        let sample = #"""
            {"dry_run":false, "scope":"all", "survey":true, "field_chests":true, "step":23,
             "scanned_packs":[1,3], "current_pack":6, "physical":"塔", "historical_warnings":{},
             "areas":[
                {"pack":6,"area":"塔","visited":true,"gate":"lit_on_site","chests":[1,1],"count_increases":1},
                {"pack":1,"area":"林","visited":false,"previewed":true,"dim_gates":[[248,411]],"chests":[1,3]},
                {"pack":1,"area":"城","visited":true,"map_icons":[[266,354],[319,451]],"gate":"lit_on_site"},
                {"pack":null,"area":"山","guide_chests":6,"pending_reason":"待复查","chests":[4,1]}
             ]}
            """#
        try Data(sample.utf8).write(to: file)
        let result = await CollectionReport.read(from: file)
        let report = try XCTUnwrap(result)
        XCTAssertTrue(report.survey == true)
        XCTAssertEqual(report.physical, "塔")
        XCTAssertEqual(report.currentPack, 6)
        XCTAssertEqual(report.unscanned.count, 18)
        XCTAssertEqual(report.groups.map(\.pack), [1, 6, nil])
        XCTAssertEqual(report.areas.map(\.needsReview), [false, true, true, true])
        let totals = CollectionReport.Summary(report.areas)
        XCTAssertEqual(totals.visits, 2)
        XCTAssertEqual(totals.litAreas, 2)
        XCTAssertEqual(totals.pending, 3)
        XCTAssertEqual(totals.readings, 2)
        XCTAssertEqual(totals.chestCounter, "2 / 4")
        XCTAssertEqual(totals.gained, 1)
    }

    func testCollectionReportSimulationAndInvalidUpdate() async throws {
        let file = try makeRun().appendingPathComponent("collection.json")
        let simulation = #"{"dry_run":true,"scope":"current","field_chests":false,"step":3,"areas":[],"historical_warnings":{}}"#
        try Data(simulation.utf8).write(to: file)
        let simulated = await CollectionReport.read(from: file)
        XCTAssertEqual(simulated?.dryRun, true)
        XCTAssertEqual(simulated?.fieldChests, false)
        XCTAssertEqual(simulated?.areas.count, 0)
        try Data("{}".utf8).write(to: file, options: .atomic)
        let invalid = await CollectionReport.read(from: file)
        XCTAssertNil(invalid)
    }

    func testPartialUTF8AndMalformedLines() async throws {
        let run = try makeRun(trace: #"{"step":1,"thought":"自动寻路","action":"click","confidence":0.9}"# + "\n")
        let handle = try FileHandle(forWritingTo: run.appendingPathComponent("trace.jsonl"))
        defer { try? handle.close() }
        try handle.seekToEnd()
        let row = #"{"step":2,"thought":"打开","pause_reason":"战败","action_status":"paused","timings":{"step_sec":0.6}}"#
        let bytes = Data((row + "\n").utf8)
        let split = try XCTUnwrap(bytes.firstIndex(of: 0xe6)) + 1
        try handle.write(contentsOf: bytes[..<split])
        let initial = await reader.steps(in: run)
        XCTAssertEqual(initial.count, 1)
        XCTAssertEqual(initial.first?.reason, "自动寻路")
        XCTAssertEqual(initial.first?.confidence, 0.9)
        XCTAssertEqual(initial.first?.status, "")
        XCTAssertNil(initial.first?.seconds)

        try handle.write(contentsOf: bytes[split...])
        try handle.write(contentsOf: Data("bad json\n{\"step\":2}\n{\"step\":3,\"image\":null}".utf8))
        let result = await reader.steps(in: run)
        XCTAssertEqual(result.map(\.id), [1, 2, 3])
        let paused = try XCTUnwrap(result.first { $0.id == 2 })
        XCTAssertEqual(paused.reason, "战败")
        XCTAssertEqual(paused.status, "paused")
        XCTAssertEqual(paused.seconds, 0.6)
        try handle.write(contentsOf: Data("\n".utf8))
        let again = await reader.steps(in: run)
        XCTAssertEqual(again, result)
    }

    func testImageConfinementAndPruning() async throws {
        let run = try makeRun(trace: """
            {"step":1,"image":"/old/project/step_001.jpg"}
            {"step":2,"image":"../step_002.jpg"}
            {"step":3,"image":"step_003.jpg"}
            {"step":4,"image":"step_001.jpg"}

            """)
        let allowed = run.appendingPathComponent("step_001.jpg")
        let external = run.deletingLastPathComponent().appendingPathComponent("step_002.jpg")
        try Data().write(to: allowed)
        try Data().write(to: external)
        try files.createSymbolicLink(at: run.appendingPathComponent("step_003.jpg"), withDestinationURL: external)
        let images = await reader.steps(in: run).compactMap(\.imageURL)
        XCTAssertEqual(images, [allowed])
        try files.removeItem(at: allowed)
        let refreshed = await reader.steps(in: run)
        XCTAssertTrue(refreshed.compactMap(\.imageURL).isEmpty)
        XCTAssertEqual(refreshed.count, 4)
    }

    func testModelRolesSurviveFinalGuardrailReview() async throws {
        let run = try makeRun(trace: """
            {"step":1,"source":"fast_path","timings":{"fast_path_sec":0.1}}
            {"step":2,"source":"guardrail","timings":{"local_vlm_sec":1.5,"expert_repeat_sec":0.0}}
            {"step":3,"source":"deepseek_expert","timings":{"expert_sec":1.2}}
            {"step":4,"source":"local","timings":{"search_sec":0.7,"local_vlm_retry_sec":1.1}}
            {"step":5,"source":"deepseek_expert"}

            """)
        let rows = await reader.steps(in: run)
        XCTAssertEqual(rows.filter(\.usedExpert).map(\.id), [2, 3, 5])
        XCTAssertEqual(rows.filter(\.primaryInvolved).map(\.id), [2, 4])
        XCTAssertEqual(rows[1].sourceLabel, "安全保护")
        XCTAssertEqual(rows[1].routeLabel, "主模型 → 专家模型")
        XCTAssertTrue(rows[1].details.contains("重复点击"))
        XCTAssertEqual(rows[3].routeLabel, "请求攻略")
    }

    func testLongHistoryAndFileReplacement() async throws {
        let run = try makeRun(trace: (1...3000).map { "{\"step\":\($0),\"action\":\"wait\"}\n" }.joined())
        let history = await reader.steps(in: run)
        XCTAssertEqual(history.map(\.id), Array(1...3000))
        let file = run.appendingPathComponent("trace.jsonl")
        try Data("{\"step\":1,\"scene\":\"popup\"}\n".utf8).write(to: file, options: .atomic)
        let replaced = await reader.steps(in: run)
        XCTAssertEqual(replaced.map(\.scene), ["popup"])
        let empty = await reader.steps(in: try makeRun("20261211_111111"))
        XCTAssertTrue(empty.isEmpty)
    }
}
