import SwiftUI

struct ModelSettingsView: View {
    let session: StorySession
    @State private var primary: ModelEdit
    @State private var secondary: ModelEdit
    @State private var expert: Bool
    @State private var webSearch: Bool
    @State private var editingExpert = false
    @State private var showRules = false
    @State private var loading = false
    @State private var error: InterfaceError?

    init(session: StorySession) {
        self.session = session
        let profiles = session.profiles
        let custom = profiles.expert ?? ExpertProfile()
        _primary = State(initialValue: ModelEdit(source: profiles.source, draft: profiles.active))
        _secondary = State(initialValue: ModelEdit(source: custom.custom ? .api : .project, draft: custom.endpoint))
        _expert = State(initialValue: session.options.usesExpert)
        _webSearch = State(initialValue: session.options.webSearch)
    }

    private var supportsSearch: Bool {
        secondary.source == .project && session.project?.expertUsesDeepSeek == true
    }
    private var primaryName: String {
        primary.source == .project ? session.project?.model ?? "" : primary.draft.model
    }
    private var expertName: String {
        secondary.source == .project ? session.project?.expertModel ?? "" : secondary.draft.model
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label(tr("模型与 API", "模型與 API", "Models & API"), systemImage: "cpu").font(.title2.bold())
                Spacer()
                if !session.options.collecting {
                    Button(tr("如何分工？", "如何分工？", "How it works"), systemImage: "questionmark.circle") { showRules.toggle() }
                        .buttonStyle(.link)
                        .popover(isPresented: $showRules) { ModelGuide() }
                }
            }
            HStack(spacing: 12) {
                roleButton(false, title: tr("主模型", "主模型", "Primary model"), name: primaryName, icon: "cpu")
                roleButton(true, title: tr("专家模型", "專家模型", "Expert model"), name: expertName, icon: "sparkle.magnifyingglass")
            }.disabled(loading)
            Group {
                if editingExpert { expertSettings } else { primarySettings }
            }.disabled(loading)
            if let error {
                Label(error.text, systemImage: "exclamationmark.circle").foregroundStyle(.red)
                    .lineLimit(3).textSelection(.enabled)
            }
            Divider()
            HStack {
                if loading { ProgressView().controlSize(.small) }
                Spacer()
                Button(tr("取消", "取消", "Cancel")) { session.showModels = false }.keyboardShortcut(.cancelAction)
                Button(tr("保存并使用", "儲存並使用", "Save & Apply")) { save() }
                    .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction).disabled(loading)
            }
        }
        .padding(22).frame(width: 620).tint(.story)
    }

    private func roleButton(_ isExpert: Bool, title: String, name: String, icon: String) -> some View {
        let selected = isExpert == editingExpert
        return Button {
            editingExpert = isExpert
            error = nil
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Label(title, systemImage: icon).font(.headline)
                    Spacer()
                    if isExpert {
                        Text(expert ? tr("已开启", "已開啟", "On") : tr("已关闭", "已關閉", "Off")).font(.caption)
                            .foregroundStyle(expert ? Color.story : .secondary)
                    }
                }
                Text(name.isEmpty ? tr("待填写模型 ID", "待填寫模型 ID", "No model selected") : name)
                    .font(.callout).lineLimit(1).truncationMode(.middle).foregroundStyle(.secondary)
            }
            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(selected ? Color.story.opacity(0.08) : Color.primary.opacity(0.035),
                        in: RoundedRectangle(cornerRadius: 11))
            .overlay(RoundedRectangle(cornerRadius: 11).stroke(selected ? Color.story : Color.secondary.opacity(0.16)))
            .contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }

    @ViewBuilder private var primarySettings: some View {
        if session.options.collecting {
            Text(tr("本地 OCR 和模板负责定位地图按钮。主模型辨认现场目标，拿不准时可请专家模型复核。",
                    "本機 OCR 和範本負責定位地圖按鈕。主模型辨識現場目標，無法確定時可請專家模型複核。",
                    "Local OCR and templates locate map controls. The primary model identifies field targets and can ask the expert to review unclear ones."))
                .foregroundStyle(.secondary)
        } else {
            Text(session.options.fastPath
             ? tr("常见操作先由本地 OCR 和模板识别，其余画面通常由主模型判断。", "常見操作先由本機 OCR 和範本識別，其餘畫面通常由主模型判斷。", "Local OCR and templates handle common actions first. The primary model handles the rest.")
             : tr("快速识别已关闭，常规画面由主模型判断。", "快速識別已關閉，常規畫面由主模型判斷。", "Quick recognition is off. The primary model handles routine decisions."))
                .foregroundStyle(.secondary)
        }
        Picker(tr("主模型来源", "主模型來源", "Primary model source"), selection: $primary.source) {
            ForEach(ModelSource.allCases, id: \.self) { Text($0.title).tag($0) }
        }
        .labelsHidden().pickerStyle(.segmented).controlSize(.large)
        .onChange(of: primary.source) { _, source in
            primary = ModelEdit(source: source, draft: source == .local ? session.profiles.local : session.profiles.api)
            error = nil
        }
        if primary.source == .project {
            LabeledContent(session.project?.primaryIsLocal == true ? tr("本地主模型", "本機主模型", "Local primary model") : tr("远程主模型", "遠端主模型", "Remote primary model"), value: primaryName)
                .padding(12).background(.background, in: RoundedRectangle(cornerRadius: 10))
                .help(tr("沿用项目与系统环境中的主模型和密钥。", "沿用專案與系統環境中的主模型和金鑰。", "Use the primary model and key from the project or system environment."))
        } else {
            EndpointFields(edit: $primary, loading: $loading, error: $error, isExpert: false,
                           original: primary.source == .local ? session.profiles.local : session.profiles.api,
                           root: session.project?.root)
        }
        Button(tr("设置专家模型", "設定專家模型", "Set up expert model"), systemImage: "arrow.right.circle") {
            editingExpert = true
            error = nil
        }.buttonStyle(.link)
    }

    @ViewBuilder private var expertSettings: some View {
        HStack {
            Toggle(tr("启用专家模型", "啟用專家模型", "Enable expert model"), isOn: $expert).font(.headline).toggleStyle(.switch)
            Spacer()
            if !session.options.collecting {
                Toggle(tr("联网查攻略", "連網查攻略", "Search online guides"), isOn: Binding(get: { expert && supportsSearch && webSearch },
                                                  set: { webSearch = $0 }))
                    .toggleStyle(.checkbox).disabled(!expert || !supportsSearch)
                    .help(tr("当前仅项目中的 DeepSeek 专家模型支持联网查攻略。", "目前只有專案中的 DeepSeek 專家模型支援連網查攻略。", "Only the project's DeepSeek integration supports guide searches."))
            }
        }
        if session.options.collecting {
            Text(tr("此开关只影响寻宝。现场目标难以辨认时，才向所选专家模型发送游戏截图，可能产生费用。专家只识别目标，不直接操作游戏，也不联网查攻略。",
                    "此開關只影響尋寶。現場目標難以辨認時，才向所選專家模型傳送遊戲截圖，可能產生費用。專家只辨識目標，不直接操作遊戲，也不連網查攻略。",
                    "For hunts only. When a field target is unclear, the app sends a screenshot to the selected expert. Charges may apply. The expert cannot control the game or search the web."))
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        } else {
            Text(tr("主模型没把握、重复点击或画面卡住时，才会请专家模型判断下一步。", "主模型沒把握、重複點擊或畫面卡住時，才會請專家模型判斷下一步。", "The expert model helps when the primary model is unsure, repeats a tap or gets stuck."))
                .foregroundStyle(.secondary)
        }
        Picker(tr("专家模型来源", "專家模型來源", "Expert model source"), selection: $secondary.source) {
            Text(session.project?.expertUsesDeepSeek == true ? tr("项目配置 · DeepSeek", "專案設定 · DeepSeek", "Project · DeepSeek") : tr("项目配置", "專案設定", "Project")).tag(ModelSource.project)
            Text(tr("自定义兼容 API", "自訂相容 API", "Custom compatible API")).tag(ModelSource.api)
        }.labelsHidden().pickerStyle(.segmented).controlSize(.large)
            .onChange(of: secondary.source) { _, _ in error = nil }
        if secondary.source == .project, let project = session.project {
            VStack(alignment: .leading, spacing: 9) {
                LabeledContent(tr("专家模型", "專家模型", "Expert model"), value: project.expertModel)
                Label(project.hasExpertKey ? tr("项目已配置独立密钥", "專案已設定獨立金鑰", "Separate key configured in the project") :
                        supportsSearch ? tr("请在项目中配置 DEEPSEEK_API_KEY", "請在專案中設定 DEEPSEEK_API_KEY", "Set DEEPSEEK_API_KEY in the project") : tr("项目未配置专家模型密钥", "專案未設定專家模型金鑰", "No expert API key in the project"),
                      systemImage: project.hasExpertKey ? "key" : "info.circle")
                    .foregroundStyle(expert && supportsSearch && !project.hasExpertKey ? Color.orange : .secondary)
            }.padding(12).background(.background, in: RoundedRectangle(cornerRadius: 10))
            if !session.options.collecting {
                Text(tr("向专家模型求助会发送游戏截图和近期操作记录，可能产生费用。关闭搜索仍可请专家模型看图。", "向專家模型求助會傳送遊戲截圖和近期操作紀錄，可能產生費用。關閉搜尋仍可請專家模型看圖。", "The expert model receives screenshots and recent actions even when guide search is off. Charges may apply."))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        } else {
            EndpointFields(edit: $secondary, loading: $loading, error: $error, isExpert: true,
                           original: session.profiles.expert?.endpoint ?? ModelEndpoint(), root: session.project?.root,
                           huntExpert: session.options.collecting)
        }
        if !session.options.collecting && !supportsSearch {
            Label(tr("兼容 API 仅看图和已有线索，不调用 DeepSeek 搜索。", "相容 API 只分析截圖和已有線索，不會呼叫 DeepSeek 搜尋。", "Custom APIs use images and existing clues. DeepSeek search is off."), systemImage: "info.circle")
                .font(.callout).foregroundStyle(.secondary)
        }
    }

    private func save() {
        do {
            do { _ = try primary.validated(isExpert: false) }
            catch { editingExpert = false; throw error }
            do { _ = try secondary.validated(isExpert: true) }
            catch { editingExpert = true; throw error }
            try session.saveModel(source: primary.source, draft: primary.draft, key: primary.key,
                                  removeKey: primary.clearKey, expert: expert, webSearch: session.options.collecting ? nil : webSearch,
                                  secondary: secondary)
        } catch { self.error = InterfaceError(error) }
    }
}

private struct EndpointFields: View {
    @Binding var edit: ModelEdit
    @Binding var loading: Bool
    @Binding var error: InterfaceError?
    let isExpert: Bool
    let original: ModelEndpoint
    let root: URL?
    var huntExpert = false

    private var server: URL? { try? ModelCatalog.baseURL(edit.draft.address) }
    private var canReuseKey: Bool { original.hasKey && server?.absoluteString == original.address }

    var body: some View {
        // Give the scroll container a definite size. Do not instantiate two
        // copies of the same native secure field during sheet measurement.
        ScrollView {
            form.padding(.horizontal, 3).padding(.vertical, 2)
        }.frame(height: isExpert ? 276 : 294)
    }

    private var form: some View {
        VStack(alignment: .leading, spacing: 10) {
            if edit.source == .local {
                HStack {
                    Text(tr("本地服务", "本機服務", "Local service")).fontWeight(.medium)
                    Spacer()
                    preset("oMLX", port: 1109)
                    preset("Ollama", port: 11434)
                    preset("LM Studio", port: 1234)
                }
            }
            Text(edit.source == .local ? tr("本机服务地址", "本機服務位址", "Local service URL") : tr("OpenAI 兼容接口地址（Base URL）", "OpenAI 相容接口位址（Base URL）", "OpenAI-compatible base URL")).fontWeight(.medium)
            TextField("https://example.com/v1", text: $edit.draft.address)
                .textFieldStyle(.roundedBorder)
                .onChange(of: edit.draft.address) { _, _ in edit.resetCredentials(); error = nil }
            HStack {
                SecureField(canReuseKey && !edit.clearKey ? tr("已保存密钥，留空沿用", "已儲存金鑰，留空沿用", "Leave blank to use saved key") : tr("API Key（无需鉴权可留空）", "API 金鑰（無需驗證可留空）", "API key if required"), text: $edit.key)
                    .textFieldStyle(.roundedBorder)
                    .onChange(of: edit.key) { _, _ in edit.models = []; error = nil }
                if canReuseKey && edit.key.isEmpty { Toggle(tr("清除密钥", "清除金鑰", "Clear key"), isOn: $edit.clearKey).toggleStyle(.checkbox) }
                Button(tr("读取模型列表", "讀取模型列表", "Fetch models"), systemImage: "arrow.clockwise") { requestModels() }
                    .disabled(edit.draft.address.isEmpty)
            }
            Text(tr("视觉模型", "視覺模型", "Vision model")).fontWeight(.medium)
            if !edit.models.isEmpty {
                Picker(tr("可用模型", "可用模型", "Available models"), selection: $edit.draft.model) {
                    if !edit.models.contains(edit.draft.model) { Text(tr("请选择视觉模型", "請選擇視覺模型", "Choose a vision model")).tag(edit.draft.model) }
                    ForEach(edit.models, id: \.self) { Text($0).tag($0) }
                }.labelsHidden().frame(maxWidth: .infinity)
            }
            HStack {
                TextField(tr("模型 ID", "模型 ID", "Model ID"), text: $edit.draft.model).textFieldStyle(.roundedBorder)
                if edit.source == .local {
                    Button(tr("选择模型目录…", "選擇模型資料夾…", "Choose folder…")) { chooseFolder() }
                        .help(tr("使用文件夹名称填写模型 ID。模型必须已在本地服务中注册。", "使用資料夾名稱填寫模型 ID。模型必須已在本機服務中註冊。", "Use the folder name as the ID of a model registered with your local service."))
                }
            }
            if !isExpert {
                Toggle(tr("发送 enable_thinking 参数", "傳送 enable_thinking 參數", "Send enable_thinking"), isOn: $edit.draft.sendThinking).toggleStyle(.checkbox)
                    .help(tr("适用于支持 chat_template_kwargs 的服务。不支持时可关闭。", "適用於支援 chat_template_kwargs 的服務。不支援時可關閉。", "Enable this only if the service supports chat_template_kwargs."))
            }
            VStack(alignment: .leading, spacing: 5) {
                if edit.source == .local {
                    Text(tr("选择本地服务已加载的视觉模型。选择目录只会填入文件夹名，实际推理由服务完成。", "選擇本機服務已載入的視覺模型。選擇資料夾只會填入名稱，實際推理由服務執行。", "Choose a model loaded by the local server. Selecting a folder only fills in the model ID."))
                } else if huntExpert {
                    Text(tr("可手填模型 ID。需支持 Chat Completions 图片输入，并能以 JSON 返回识别结果。",
                            "可手動填寫模型 ID。需支援 Chat Completions 圖片輸入，並能以 JSON 傳回辨識結果。",
                            "You can enter an ID manually. The model must accept Chat Completions images and return recognition results as JSON."))
                } else if isExpert {
                    Text(tr("可手填模型 ID。需支持 Chat Completions 图片输入，并能按指令返回 JSON 动作。", "可手動填寫模型 ID。需支援 Chat Completions 圖片輸入，並能按指令傳回 JSON 動作。", "You can enter an ID manually. The model must accept Chat Completions images and return actions as JSON."))
                }
                if let server, !ModelCatalog.isLocal(server) {
                    let host = server.host ?? tr("所选服务", "所選服務", "the selected service")
                    if huntExpert {
                        Text(tr("专家复核时会向 \(host) 发送游戏截图，可能产生费用。",
                                "專家複核時會向 \(host) 傳送遊戲截圖，可能產生費用。",
                                "Expert review sends a screenshot to \(host). Charges may apply."))
                    } else {
                        Text(tr("模拟检查和运行时可能向 \(host) 发送游戏截图和近期操作，并产生费用。",
                                "模擬檢查和執行時可能向 \(host) 傳送遊戲截圖和近期操作，並產生費用。",
                                "Dry run and play may send screenshots and recent actions to \(host). Charges may apply."))
                    }
                    if server.scheme == "http" {
                        Text(isExpert ? tr("远程专家模型请使用 HTTPS 地址。", "遠端專家模型請使用 HTTPS 位址。", "Use HTTPS for a remote expert model.") : tr("明文 HTTP 可能泄露密钥和画面。建议改用 HTTPS。", "明文 HTTP 可能洩露金鑰和畫面。建議改用 HTTPS。", "HTTP may expose your key and screenshots. Use HTTPS."))
                            .foregroundStyle(.orange)
                    }
                }
                Text(tr("两个角色的密钥分别保存至 Mac 登录钥匙串。这里的设置不会改写项目配置。", "兩個角色的金鑰分別儲存至 Mac 登入鑰匙圈。這裡的設定不會改寫專案設定。", "Keys are stored separately in your Mac keychain. Project files stay unchanged."))
            }.font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }.controlSize(.regular)
    }

    private func preset(_ name: String, port: Int) -> some View {
        let url = "http://127.0.0.1:\(port)/v1"
        return Button(name) {
            if edit.draft.address != url { edit.draft = ModelEndpoint(address: url, sendThinking: port == 1109) }
        }.foregroundStyle(edit.draft.address == url ? Color.story : .primary)
    }

    private func requestModels() {
        loading = true
        error = nil
        Task { @MainActor in
            defer { loading = false }
            do {
                let base = try edit.draft.validatedURL(for: edit.source, isExpert: isExpert)
                var secret = edit.key.trimmingCharacters(in: .whitespacesAndNewlines)
                if secret.isEmpty, canReuseKey, !edit.clearKey, let root {
                    secret = try ModelKeychain(root: root, source: edit.source, address: base.absoluteString, isExpert: isExpert).read()
                }
                let result = try await ModelCatalog.fetch(base: base, key: secret)
                if result.isEmpty { throw InterfaceError("服务尚未提供任何模型。可尝试手填模型 ID。", "服務尚未提供任何模型。可嘗試手動填寫模型 ID。", "The server listed no models. Try entering the model ID manually.") }
                edit.models = result
                if !result.contains(edit.draft.model) {
                    edit.draft.model = result.contains(original.model) ? original.model : (result.count == 1 ? result[0] : "")
                }
            } catch {
                edit.models.removeAll()
                self.error = InterfaceError(error)
            }
        }
    }

    private func chooseFolder() {
        let panel = NSOpenPanel()
        panel.title = tr("选择本地模型文件夹", "選擇本機模型資料夾", "Choose local model folder")
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        if panel.runModal() == .OK, let url = panel.url { edit.draft.model = url.lastPathComponent }
    }
}

private struct ModelGuide: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(tr("一次推图，谁来判断？", "推圖時由誰判斷？", "How each step is decided")).font(.title3.bold())
            row("text.viewfinder", tr("本地快速识别", "本機快速識別", "Quick recognition"), tr("例如跳过剧情、领奖。模板或 OCR 直接命中时，通常无需调用模型。", "例如跳過劇情、領獎。範本或 OCR 能直接識別時，通常無需呼叫模型。", "Templates and OCR can skip dialogue or collect rewards without calling a model."))
            row("cpu", tr("主模型", "主模型", "Primary model"), tr("处理寻路、机关等常规判断。可与专家模型分别配置。主模型连接失败时，需先恢复连接。", "處理尋路、機關等常規判斷。可與專家模型分別設定。主模型連線失敗時，需先恢復連線。", "Handles navigation and puzzles. It must be reachable, even with a separate expert model."))
            row("cloud", tr("专家模型", "專家模型", "Expert model"), tr("主模型主动求助、动作置信度低于 65%（解谜低于 40%）、重复点击或解谜尝试达到 36 步时，可请专家模型判断。画面停滞 2 步且快速识别未命中时，也可直接请专家模型。", "主模型主動求助、動作信心低於 65%（解謎低於 40%）、重複點擊或解謎嘗試達到 36 步時，可請專家模型判斷。畫面停滯 2 步且快速識別未命中時，也可直接請專家模型。", "Helps on request, after repeated taps or 36 puzzle attempts, or below 65% confidence (40% for puzzles). Two unchanged frames with no quick match can trigger a direct request."))
            row("globe", tr("可选联网搜索", "可選連網搜尋", "Optional guide search"), tr("DeepSeek 专家模型可查询攻略并交回主模型。自定义兼容 API 仅看图和已有线索，不调用 DeepSeek。", "DeepSeek 專家模型可查詢攻略並交回主模型。自訂相容 API 只分析截圖和已有線索，不會呼叫 DeepSeek。", "DeepSeek can send guide results back to the primary model. Custom APIs use screenshots and existing clues without contacting DeepSeek."))
            Divider()
            Text(tr("专家模型只为当前难题提供建议，动作仍需通过本地安全检查。战败、消费等情况会暂停，等待你接管。", "專家模型只為目前的難題提供建議，動作仍需通過本機安全檢查。戰敗、消費等情況會暫停，等待你接管。", "Expert suggestions apply to the current step and still pass local safety checks. Defeats and purchases pause the run for you."))
                .foregroundStyle(.secondary)
        }.padding(18).frame(width: 375).fixedSize(horizontal: false, vertical: true)
    }

    private func row(_ icon: String, _ name: String, _ description: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon).frame(width: 21).foregroundStyle(Color.story)
            VStack(alignment: .leading, spacing: 4) {
                Text(name).fontWeight(.semibold)
                Text(description).font(.callout).foregroundStyle(.secondary)
            }
        }
    }
}
