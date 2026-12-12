import SwiftUI

struct FrameView: View {
    let history: History
    let busy: Bool

    var body: some View {
        let frame = history.latestImage
        ZStack {
            Color(nsColor: .textBackgroundColor)
            if let url = frame?.imageURL, let step = frame {
                Rectangle().fill(Color(red: 0.055, green: 0.075, blue: 0.09))
                Screenshot(url: url)
                VStack {
                    Spacer()
                    HStack(spacing: 8) {
                        Text(step.stepTitle).bold()
                        Text(step.time).monospacedDigit()
                        if history.selection == nil && step.id != history.steps.last?.id {
                            Text(tr("最近截图", "最近截圖", "Latest screenshot"))
                        }
                        Spacer()
                        if let status = step.statusLabel { Text(status) }
                        Button { NSWorkspace.shared.open(url) } label: {
                            Image(systemName: "arrow.up.left.and.arrow.down.right")
                                .padding(5).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .help(tr("用预览打开原图", "用「預覽程式」打開原圖", "Open original in Preview"))
                    }
                    .foregroundStyle(.white).font(.callout)
                    .padding(.horizontal, 15).padding(.bottom, 8).padding(.top, 26)
                    .background(LinearGradient(colors: [.clear, .black.opacity(0.8)],
                                               startPoint: .top, endPoint: .bottom))
                }
            } else {
                VStack(spacing: 12) {
                    Image(systemName: history.steps.isEmpty ? "viewfinder" : "photo")
                        .font(.system(size: 38, weight: .light)).foregroundStyle(Color.story)
                    Text(emptyTitle)
                        .font(.title3.weight(.medium))
                    Text(history.steps.isEmpty
                         ? tr("模拟检查和运行时，标注画面会显示在这里。", "模擬檢查和執行時，標註畫面會顯示在這裡。",
                              "Annotated screenshots appear here during the dry run and live runs.")
                         : tr("等待步骤可能不截图，旧图会按保留数量自动清理。", "等待步驟可能不截圖，舊圖會按保留數量自動清理。",
                              "Wait steps may skip screenshots. Older images are removed according to your retention limit."))
                        .font(.callout).foregroundStyle(.secondary)
                        .multilineTextAlignment(.center).padding(.horizontal, 20)
                }
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 13, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 13, style: .continuous).stroke(.primary.opacity(0.09)))
    }

    private var emptyTitle: String {
        if !history.steps.isEmpty {
            return tr("这一步没有保留截图", "這一步沒有保留截圖", "No screenshot for this step")
        }
        return busy ? tr("等待游戏画面", "等待遊戲畫面", "Waiting for the game screen")
                    : tr("还没有运行记录", "還沒有執行記錄", "No runs yet")
    }
}

struct Screenshot: View {
    let url: URL
    @State private var loaded: URL?
    @State private var image: NSImage?

    var body: some View {
        ZStack {
            if loaded != url { ProgressView().controlSize(.small) }
            else if let image { Image(nsImage: image).resizable().scaledToFit() }
            else { Text(tr("截图已失效", "截圖已失效", "Screenshot unavailable")).foregroundStyle(.secondary) }
        }
        .task(id: url) {
            let file = url
            let data = await Task.detached { try? Data(contentsOf: file) }.value
            guard !Task.isCancelled else { return }
            image = data.flatMap(NSImage.init(data:))
            loaded = file
        }
    }
}

extension StoryStep {
    var time: String { String(timestamp.dropFirst(11).prefix(8)) }
    var stepTitle: String { tr("第 \(id) 步", "第 \(id) 步", "Step \(id)") }
    var statusLabel: String? {
        switch status {
        case "simulated": tr("模拟", "模擬", "Simulated")
        case "paused": tr("暂停接管", "暫停接管", "Paused for takeover")
        case "failed": tr("操作失败", "操作失敗", "Action failed")
        case "interrupted": tr("已中止", "已中止", "Interrupted")
        case "completed": tr("已执行", "已執行", "Executed")
        default: nil
        }
    }
    var actionLabel: String {
        switch action {
        case "click": tr("点击", "點擊", "Click")
        case "long_press": tr("长按", "長按", "Long press")
        case "swipe": tr("滑动", "滑動", "Swipe")
        case "wait": tr("等待", "等待", "Wait")
        case "pause_for_human": tr("暂停", "暫停", "Pause")
        case "web_search": tr("搜索", "搜尋", "Search")
        case "ask_expert": tr("求助", "求助", "Get help")
        default: action
        }
    }
    var icon: String {
        ["click": "hand.tap", "long_press": "hand.point.up", "swipe": "hand.draw",
         "wait": "clock", "pause_for_human": "pause.circle.fill",
         "web_search": "magnifyingglass", "ask_expert": "cloud"][action] ?? "circle"
    }
    var tint: Color {
        if status == "failed" || status == "interrupted" { return .red }
        if action == "pause_for_human" { return .orange }
        return action == "wait" ? .secondary : .story
    }
    var details: String {
        var lines = ["\(stepTitle) · \(actionLabel) · \(sourceLabel)", reason]
        if let expertReason { lines.append(expertReason.title) }
        if requestedSearch { lines.append(tr("请求联网查攻略", "請求上網搜尋攻略", "Requested an online guide search")) }
        if let x, let y { lines.append(tr("目标", "目標", "Target") + String(format: " (%.0f, %.0f)", x, y)) }
        if let confidence, confidence > 0 {
            let percent = confidence.formatted(.percent.precision(.fractionLength(0)).locale(LanguageSettings.shared.language.locale))
            lines.append(tr("置信度 \(percent)", "信心水平 \(percent)", "Confidence \(percent)"))
        }
        if let statusLabel { lines.append(statusLabel) }
        return lines.joined(separator: "\n")
    }
}
