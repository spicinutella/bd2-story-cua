import Foundation
import Observation
import XCTest
@testable import MAAStory

final class AppLanguageTests: XCTestCase {
    func testMenuContainsAllThreeAutonymsAndRetainsSelection() throws {
        XCTAssertEqual(AppLanguage.allCases.map(\.title), ["简体中文", "繁體中文", "English"])
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let settings = LanguageSettings(defaults: defaults)
        XCTAssertEqual(settings.language, .simplified)
        for language in [AppLanguage.traditional, .english, .simplified] {
            settings.language = language
            XCTAssertEqual(LanguageSettings(defaults: defaults).language, language)
        }
    }

    func testSelectionNotifiesViewsWithoutChangingRunOptions() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let data = try JSONEncoder().encode(RunOptions())
        defaults.set(data, forKey: "runOptions")
        let settings = LanguageSettings(defaults: defaults)
        let changed = expectation(description: "Language changed")
        withObservationTracking {
            _ = settings.language.locale
        } onChange: {
            changed.fulfill()
        }
        settings.language = .english
        wait(for: [changed], timeout: 1)
        XCTAssertEqual(defaults.data(forKey: "runOptions"), data)
    }

    func testLocaleNeverChangesStoredProfileOrKeychainIdentity() throws {
        let original = LanguageSettings.shared.language
        defer { LanguageSettings.shared.language = original }
        let url = "https://example.test/v1"
        let keychain = ModelKeychain(root: FileManager.default.temporaryDirectory, source: .api, address: url)
        let account = keychain.account
        let row = try JSONDecoder().decode(TraceLine.self, from: Data(#"{"step":1,"source":"deepseek_expert","thought":"original"}"#.utf8))
            .storyStep(in: FileManager.default.temporaryDirectory)
        for (language, label) in [(AppLanguage.traditional, "專家模型"), (.english, "Expert model"), (.simplified, "专家模型")] {
            LanguageSettings.shared.language = language
            XCTAssertEqual(row.routeLabel, label)
            XCTAssertEqual(row.reason, "original")
            XCTAssertEqual(keychain.account, account)
            XCTAssertEqual(ModelSource.api.rawValue, "兼容 API")
        }
    }

    func testExistingModelErrorUpdatesWithoutRepeatingRequest() throws {
        let settings = LanguageSettings.shared
        let original = settings.language
        defer { settings.language = original }
        settings.language = .simplified
        XCTAssertThrowsError(try ModelCatalog.parse(Data("private body".utf8), status: 401)) { error in
            let message = InterfaceError(error)
            XCTAssertTrue(message.text.hasPrefix("认证失败"))
            settings.language = .traditional
            XCTAssertTrue(message.text.hasPrefix("驗證失敗"))
            settings.language = .english
            XCTAssertTrue(message.text.hasPrefix("Authentication failed"))
            XCTAssertFalse(message.text.contains("private body"))
        }
    }
}
