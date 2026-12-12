import SwiftUI

struct ActivityView: View {
    @Bindable var session: StorySession
    private var history: History { session.history }
    @State private var showDistribution = false
    @State private var showCollection = false

    var body: some View {
        VStack(spacing: 9) {
            HStack(spacing: 12) {
                Picker(tr("记录", "記錄", "Activity"), selection: $session.showLog) {
                    Text(tr("步骤记录", "步驟記錄", "Steps")).tag(false)
                    Text(tr("控制台", "控制台", "Console")).tag(true)
                }.labelsHidden().pickerStyle(.segmented).frame(width: 172)
                Spacer()
                if session.showLog {
                    Button(tr("复制日志", "複製日誌", "Copy log"), systemImage: "doc.on.doc") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(session.log.joined(separator: "\n"), forType: .string)
                    }.disabled(session.log.isEmpty)
                } else {
                    if let report = history.collectionReport {
                        Button(tr("寻宝记录", "尋寶紀錄", "Hunt report"), systemImage: "doc.text.magnifyingglass") {
                            showCollection = true
                        }
                        .buttonStyle(.link)
                        .help(tr("查看各区宝箱计数、亮阵和待核实的阵点", "查看各區寶箱計數、亮陣和待核實的陣點",
                                 "Review chest counts, lit gates and gates awaiting verification"))
                        .popover(isPresented: $showCollection) {
                            CollectionReportView(file: report, latestStep: history.steps.last?.id).id(report)
                        }
                    } else if !history.steps.isEmpty {
                        let count = history.steps.filter(\.usedExpert).count
                        let total = history.steps.count
                        Button {
                            showDistribution = true
                        } label: {
                            Label(tr("专家模型参与 \(count) / \(total) 步", "專家模型參與 \(count) / \(total) 步",
                                     "Expert model · \(count) / \(stepCount(total))"),
                                  systemImage: "chart.bar")
                                .monospacedDigit().lineLimit(1).minimumScaleFactor(0.85)
                        }
                        .buttonStyle(.link)
                        .help(tr("查看本轮模型分工", "查看本次模型分工", "View model usage for this run"))
                        .popover(isPresented: $showDistribution) { RouteSummary(steps: history.steps) }
                    }
                    if history.selection != nil {
                        Button(tr("回到最新", "回到最新", "Latest step"), systemImage: "arrow.up.to.line") {
                            history.selection = nil
                        }
                    }
                }
            }
            Group {
                if session.showLog {
                    LogView(lines: session.log)
                } else if history.steps.isEmpty {
                    Text(tr("尚无步骤", "尚無步驟", "No steps yet")).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    StepList(history: history)
                }
            }
            .background(Color(nsColor: .textBackgroundColor).opacity(0.65))
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(.primary.opacity(0.09)))
        }
    }
}

private struct StepList: View {
    @Bindable var history: History

    var body: some View {
        let english = LanguageSettings.shared.language == .english
        ScrollViewReader { proxy in
            List(selection: $history.selection) {
                ForEach(history.steps.reversed()) { step in
                    HStack(spacing: english ? 8 : 10) {
                        Text("#\(String(step.id))").font(.system(.callout, design: .monospaced))
                            .foregroundStyle(.secondary).frame(width: 52, alignment: .leading)
                        Image(systemName: step.icon).foregroundStyle(step.tint).frame(width: 16)
                        Text(step.actionLabel).fontWeight(.medium).minimumScaleFactor(0.85)
                            .frame(width: english ? 70 : 34, alignment: .leading)
                        Text(step.reason.isEmpty ? step.scene : step.reason)
                        Spacer(minLength: 4)
                        if step.imageURL != nil {
                            Image(systemName: "photo").foregroundStyle(.tertiary)
                                .accessibilityLabel(tr("有截图", "有截圖", "Screenshot available"))
                        }
                        Text(step.routeLabel).foregroundStyle(step.usedExpert ? Color.story : .secondary)
                            .font(.callout).minimumScaleFactor(0.85)
                            .frame(width: english ? 169 : 114, alignment: .leading)
                        Text(step.seconds.map { String(format: "%.2f s", $0) } ?? "—")
                            .monospacedDigit().foregroundStyle(.secondary).frame(width: 60, alignment: .trailing)
                    }
                    .lineLimit(1).padding(.vertical, 5)
                    .contentShape(Rectangle()).help(step.details)
                    .tag(step.id)
                    .contextMenu {
                        Button(tr("复制步骤详情", "複製步驟詳情", "Copy step details")) {
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(step.details, forType: .string)
                        }
                        if let image = step.imageURL {
                            Button(tr("打开标注原图", "打開標註原圖", "Open annotated screenshot")) {
                                NSWorkspace.shared.open(image)
                            }
                        }
                    }
                }
            }
            .id(history.directory)
            .listStyle(.plain).scrollContentBackground(.hidden)
            .onChange(of: history.selection) { _, selection in
                if selection == nil, let last = history.steps.last { proxy.scrollTo(last.id, anchor: .top) }
            }
            .onChange(of: history.steps.last?.id) { _, last in
                if let last, history.selection == nil { proxy.scrollTo(last, anchor: .top) }
            }
        }
    }
}

struct LogView: View {
    let lines: [String]

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading) {
                    Text(lines.isEmpty
                         ? tr("本次打开后产生的运行日志会显示在这里。", "本次開啟後產生的執行日誌會顯示在這裡。",
                              "Logs from this session will appear here.")
                         : lines.joined(separator: "\n"))
                        .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Color.clear.frame(height: 1).id("end")
                }
                .padding(12)
            }
            .onChange(of: lines.count, initial: true) { _, _ in proxy.scrollTo("end") }
        }
    }
}

private func stepCount(_ n: Int) -> String {
    tr("\(n) 步", "\(n) 步", n == 1 ? "1 step" : "\(n) steps")
}

private struct RouteSummary: View {
    let steps: [StoryStep]

    var body: some View {
        let experts = steps.filter(\.usedExpert)
        let both = experts.filter(\.primaryInvolved).count
        let fast = steps.filter { $0.source == "fast_path" }.count
        let primary = steps.filter(\.primaryInvolved).count
        VStack(alignment: .leading, spacing: 10) {
            Text(tr("本轮模型分工", "本次模型分工", "Model usage for this run")).font(.headline)
            LabeledContent(tr("快速识别给出最终动作", "快速識別決定最終動作", "Fast recognition chose the action"),
                           value: stepCount(fast))
            LabeledContent(tr("主模型参与", "主模型參與", "Primary model"), value: stepCount(primary))
            LabeledContent(tr("专家模型参与", "專家模型參與", "Expert model"), value: stepCount(experts.count))
            Divider()
            Text(tr("其中 \(both) 步由两个模型共同判断。每步只统计一次专家模型参与，包含安全检查拦下的建议。",
                    "其中 \(both) 步由兩個模型共同判斷。每步只統計一次專家模型參與，包括安全檢查攔下的建議。",
                    "Both models reviewed \(stepCount(both)). Each step counts once for the expert model, even if a safety check blocked its suggestion."))
                .foregroundStyle(.secondary)
            Text(tr("统计依据是本轮步骤记录，不能用来计算 API 账单。",
                    "統計依據是本次步驟記錄，不能用來計算 API 帳單。",
                    "These counts come from the step log and do not measure API charges."))
                .font(.callout).foregroundStyle(.secondary)
        }
        .monospacedDigit().padding(16).frame(width: LanguageSettings.shared.language == .english ? 354 : 310)
        .fixedSize(horizontal: false, vertical: true)
    }
}
