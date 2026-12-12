import SwiftUI

@main @MainActor
struct MAAStoryApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var session = StorySession()

    var body: some Scene {
        Window("MAA Story", id: "story") {
            ContentView(session: session)
                .environment(\.locale, LanguageSettings.shared.language.locale)
                .onAppear { delegate.session = session }
        }
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentMinSize)
        .defaultSize(width: 1090, height: 764)
        .commands {
            CommandMenu(tr("任务", "任務", "Run")) {
                Button(tr("模型与 API…", "模型與 API…", "Models & API…")) { session.showModels = true }
                    .keyboardShortcut("m", modifiers: [.command, .shift])
                    .disabled(session.busy || session.project == nil || session.showCheck)
                Button(tr("仅检查", "僅檢查", "Check Only")) { session.check() }
                    .keyboardShortcut("k", modifiers: [.command, .shift])
                    .disabled(session.busy || session.project == nil || session.showCheck || session.showModels)
                Divider()
                Button(session.playback == .paused ? tr("继续任务", "繼續任務", "Resume") : tr("暂停接管", "暫停接管", "Pause")) { session.pauseOrResume() }
                    .keyboardShortcut("p", modifiers: .control)
                    .disabled(!session.canPause)
                Button(tr("停止", "停止", "Stop")) { session.stop() }
                    .keyboardShortcut(".", modifiers: .command)
                    .disabled(!session.busy)
            }
        }
        Settings {
            SettingsView(session: session)
                .environment(\.locale, LanguageSettings.shared.language.locale)
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var session: StorySession?

    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationWillTerminate(_ notification: Notification) {
        session?.stop()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
