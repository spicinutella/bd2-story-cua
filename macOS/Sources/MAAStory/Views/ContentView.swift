import SwiftUI

extension Color {
    static let story = Color(nsColor: NSColor(name: nil) { appearance in
        if appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua {
            return NSColor(srgbRed: 0.24, green: 0.81, blue: 0.75, alpha: 1)
        }
        return NSColor(srgbRed: 0.01, green: 0.46, blue: 0.44, alpha: 1)
    })
}

struct ContentView: View {
    @Bindable var session: StorySession

    var body: some View {
        HStack(spacing: 0) {
            ControlsView(session: session)
                .frame(width: 267)
                .background(.regularMaterial, ignoresSafeAreaEdges: .all)
            Divider().ignoresSafeArea()
            VStack(spacing: 14) {
                MonitorHeader(session: session)
                if session.playback == .paused && session.live {
                    Label(session.pauseReason, systemImage: "hand.raised.fill")
                        .foregroundStyle(.primary).lineLimit(3).help(session.pauseReason)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10).background(.orange.opacity(0.14), in: RoundedRectangle(cornerRadius: 9))
                }
                FrameView(history: session.history, busy: session.busy)
                    .frame(minHeight: 230, maxHeight: .infinity)
                ActivityView(session: session)
                    .frame(minHeight: 185, idealHeight: 236, maxHeight: 305)
            }
            .padding(.horizontal, 23)
            .padding(.top, 12)
            .padding(.bottom, 18)
        }
        .frame(minWidth: 920, minHeight: 630)
        .tint(.story)
        .task {
            if let root = session.project?.root {
                UserDefaults.standard.set(root, forKey: "storyRoot")
                await session.history.load(root)
            }
        }
        .sheet(isPresented: $session.showModels) { ModelSettingsView(session: session) }
        .sheet(isPresented: $session.showCheck) {
            PreflightView(session: session).interactiveDismissDisabled(session.busy)
        }
        .alert(tr("无法打开项目", "無法開啟專案", "Can’t Open Project"), isPresented: Binding(get: { session.projectError != nil },
                                                   set: { if !$0 { session.projectError = nil } })) {
            Button(tr("好", "好", "OK")) { session.projectError = nil }
        } message: { Text(session.projectError?.text ?? "") }
        .alert(tr("收集图鉴", "收集圖鑑", "Treasure Atlas"), isPresented: Binding(
            get: { session.atlasError != nil }, set: { if !$0 { session.atlasError = nil } }
        )) {
            Button(tr("好", "好", "OK")) { session.atlasError = nil }
        } message: { Text(session.atlasError?.text ?? "") }
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.willCloseNotification)) { event in
            guard let window = event.object as? NSWindow, window.title == "MAA Story" else { return }
            session.stop()
        }
    }
}

struct MonitorHeader: View {
    let session: StorySession
    private var history: History { session.history }

    private var title: String {
        if session.live, let scope = session.options.collection {
            if session.surveying {
                return scope == .chapter
                    ? tr("重新盘点", "重新盤點", "Rescan") + " · " + String(session.options.selectedChapter)
                    : tr("一键盘点", "一鍵盤點", "Survey all chapters")
            }
            return tr("攻略寻宝", "攻略尋寶", "Treasure hunt") + " · " + scope.title
        }
        if session.live { return tr("推图监控", "推圖監控", "Live Run") }
        if session.stage == .calibration { return tr("模拟检查", "模擬檢查", "Dry run") }
        return tr("历史回放", "歷史回放", "Run History")
    }

    private var progress: String {
        let count = session.budget > 0 ? "\(session.current) / \(session.budget)" : "\(session.current)"
        return tr("\(count) 步", "\(count) 步", "Step \(count)")
    }

    var body: some View {
        HStack(spacing: 12) {
            Text(title)
                .font(.system(size: 21, weight: .semibold))
            if session.live {
                Text(progress)
                    .monospacedDigit().foregroundStyle(.secondary)
            }
            Spacer()
            if session.options.collecting, let project = session.project,
               FileManager.default.isReadableFile(atPath: session.players.url(in: project.root).path) {
                Button { session.openAtlas() } label: {
                    Label(tr("收集图鉴", "收集圖鑑", "Atlas"), systemImage: "book")
                }
                .help(session.players.name(session.players.selected))
            }
            if !session.busy && !history.runs.isEmpty {
                Menu {
                    ForEach(history.runs, id: \.self) { item in
                        Button { history.select(item) } label: {
                            if history.directory == item { Label(item.runDate, systemImage: "checkmark") }
                            else { Text(item.runDate) }
                        }
                    }
                } label: {
                    Label(history.directory?.runDate ?? tr("选择记录", "選擇記錄", "Choose a Run"), systemImage: "clock.arrow.circlepath")
                }
                .fixedSize()
                Button {
                    Task { await history.load(session.project?.root) }
                } label: { Image(systemName: "arrow.clockwise") }
                .help(tr("刷新运行记录", "重新整理執行記錄", "Refresh run history"))
            }
            Button {
                if let url = history.directory { NSWorkspace.shared.open(url) }
            } label: { Image(systemName: "folder") }
            .disabled(history.directory == nil).help(tr("在访达中打开本轮记录", "在 Finder 中開啟本輪記錄", "Open this run in Finder"))
        }
        .controlSize(.large)
    }
}

extension URL {
    var runDate: String {
        let parts = lastPathComponent.split(separator: "_")
        guard parts.count >= 2 else { return lastPathComponent }
        let d = parts[0], t = parts[1]
        let year = d.prefix(4), month = d.dropFirst(4).prefix(2), day = d.suffix(2)
        let date = tr("\(year)年\(month)月\(day)日", "\(year)年\(month)月\(day)日", "\(year)-\(month)-\(day)")
        return "\(date)  \(t.prefix(2)):\(t.dropFirst(2).prefix(2)):\(t.suffix(2))" +
            (parts.count > 2 ? " · \(parts[2])" : "")
    }
}
