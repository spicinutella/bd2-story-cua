import SwiftUI

struct CollectionReportView: View {
    let file: URL
    let latestStep: Int?
    @Environment(\.dismiss) private var dismiss
    @State private var report: CollectionReport?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label(report?.huntChests == true ? tr("寻宝记录", "尋寶紀錄", "Hunt report")
                                                : tr("收集记录", "收集紀錄", "Collection report"), systemImage: "shippingbox")
                    .font(.title3.bold())
                Spacer()
                if let report {
                    Text(report.dryRun ? tr("模拟检查", "模擬檢查", "Dry run")
                                       : tr("实机记录", "實機紀錄", "Game run"))
                        .foregroundStyle(report.dryRun ? Color.orange : .story).fontWeight(.semibold)
                    Text(tr("第 \(report.step) 步", "第 \(report.step) 步", "Step \(report.step)"))
                        .monospacedDigit().foregroundStyle(.secondary)
                }
            }
            if let report {
                summary(report)
                records(report)
            } else if failed {
                ContentUnavailableView(tr("无法读取收集记录", "無法讀取收集紀錄", "Unable to read this report"),
                                       systemImage: "doc.questionmark")
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            HStack {
                Button(tr("在访达中显示", "在 Finder 中顯示", "Show in Finder"), systemImage: "folder") {
                    if file.isLocalFile { NSWorkspace.shared.activateFileViewerSelecting([file]) }
                }
                Spacer()
                Button(tr("关闭", "關閉", "Close")) { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(16).frame(width: 566, height: 450)
        .task(id: latestStep) {
            let snapshot = await CollectionReport.read(from: file)
            guard !Task.isCancelled else { return }
            report = snapshot
            failed = snapshot == nil
        }
    }

    @ViewBuilder private func summary(_ report: CollectionReport) -> some View {
        HStack {
            Text(CollectionScope(rawValue: report.scope)?.title ?? report.scope)
            Text("·")
            if report.huntChests == true {
                Text(tr("攻略寻宝", "攻略尋寶", "Treasure hunt"))
            } else if report.survey == true {
                Text(tr("仅盘点地图", "僅盤點地圖", "Survey only"))
            } else {
                Text(report.fieldChests ? tr("传送阵与宝箱", "傳送陣與寶箱", "Gates and chests")
                                        : tr("仅传送阵", "僅傳送陣", "Teleport gates only"))
            }
            Spacer()
            if let pack = report.currentPack ?? report.chapter {
                Text(chapterName(pack))
            }
            if let area = report.physical, !area.isEmpty {
                Text(area).lineLimit(1).truncationMode(.middle).help(area)
            }
        }
        if report.dryRun {
            Text(tr("仅模拟操作，未点击游戏。这里的观察不会改变收集进度。",
                    "僅模擬操作，未點擊遊戲。這裡的觀察不會改變收集進度。",
                    "Simulation sent no game input. These observations do not change game progress."))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        } else if !report.areas.isEmpty {
            let totals = CollectionReport.Summary(report.areas)
            HStack(spacing: 16) {
                Label(tr("实到 \(totals.visits) 区", "實到 \(totals.visits) 區", "Areas visited \(totals.visits)"),
                      systemImage: "figure.walk")
                if report.huntChests == true {
                    let count = totals.pendingChestAreas
                    Label(tr("宝箱待核实 \(count) 区", "寶箱待核實 \(count) 區", "Areas with chests to check \(count)"),
                          systemImage: "flag")
                } else {
                    Label(tr("见到亮阵 \(totals.litAreas) 区", "見到亮陣 \(totals.litAreas) 區", "Areas with lit gates \(totals.litAreas)"),
                          systemImage: "eye").foregroundStyle(Color.story)
                    Label(tr("待复查 \(totals.pending) 区", "待複查 \(totals.pending) 區", "To review \(totals.pending)"),
                          systemImage: "flag")
                }
            }
            .monospacedDigit()
            if let counter = totals.chestCounter {
                HStack {
                    Label(tr("已读 \(totals.readings) 区宝箱", "已讀 \(totals.readings) 區寶箱",
                             "Chest readings from \(totals.readings) areas"), systemImage: "shippingbox")
                    Text(counter).fontWeight(.semibold)
                    if totals.gained > 0 {
                        Text(tr("本轮新增 \(totals.gained)", "本輪新增 \(totals.gained)", "Gained this run \(totals.gained)"))
                            .foregroundStyle(Color.story)
                    }
                }.monospacedDigit()
            }
            if report.huntChests == true {
                HStack(spacing: 16) {
                    Label(tr("本轮点亮 \(totals.activations) 个阵", "本輪點亮 \(totals.activations) 個陣",
                             "Newly lit gates \(totals.activations)"), systemImage: "sparkles").foregroundStyle(Color.story)
                    Label(tr("见到亮阵 \(totals.litAreas) 区", "見到亮陣 \(totals.litAreas) 區",
                             "Lit areas \(totals.litAreas)"), systemImage: "eye")
                    Label(tr("传送阵待核实 \(totals.pendingGateAreas) 区", "傳送陣待核實 \(totals.pendingGateAreas) 區",
                             "Areas with gates to check \(totals.pendingGateAreas)"), systemImage: "flag")
                }.monospacedDigit()
            }
        }
    }

    private func chapterName(_ pack: Int?) -> String {
        guard let pack else { return tr("章节未识别", "章節未辨識", "Unknown chapter") }
        return tr("第 \(pack) 章", "第 \(pack) 章", "Chapter \(pack)")
    }

    private func chapterHeader(_ pack: Int?, rows: [CollectionReport.Area]) -> some View {
        let totals = CollectionReport.Summary(rows)
        return HStack {
            Text(chapterName(pack)).foregroundStyle(.primary)
            Spacer()
            if let counter = totals.chestCounter {
                Label(counter, systemImage: "shippingbox")
            }
            Text(tr("实到 \(totals.visits) / \(rows.count) 区", "實到 \(totals.visits) / \(rows.count) 區",
                    "Visited \(totals.visits) / \(rows.count) areas"))
        }.monospacedDigit()
    }

    private func records(_ report: CollectionReport) -> some View {
        List {
            Section(tr("本轮区域记录", "本輪區域紀錄", "Areas this run") + " · \(report.areas.count)") {
                if report.areas.isEmpty {
                    Text(tr("尚未识别到区域。", "尚未辨識到區域。", "No areas identified yet."))
                        .foregroundStyle(.secondary)
                } else if report.huntChests == true {
                    Text(tr("宝箱计数取自游戏地图。只有现场确认由灰转亮的传送阵才计入本轮点亮。路线会随实际位置调整。",
                            "寶箱計數取自遊戲地圖。只有現場確認由灰轉亮的傳送陣才計入本輪點亮。路線會隨實際位置調整。",
                            "Chest counts come from the game map. Only gates confirmed on site to have changed from dim to lit count as new. Routes adapt to your position."))
                        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                } else {
                    Text(tr("只合计地图上读到的箱数。一个区域可能有多个传送阵，灰色图标和未核实的交互仍需复查。",
                            "只合計地圖上讀到的箱數。一個區域可能有多個傳送陣，灰色圖示和未核實的互動仍需複查。",
                            "Totals use visible chest counters only. Areas can have multiple gates. Check dim icons and unverified interactions."))
                        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                if !report.unscanned.isEmpty {
                    let numbers = report.unscanned.map(String.init).joined(separator: ", ")
                    Text(tr("尚未查完的章节 · ", "尚未查完的章節 · ", "Chapters not fully scanned · ") + numbers)
                        .font(.callout).fixedSize(horizontal: false, vertical: true)
                }
            }
            ForEach(report.groups, id: \.pack) { group in
                Section {
                    ForEach(group.rows.indices, id: \.self) { index in
                        areaRow(group.rows[index], dryRun: report.dryRun)
                    }
                } header: {
                    chapterHeader(group.pack, rows: group.rows)
                }
            }
            if report.huntChests != true {
                Section(tr("历史待复查", "歷史待複查", "Past warnings to check") + " · \(report.historicalWarnings.count)") {
                    if report.historicalWarnings.isEmpty {
                        Text(tr("没有历史提示。", "沒有歷史提示。", "No past warnings.")).foregroundStyle(.secondary)
                    } else {
                        Text(tr("这些区域曾显示「没有已激活的魔法阵」。时间来自旧日志，当前状态需重新核实。",
                                "這些區域曾顯示「沒有已啟用的魔法陣」。時間來自舊日誌，目前狀態需重新核實。",
                                "Earlier logs showed no active gates in these areas. Check again for current status."))
                            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        ForEach(report.warningsByDate, id: \.self) { name in
                            LabeledContent(name, value: report.historicalWarnings[name] ?? "").monospacedDigit()
                        }
                    }
                }
            }
        }
        .textSelection(.enabled).listStyle(.inset)
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    private func areaRow(_ row: CollectionReport.Area, dryRun: Bool) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(row.area).fontWeight(.semibold)
                Text(row.locationLabel).foregroundStyle(.secondary)
                Spacer()
            }
            if let preview = row.routePreview(in: LanguageSettings.shared.language) {
                Label(tr("计划路线", "計劃路線", "Planned route") + "   " + preview,
                      systemImage: "arrow.triangle.turn.up.right.diamond")
                    .foregroundStyle(Color.story).fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 14) {
                Text(tr("地图宝箱", "地圖寶箱", "Map chests") + "  " + (row.counter ?? tr("未读到", "未讀到", "No reading")))
                if let total = row.guideChests {
                    Text(tr("攻略箱数 \(total)", "攻略箱數 \(total)", "Guide total \(total)")).foregroundStyle(.secondary)
                }
            }
            if !dryRun, let increase = row.countIncreases, increase > 0, row.counter != nil {
                Text(tr("本轮地图计数增加 \(increase)", "本輪地圖計數增加 \(increase)", "Map counter rose by \(increase) this run"))
                    .foregroundStyle(Color.story)
            }
            if !dryRun, let pending = row.unconfirmedInteractions, pending > 0 {
                Text(tr("有 \(pending) 次开箱交互尚未核实", "有 \(pending) 次開箱互動尚未核實",
                        "Unverified chest interactions · \(pending)")).foregroundStyle(.secondary)
            }
            if !dryRun, row.activations > 0 {
                Label(tr("本轮点亮 \(row.activations) 个传送阵", "本輪點亮 \(row.activations) 個傳送陣",
                         "Gates activated this run \(row.activations)"), systemImage: "sparkles")
                    .foregroundStyle(Color.story)
            } else if row.sawLitGate {
                Label(row.gateLabel, systemImage: "eye")
                    .foregroundStyle(.secondary)
            }
            if let dim = row.dimGates?.count, dim > 0 {
                Label(tr("待核实的灰色阵点 \(dim) 个", "待核實的灰色陣點 \(dim) 個",
                         "Dim gate icons to check \(dim)"), systemImage: "flag")
            } else if row.pendingGates {
                Label(tr("仍有传送阵待核实", "仍有傳送陣待核實", "Some gates still need checking"), systemImage: "flag")
            }
            ForEach(row.reviewNotes(in: LanguageSettings.shared.language), id: \.self) { reason in
                Label(reason, systemImage: "flag").fixedSize(horizontal: false, vertical: true)
            }
        }
        .font(.callout).monospacedDigit().padding(.vertical, 4)
    }
}
