import Foundation
import XCTest
@testable import MAAStory

final class ExpertProfileTests: XCTestCase {
    let address = "https://example.test/models/v1"
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)

    func testTwoRolesCanUseSameURLWithSeparateCredentials() throws {
        var profiles = ModelProfiles()
        profiles.source = .api
        profiles.api = ModelEndpoint(address: address, model: "small", hasKey: true)
        profiles.expert = ExpertProfile(custom: true, endpoint: ModelEndpoint(address: address, model: "large", hasKey: true))
        let env = try profiles.environment(expertEnabled: true) { source, base, expert in
            XCTAssertEqual(base, self.address)
            XCTAssertEqual(source, .api)
            return expert ? "second" : "first"
        }
        XCTAssertEqual(env["OMLX_MODEL"], "small")
        XCTAssertEqual(env["OMLX_API_KEY"], "first")
        XCTAssertEqual(env["EXPERT_PROVIDER"], "openai")
        XCTAssertEqual(env["EXPERT_MODEL"], "large")
        XCTAssertEqual(env["EXPERT_API_KEY"], "second")
        XCTAssertNil(env["DEEPSEEK_API_KEY"])
        let first = ModelKeychain(root: root, source: .api, address: address)
        let second = ModelKeychain(root: root, source: .api, address: address, isExpert: true)
        XCTAssertNotEqual(first.account, second.account)
        let noExpert = try profiles.environment(expertEnabled: false) { _, _, expert in
            XCTAssertFalse(expert)
            return "first"
        }
        XCTAssertNil(noExpert["EXPERT_API_KEY"])
        XCTAssertNil(noExpert["EXPERT_PROVIDER"])
    }

    @MainActor
    func testCustomExpertSavedIndependentlyOfPrimaryAndSwitchesBack() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let session = StorySession(root: root, defaults: defaults)
        let draft = ModelEndpoint(address: address + "/chat/completions/", model: " big-vl ")
        try session.saveModel(source: .project, draft: ModelEndpoint(), key: "", removeKey: false,
                              expert: true, secondary: ModelEdit(source: .api, draft: draft))
        let next = StorySession(root: root, defaults: defaults)
        XCTAssertEqual(next.selectedExpert, "big-vl")
        XCTAssertTrue(next.options.expert)
        XCTAssertFalse(next.expertSupportsSearch)
        XCTAssertEqual(next.profiles.source, .project)
        let env = try next.profiles.environment(expertEnabled: true) { _, _, _ in XCTFail(); return "" }
        XCTAssertNil(env["OMLX_MODEL"])
        XCTAssertEqual(env["EXPERT_BASE_URL"], address)
        XCTAssertEqual(env["EXPERT_API_KEY"], "")
        try next.saveModel(source: .project, draft: ModelEndpoint(), key: "", removeKey: false,
                           secondary: ModelEdit(source: .project, draft: .init()))
        XCTAssertEqual(next.profiles.expert?.endpoint.model, "big-vl")
        XCTAssertTrue(try next.profiles.environment(expertEnabled: true) { _, _, _ in XCTFail(); return "" }.isEmpty)
    }

    @MainActor
    func testHuntExpertSheetKeepsStoryPreferencesAcrossLaunches() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let session = StorySession(root: root, defaults: defaults)
        session.options.collection = .all
        try session.saveModel(source: .project, draft: ModelEndpoint(), key: "", removeKey: false,
                              expert: true, webSearch: false)
        XCTAssertTrue(session.options.usesExpert)
        let next = StorySession(root: root, defaults: defaults)
        XCTAssertFalse(next.options.usesExpert)
        XCTAssertTrue(next.options.webSearch)
        next.options.collection = .chapter
        XCTAssertTrue(next.options.usesExpert)
    }

    func testOldPreferencesDecodeAndSecretsStayRedacted() throws {
        let old = #"{"source":"兼容 API","local":{"address":"http://localhost/v1","model":"a","sendThinking":true,"hasKey":false},"api":{"address":"https://example.test/v1","model":"b","sendThinking":false,"hasKey":true}}"#
        let profiles = try JSONDecoder().decode(ModelProfiles.self, from: Data(old.utf8))
        XCTAssertNil(profiles.expert)
        XCTAssertEqual(profiles.active.model, "b")
        XCTAssertTrue(profiles.active.hasKey)
        let project = StoryProject(root, environment: ["EXPERT_PROVIDER": "openai", "EXPERT_API_KEY": "example-secret",
                                                       "EXPERT_MODEL": "large", "DEEPSEEK_API_KEY": "other-secret"])
        XCTAssertEqual(project.expertModel, "large")
        XCTAssertFalse(project.expertUsesDeepSeek)
        XCTAssertEqual(project.redacted("example-secret other-secret"), "•••• ••••")
    }

    @MainActor
    func testInvalidExpertDoesNotChangePrimaryOrEnableCharges() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let session = StorySession(root: root, defaults: defaults)
        let local = ModelEndpoint(address: "http://localhost:1109/v1", model: "local")
        let remote = ModelEndpoint(address: "http://remote.example.test/v1", model: "expert")
        XCTAssertThrowsError(try session.saveModel(source: .local, draft: local, key: "", removeKey: false,
                              expert: true, secondary: ModelEdit(source: .api, draft: remote)))
        XCTAssertEqual(session.profiles, ModelProfiles())
        XCTAssertFalse(session.options.expert)
        XCTAssertNoThrow(try local.normalized(for: .api, isExpert: true))
    }
}
