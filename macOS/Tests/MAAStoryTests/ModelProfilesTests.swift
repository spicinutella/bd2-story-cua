import Foundation
import XCTest
@testable import MAAStory

final class ModelProfilesTests: XCTestCase {
    @MainActor
    func testExpertCanBePairedWithoutReplacingPrimary() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(suite, isDirectory: true)
        let session = StorySession(root: root, defaults: defaults)
        let local = ModelEndpoint(address: "http://localhost:1109/v1", model: "demo-vl")
        try session.saveModel(source: .local, draft: local, key: "", removeKey: false, expert: true, webSearch: false)
        let saved = StorySession(root: root, defaults: defaults)
        XCTAssertTrue(saved.primaryIsLocal)
        XCTAssertEqual(saved.selectedModel, "demo-vl")
        XCTAssertFalse(saved.options.arguments(for: .live).contains("--no-expert"))
        XCTAssertTrue(saved.options.arguments(for: .live).contains("--no-web-search"))
        XCTAssertThrowsError(try saved.saveModel(source: .api, draft: ModelEndpoint(), key: "", removeKey: false, expert: false))
        XCTAssertTrue(saved.options.expert)
        XCTAssertEqual(saved.profiles.source, .local)
    }

    func testKeylessServerClearsProjectCredentialsAndNormalizesAddress() throws {
        let selection = ModelEndpoint(address: "https://example.test/api/v1/chat/completions", model: " demo ")
        let model = try selection.normalized(for: .api)
        let env = model.environment(key: "")
        XCTAssertEqual(env["OMLX_BASE_URL"], "https://example.test/api/v1")
        XCTAssertEqual(env["OMLX_MODEL"], "demo")
        XCTAssertEqual(env["OMLX_API_KEY"], "")
        XCTAssertEqual(env["OMLX_SEND_THINKING_KWARG"], "false")
        XCTAssertThrowsError(try selection.normalized(for: .local))
        XCTAssertThrowsError(try ModelEndpoint(address: "http://localhost").normalized(for: .local))
    }

    @MainActor
    func testProfilesStaySeparateAndPersistPerProject() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(suite, isDirectory: true)
        let session = StorySession(root: root, defaults: defaults)
        let local = ModelEndpoint(address: "http://localhost:1109/v1", model: "local-model", sendThinking: true)
        let remote = ModelEndpoint(address: "https://example.test/v1", model: "remote-model")
        try session.saveModel(source: .local, draft: local, key: "", removeKey: false)
        try session.saveModel(source: .api, draft: remote, key: "", removeKey: false)
        session.options.fieldChests = false
        let saved = StorySession(root: root, defaults: defaults)
        XCTAssertEqual(saved.selectedModel, remote.model)
        XCTAssertEqual(saved.profiles.local, local)
        XCTAssertFalse(saved.options.fieldChests)
        XCTAssertEqual(StorySession(root: root.appendingPathComponent("other"), defaults: defaults).profiles.source, .project)
        try saved.saveModel(source: .project, draft: local, key: "", removeKey: false)
        XCTAssertEqual(saved.profiles.source, .project)
        XCTAssertEqual(saved.profiles.api, remote)
    }
}
