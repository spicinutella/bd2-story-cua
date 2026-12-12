import SwiftUI

struct ControlsView: View {
    @Bindable var session: StorySession
    @State private var advanced = false
    @State private var addingPlayer = false
    @State private var playerName = ""

    private var indicator: Color {
        if session.problem != nil { return .red }
        if session.live && session.playback == .paused { return .orange }
        return session.busy || session.verified ? .story : .secondary
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 7) {
                Image(nsImage: NSApplication.shared.applicationIconImage)
                    .resizable().frame(width: 45, height: 45)
                VStack(alignment: .leading, spacing: 3) {
                    Text("MAA Story").font(.system(size: 21, weight: .bold, design: .rounded))
                    Text(tr("棕色尘埃 2", "棕色塵埃 2", "Brown Dust 2")).font(.callout).foregroundStyle(.secondary)
                }
                .lineLimit(1).minimumScaleFactor(0.88)
                Spacer(minLength: 2)
                languageMenu
                SettingsLink { Image(systemName: "gearshape").font(.title3) }
                    .buttonStyle(.plain).foregroundStyle(.secondary).help(tr("打开设置  ⌘,", "開啟設定  ⌘,", "Open Settings  ⌘,"))
            }
            .padding(.top, 13).padding(.bottom, 21)
            Picker(tr("设置分类", "設定分類", "Settings category"), selection: $advanced) {
                Text(tr("任务设置", "任務設定", "Gameplay")).tag(false)
                Text(tr("辅助功能", "輔助功能", "Assistance")).tag(true)
            }
            .pickerStyle(.segmented).labelsHidden().controlSize(.large)
            .padding(.bottom, 4)
            ScrollView {
                VStack(alignment: .leading, spacing: advanced ? 14 : 17) {
                    if advanced { assistance } else { gameplay }
                }
                .toggleStyle(.switch).controlSize(.small)
                .font(.body)
                .padding(.vertical, 16).padding(.horizontal, 2)
                .disabled(session.busy)
            }
            .id(advanced)
            Divider()
            Button { session.showModels = true } label: {
                HStack(spacing: 10) {
                    Image(systemName: "cpu").foregroundStyle(Color.story).font(.title3)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(tr("模型与 API", "模型與 API", "Models & API")).fontWeight(.medium)
                        Text(session.modelSummary).font(.caption).foregroundStyle(Color.story)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(session.selectedModel).font(.caption).lineLimit(1)
                            .truncationMode(.middle).foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 0)
                    Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
                }
                .contentShape(Rectangle()).padding(.vertical, 12)
            }
            .disabled(session.busy || session.project == nil)
            .buttonStyle(.plain).help(tr("选择本地模型或配置 OpenAI 兼容接口  ⇧⌘M", "選擇本機模型或設定 OpenAI 相容介面  ⇧⌘M", "Choose a local model or configure an OpenAI-compatible API  ⇧⌘M"))
            Divider()
            VStack(spacing: 12) {
                HStack {
                    Circle().fill(indicator).frame(width: 8, height: 8)
                    Text(session.status).fontWeight(.medium).lineLimit(1).minimumScaleFactor(0.9)
                    Spacer()
                    if session.live && session.playback != .stopping {
                        Button(tr("停止", "停止", "Stop"), systemImage: "stop.fill", role: .destructive) { session.stop() }
                            .foregroundStyle(.red).buttonStyle(.plain).help(tr("停止当前任务  ⌘.", "停止目前任務  ⌘.", "Stop this run  ⌘."))
                    } else if session.project != nil && !session.busy {
                        Button(tr("仅检查", "僅檢查", "Check Only")) { session.check() }.buttonStyle(.link)
                    }
                }
                if session.project == nil {
                    Button { session.chooseProject() } label: {
                        Label(tr("选择项目文件夹", "選擇專案資料夾", "Choose Project"), systemImage: "folder").frame(maxWidth: .infinity)
                    }
                } else if session.live {
                    Button { session.pauseOrResume() } label: {
                        Label(session.playback == .paused ? tr("继续任务", "繼續任務", "Resume") : tr("暂停接管", "暫停接管", "Pause"),
                              systemImage: session.playback == .paused ? "play.fill" : "pause.fill")
                            .frame(maxWidth: .infinity)
                    }
                    .disabled(!session.canPause).help(tr("切换暂停与继续  ⌃P", "切換暫停與繼續  ⌃P", "Pause or resume  ⌃P"))
                } else {
                    Button { session.start() } label: {
                        Label(startLabel, systemImage: "play.fill").frame(maxWidth: .infinity)
                    }
                    .disabled(session.busy)
                }
                Text(hint).font(.caption).foregroundStyle(.secondary)
                    .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
            }
            .fontWeight(.medium)
            .controlSize(.extraLarge).buttonStyle(.borderedProminent)
            .padding(.top, 16).padding(.bottom, 19)
        }
        .padding(.horizontal, 20)
    }

    private var startLabel: String {
        session.options.collecting ? tr("自动寻宝", "自動尋寶", "Auto Hunt")
                                   : tr("开始推图", "開始推圖", "Start Story")
    }

    private var languageMenu: some View {
        @Bindable var settings = LanguageSettings.shared
        return Menu {
            Picker("Language / 语言 / 語言", selection: $settings.language) {
                ForEach(AppLanguage.allCases, id: \.self) { item in
                    Text(item.title).tag(item)
                }
            }
            .pickerStyle(.inline)
        } label: {
            Image(systemName: "globe").font(.title3)
        }
        .menuStyle(.borderlessButton).menuIndicator(.hidden)
        .fixedSize().foregroundStyle(.secondary)
        .accessibilityLabel(tr("界面语言", "介面語言", "Interface language"))
        .help("Language / 语言 / 語言")
    }

    @ViewBuilder private var gameplay: some View {
        mode(tr("任务模式", "任務模式", "Run mode"), "map", value: $session.options.hunting,
             labels: (tr("主线推图", "主線推圖", "Story"), tr("攻略寻宝", "攻略尋寶", "Treasure hunt")))
        if let scope = session.options.collection {
            collectionSettings(scope)
        } else {
            mode(tr("剧情对话", "劇情對話", "Dialogue"), "text.bubble", value: $session.options.readStory,
                 labels: (tr("自动跳过", "自動跳過", "Skip"), tr("逐句阅读", "逐句閱讀", "Read")))
            mode(tr("遇到战斗", "遇到戰鬥", "Battles"), "gamecontroller", value: $session.options.pauseBattle,
                 labels: (tr("自动战斗", "自動戰鬥", "Auto"), tr("暂停接管", "暫停接管", "Pause")))
        }
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                section(tr("步数上限", "步數上限", "Step limit"), "flag")
                Spacer()
                Toggle(tr("不限", "不限", "Unlimited"), isOn: $session.options.unlimited).toggleStyle(.checkbox)
            }
            HStack {
                NumberInput(value: $session.options.limit, range: 1...999999, title: tr("步数", "步數", "Steps"))
                Text(tr("步", "步", session.options.limit == 1 ? "step" : "steps")).foregroundStyle(.secondary)
            }
            .disabled(session.options.unlimited)
        }
        if let size = session.calibratedSize {
            Text(tr("本次启动已校准 \(size)。切换任务或章节时沿用此校准。",
                    "本次啟動已校準 \(size)。切換任務或章節時沿用此校準。",
                    "Calibrated at \(size) for this session. Switch tasks or chapters without recalibrating."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        if !session.options.collecting {
            Divider()
            storyFeatures
        }
    }

    @ViewBuilder private func collectionSettings(_ scope: CollectionScope) -> some View {
        playerSettings
        Picker(tr("寻宝范围", "尋寶範圍", "Hunt area"), selection: $session.options.huntScope) {
            ForEach(CollectionScope.allCases, id: \.self) { target in
                Text(target.title).tag(target)
            }
        }
        .pickerStyle(.menu).controlSize(.large).frame(maxWidth: .infinity)
        if scope == .chapter {
            Picker(tr("目标章节", "目標章節", "Target chapter"), selection: $session.options.selectedChapter) {
                ForEach(1...20, id: \.self) { chapter in
                    Text(tr("第 \(chapter) 章", "第 \(chapter) 章", "Chapter \(chapter)")).tag(chapter)
                }
            }
            .pickerStyle(.menu).controlSize(.large).frame(maxWidth: .infinity)
        }
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                Button { session.start(survey: true) } label: {
                    Label(scope == .chapter ? tr("重新盘点", "重新盤點", "Rescan")
                          : tr("一键盘点", "一鍵盤點", "Scan All"), systemImage: "list.bullet.clipboard")
                        .frame(maxWidth: .infinity)
                }
                Button { session.openAtlas() } label: {
                    Label(tr("收集图鉴", "收集圖鑑", "Atlas"), systemImage: "book")
                        .frame(maxWidth: .infinity)
                }
            }
            .controlSize(.regular).disabled(session.project == nil)
            Text(scope == .chapter
                ? tr("重新盘点只更新所选章节的计数。", "重新盤點只更新所選章節的計數。", "Rescan updates counts for this chapter only.")
                : tr("一键盘点只记录已解锁章节的宝箱数。", "一鍵盤點只記錄已解鎖章節的寶箱數。", "Scan All records chest counts in unlocked chapters."))
            Text(tr("自动寻宝先查图鉴，再按攻略寻找缺失宝箱，顺路点亮传送阵。",
                    "自動尋寶先查圖鑑，再按攻略尋找缺失寶箱，順路點亮傳送陣。",
                    "Auto Hunt checks the atlas, follows guides to missing chests and activates gates along the way."))
        }
        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        huntExpert
    }

    private var playerSettings: some View {
        HStack {
            Picker(tr("玩家档案", "玩家檔案", "Player"), selection: Binding(
                get: { session.players.selected },
                set: { id in session.updatePlayers { $0.select(id) } }
            )) {
                ForEach(session.players.ids, id: \.self) { id in
                    Text(session.players.name(id)).tag(id)
                }
            }
            .pickerStyle(.menu).lineLimit(1)
            Button {
                playerName = ""
                addingPlayer = true
            } label: { Image(systemName: "plus") }
            .help(tr("新建玩家档案", "新增玩家檔案", "Create player profile"))
        }
        .controlSize(.large)
        .disabled(session.project == nil)
        .alert(tr("新建玩家档案", "新增玩家檔案", "New Player"), isPresented: $addingPlayer) {
            TextField(tr("玩家名称", "玩家名稱", "Player name"), text: $playerName)
            Button(tr("取消", "取消", "Cancel"), role: .cancel) {}
            Button(tr("创建并切换", "建立並切換", "Create and Switch")) {
                session.updatePlayers { $0.create(playerName) }
            }.disabled(!session.players.canCreate(playerName))
        } message: {
            Text(tr("输入唯一名称，最多 40 个字符。新图鉴从第 1 章开始，游戏账号需自行切换。",
                    "輸入唯一名稱，最多 40 個字元。新圖鑑從第 1 章開始，遊戲帳號需自行切換。",
                    "Choose a unique name up to 40 characters. New atlases start at chapter 1. Switch game accounts separately."))
        }
    }

    private var huntExpert: some View {
        let info = tr("现场目标难以辨认时，才向专家模型发送游戏截图，可能产生费用。专家只识别目标，不直接操作游戏。",
                      "現場目標難以辨認時，才向專家模型傳送遊戲截圖，可能產生費用。專家只辨識目標，不直接操作遊戲。",
                      "Only unclear field targets trigger a screenshot review. Charges may apply. The expert identifies targets and cannot control the game.")
        return VStack(alignment: .leading, spacing: 5) {
            feature(tr("专家模型", "專家模型", "Expert model"), "cloud", $session.options.usesExpert, info)
            if session.options.usesExpert {
                Text(session.selectedExpert).font(.caption).lineLimit(1).truncationMode(.middle).help(session.selectedExpert)
            }
            Text(info).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder private var storyFeatures: some View {
        feature(tr("宝箱识别与拾取", "寶箱辨識與拾取", "Collect chests"), "shippingbox", $session.options.fieldChests,
                tr("顺路靠近并打开可见的地图宝箱。关闭后跳过宝箱，继续推进主线。", "順路靠近並開啟看得見的地圖寶箱。關閉後會略過寶箱，繼續推進主線。", "Approach and open visible chests along the way. Turn off to stay on the main quest."))
        let canExplore = !session.options.readStory && !session.options.pauseBattle
        feature(tr("快速探索", "快速探索", "Quick exploration"), "forward.end", Binding(
            get: { canExplore && session.options.quickExplore },
            set: { session.options.quickExplore = $0 }
        ), tr("允许进入快速探索和自动进行，仍需满足剧情与战斗条件。", "允許進入快速探索和自動進行，仍需符合劇情與戰鬥條件。", "Allow Quick Exploration and Auto Proceed when dialogue and battle settings permit."))
        .disabled(!canExplore)
        if !canExplore {
            Text(tr("快速探索需要自动跳过剧情和自动战斗。", "快速探索需要自動跳過劇情和自動戰鬥。", "Quick exploration requires Skip and Auto.")).font(.caption).foregroundStyle(.secondary)
        }
        feature(tr("自动解谜", "自動解謎", "Solve puzzles"), "puzzlepiece", $session.options.autoPuzzle,
                tr("关闭后，遇到机关就暂停，等待你接管。", "關閉後，遇到機關就暫停，等待你接管。", "Turn off to pause at puzzles so you can solve them yourself."))
    }

    @ViewBuilder private var assistance: some View {
        if session.options.collecting {
            huntExpert
            VStack(alignment: .leading, spacing: 7) {
                Label(tr("本地攻略与识别已开启", "本機攻略與辨識已開啟", "Guides and OCR enabled"),
                      systemImage: "books.vertical").fontWeight(.medium)
                Text(tr("寻宝自动启用地图攻略、宝箱识别和本地 OCR。主线推图的设置保持不变。",
                        "尋寶自動啟用地圖攻略、寶箱辨識和本機 OCR。主線推圖的設定維持不變。",
                        "Hunts use local guides, chest detection and OCR. Story settings stay unchanged."))
                    .font(.callout).foregroundStyle(.secondary)
            }
            .fixedSize(horizontal: false, vertical: true)
            Text(tr("寻宝期间不联网查攻略。每一步都会截图，保留数量可在设置中调整。",
                    "尋寶期間不連網查攻略。每一步都會截圖，保留數量可在設定中調整。",
                    "Web search is off during hunts. Adjust screenshot retention in Settings."))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        } else {
            storyAssistance
        }
    }

    @ViewBuilder private var storyAssistance: some View {
        feature(tr("OCR 快速识别", "OCR 快速辨識", "Fast OCR"), "text.viewfinder", $session.options.fastPath,
                tr("优先使用本地模板和文字识别，减少模型调用。", "優先使用本機範本和文字辨識，減少模型呼叫。", "Use local templates and text recognition first to reduce model calls."))
        Picker(tr("双帧对比", "雙幀對比", "Compare frames"), selection: $session.options.frames) {
            Text(tr("自适应", "自適應", "Adaptive")).tag("adaptive")
            Text(tr("始终开启", "一律開啟", "Always")).tag("always")
            Text(tr("关闭", "關閉", "Off")).tag("off")
        }.controlSize(.regular)
        feature(tr("解谜深度思考", "解謎深度思考", "Puzzle reasoning"), "lightbulb", $session.options.puzzleThinking,
                tr("自动解谜时按需使用更长的推理时间。", "自動解謎時按需延長推理時間。", "Give the model more time to reason through difficult puzzles."))
            .disabled(!session.options.autoPuzzle)
        Divider()
        feature(tr("本地攻略库", "本機攻略庫", "Local guides"), "books.vertical", $session.options.knowledge,
                tr("根据任务标题匹配本地攻略。", "根據任務標題尋找本機攻略。", "Match local guides to the quest title."))
        feature(tr("记录新攻略", "記錄新攻略", "Save new guides"), "book.closed", $session.options.learnGuides,
                tr("将专家模型提供的机关解法写入本地攻略库。", "將專家模型提供的機關解法寫入本機攻略庫。", "Save puzzle solutions from the expert model to your local guides."))
            .disabled(!session.options.knowledge || !session.options.expert)
        feature(tr("保存等待截图", "儲存等待截圖", "Save wait frames"), "photo", $session.options.saveWait,
                tr("额外保存快速识别中纯等待步骤的截图。", "額外儲存快速辨識中純等待步驟的截圖。", "Keep screenshots when fast OCR decides to wait."))
        Divider()
        feature(tr("专家模型", "專家模型", "Expert model"), "cloud", $session.options.expert,
                tr("主模型拿不准、重复点击或画面停滞时，请专家模型看图。", "主模型不確定、重複點擊或畫面停滯時，請專家模型看圖。", "Ask the expert model to review uncertain decisions, repeated clicks or a stalled screen."))
        if session.options.expert {
            Text(session.selectedExpert).font(.caption).lineLimit(1).truncationMode(.middle).help(session.selectedExpert)
        }
        feature(tr("联网查攻略", "上網查攻略", "Web search"), "globe", Binding(
            get: { session.expertSupportsSearch && session.options.expert && session.options.webSearch },
            set: { session.options.webSearch = $0 }
        ), session.expertSupportsSearch
            ? tr("允许 DeepSeek 使用联网搜索，关闭后仅看图分析。", "允許 DeepSeek 上網搜尋，關閉後僅看圖分析。", "Allow DeepSeek to search for guides. Turn off to use screenshots and existing context only.")
            : tr("自定义兼容 API 仅支持看图。", "自訂相容 API 僅支援看圖。", "Custom APIs support image analysis only."))
            .disabled(!session.options.expert || !session.expertSupportsSearch)
        Text(session.options.expert
             ? tr("疑难画面可能发送至云端并产生 API 费用。", "疑難畫面可能傳送至雲端並產生 API 費用。", "Reviewing difficult screens may send images to the cloud and incur API charges.")
             : tr("在「模型与 API」可查看主模型与专家模型的分工。", "在「模型與 API」可查看主模型與專家模型的分工。", "See Models & API for how the primary and expert models work together."))
            .font(.caption).foregroundStyle(.secondary)
    }

    private func feature(_ name: String, _ icon: String, _ value: Binding<Bool>, _ info: String) -> some View {
        HStack {
            Label(name, systemImage: icon)
            Spacer()
            Toggle(name, isOn: value).labelsHidden()
        }.help(info)
    }

    private var hint: String {
        if session.project == nil {
            return tr("选择包含 main.py 的项目目录", "選擇包含 main.py 的專案目錄", "Choose the folder containing main.py")
        }
        if session.live {
            return session.playback == .paused
                ? tr("手动处理完成后，点击继续任务", "手動處理完成後，點選繼續任務", "Click Resume when you’re ready")
                : tr("⌃P 暂停或继续   ·   ⌘. 停止", "⌃P 暫停或繼續   ·   ⌘. 停止", "⌃P Pause or resume   ·   ⌘. Stop")
        }
        if session.verified {
            if session.options.unlimited {
                return tr("将持续操作游戏，直至手动停止或接管", "將持續操作遊戲，直到手動停止或接管",
                          "Runs until you stop or take over")
            }
            let n = session.options.maxSteps
            return tr("将操作游戏，最多运行 \(n) 步", "將操作遊戲，最多執行 \(n) 步",
                      n == 1 ? "Controls the game for one step" : "Controls the game for up to \(n) steps")
        }
        if session.calibratedSize != nil {
            return tr("检查连接后沿用本次校准", "檢查連線後沿用本次校準", "Reuses calibration after connection checks")
        }
        return tr("启动任务前自动校准一次", "啟動任務前自動校準一次", "Calibrates once before the first run")
    }

    private func section(_ name: String, _ icon: String) -> some View {
        Label(name, systemImage: icon).font(.body.weight(.medium))
    }

    private func mode(_ name: String, _ icon: String, value: Binding<Bool>, labels: (String, String)) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            section(name, icon)
            Picker(name, selection: value) {
                Text(labels.0).tag(false)
                Text(labels.1).tag(true)
            }
            .labelsHidden().pickerStyle(.segmented).controlSize(.large)
        }
    }
}

struct NumberInput: View {
    @Binding var value: Int
    let range: ClosedRange<Int>
    let title: String

    var body: some View {
        HStack(spacing: 5) {
            TextField(title, value: $value, format: .number.grouping(.never))
                .monospacedDigit().controlSize(.large)
                .onChange(of: value) { _, n in value = min(max(n, range.lowerBound), range.upperBound) }
            Stepper(tr("调整数值", "調整數值", "Adjust value"), value: $value, in: range).labelsHidden().controlSize(.regular)
        }
    }
}
