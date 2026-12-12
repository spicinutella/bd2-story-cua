import SwiftUI

extension StorySession {
    func chooseProject() {
        let panel = NSOpenPanel()
        panel.title = tr("选择可信的 bd2-story-cua 项目", "選擇可信任的 bd2-story-cua 專案", "Choose a Trusted bd2-story-cua Project")
        panel.message = tr("运行时会执行该目录中的 Python 脚本及单元测试。", "執行時會使用此資料夾中的 Python 腳本及單元測試。",
                           "MAA Story will run the Python scripts and unit tests in this folder.")
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url {
            setProject(url)
            if projectError != nil { NSApp.activate(ignoringOtherApps: true) }
        }
    }
}

struct SettingsView: View {
    @Bindable var session: StorySession

    var body: some View {
        @Bindable var languageSettings = LanguageSettings.shared
        let locked = session.busy || session.showCheck || session.showModels
        Form {
            Section {
                Picker("Language / 语言 / 語言", selection: $languageSettings.language) {
                    ForEach(AppLanguage.allCases, id: \.self) { item in
                        Text(item.title).tag(item)
                    }
                }
            }
            Section(tr("运行参数", "執行參數", "Run Settings")) {
                HStack {
                    let interval = tr("点击间隔", "點擊間隔", "Click interval")
                    Text(interval)
                    Spacer()
                    Text(String(format: tr("%.1f 秒", "%.1f 秒", "%.1f s"), session.options.interval)).monospacedDigit()
                    Stepper(interval, value: $session.options.interval, in: 0.1...30, step: 0.1).labelsHidden()
                }
                LabeledContent(tr("每轮保留的截图数", "每輪保留的截圖數", "Screenshots per run")) {
                    NumberInput(value: $session.options.retention, range: 0...999999, title: tr("截图数", "截圖數", "Screenshots"))
                        .frame(width: 118)
                }
                Text(tr("设为 0 时保留所有截图。模拟检查会保留本轮的三步标注图。",
                        "設為 0 時保留所有截圖。模擬檢查會保留本輪的三步標註圖。",
                        "Set to 0 to keep every screenshot. Dry run keeps all three annotated frames."))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Button(tr("恢复默认参数", "還原預設參數", "Restore Defaults")) { session.options = RunOptions() }
            }
            .disabled(locked)
            Section(tr("项目与连接", "專案與連線", "Project & Connections")) {
                if let project = session.project {
                    LabeledContent(tr("项目", "專案", "Project"), value: project.root.lastPathComponent).help(project.root.path)
                    LabeledContent("Python", value: project.python?.path ?? tr("未找到", "找不到", "Not found"))
                        .lineLimit(2).truncationMode(.middle).help(project.python?.path ?? "")
                    LabeledContent(tr("主模型", "主模型", "Primary model"), value: session.selectedModel)
                    LabeledContent("PlayCover", value: project.playCover)
                }
                HStack {
                    Button(tr("选择项目…", "選擇專案…", "Choose Project…")) { session.chooseProject() }
                    if let project = session.project {
                        Button(tr("在访达中显示", "在 Finder 中顯示", "Show in Finder")) { NSWorkspace.shared.open(project.root) }
                    }
                }
                Text(tr("下次检查时会重新读取项目 .env 和系统环境中的连接参数。",
                        "下次檢查時會重新讀取專案 .env 和系統環境中的連線參數。",
                        "The next check reloads connection settings from the project’s .env file and the system environment."))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            .disabled(locked)
        }
        .formStyle(.grouped).frame(width: 510, height: 620).tint(.story)
    }
}
