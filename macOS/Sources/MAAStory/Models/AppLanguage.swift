import Foundation
import Observation

enum AppLanguage: String, CaseIterable {
    case simplified = "zh-Hans"
    case traditional = "zh-Hant"
    case english = "en"

    // These autonyms stay readable even after an accidental language change.
    var title: String { choose("简体中文", "繁體中文", "English") }
    var locale: Locale { Locale(identifier: rawValue) }

    func choose(_ simplified: String, _ traditional: String, _ english: String) -> String {
        switch self {
        case .simplified: return simplified
        case .traditional: return traditional
        case .english: return english
        }
    }
}

/// Observed independently of automation settings. Switching language does not
/// change the game locale, the command line, calibration or a running child process.
@Observable
final class LanguageSettings {
    static let shared = LanguageSettings()
    private let defaults: UserDefaults
    private static let key = "interfaceLanguage"
    var language: AppLanguage {
        didSet {
            if oldValue != language { defaults.set(language.rawValue, forKey: Self.key) }
        }
    }

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        language = defaults.string(forKey: Self.key).flatMap(AppLanguage.init(rawValue:)) ?? .simplified
    }
}

func tr(_ simplified: String, _ traditional: String, _ english: String) -> String {
    LanguageSettings.shared.language.choose(simplified, traditional, english)
}

/// Keep app-authored errors translatable while they are on screen.
/// System errors and messages from the game remain verbatim.
struct InterfaceError: LocalizedError {
    private let simplified: String
    private let traditional: String
    private let english: String

    init(_ simplified: String, _ traditional: String, _ english: String) {
        self.simplified = simplified
        self.traditional = traditional
        self.english = english
    }

    init(verbatim text: String) { self.init(text, text, text) }

    init(_ error: Error) {
        self = error as? InterfaceError ?? InterfaceError(verbatim: error.localizedDescription)
    }

    var text: String { tr(simplified, traditional, english) }
    var errorDescription: String? { text }
}
