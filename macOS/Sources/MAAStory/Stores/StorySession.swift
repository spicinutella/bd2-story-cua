import AppKit
import ImageIO
import Observation

enum Playback { case starting, running, pausing, paused, resuming, stopping }

@Observable @MainActor
final class StorySession {
    let history = History()
    private(set) var project: StoryProject?
    private var storedOptions: RunOptions
    var options: RunOptions {
        get { storedOptions }
        set {
            guard !busy, newValue != storedOptions else { return }
            if !newValue.usesSameServices(as: storedOptions) { resetChecks() }
            storedOptions = newValue
            if let data = try? JSONEncoder().encode(newValue) { defaults.set(data, forKey: "runOptions") }
        }
    }
    private let defaults: UserDefaults
    private var process: StoryProcess?
    private var revision = [String: Date]()
    private var testedRevision: [String: Date]?
    private var modelEnvironment = [String: String]()
    // Share unfinished map surveys only among live children of this app session.
    private var collectionSession = UUID()
    private(set) var players: AtlasPlayers
    private(set) var surveying = false
    private var needsExpert: Bool { options.usesExpert && !surveying }
    private var atlasProcess: StoryProcess?
    var atlasError: InterfaceError?
    private(set) var profiles: ModelProfiles
    var showModels = false
    var selectedModel: String {
        profiles.source == .project ? (project?.model ?? tr("请选择项目", "請選擇專案", "Choose a project")) : profiles.active.model
    }
    var primaryIsLocal: Bool {
        if profiles.source == .project { return project?.primaryIsLocal == true }
        return URL(string: profiles.active.address).map(ModelCatalog.isLocal) ?? false
    }
    var expertSupportsSearch: Bool {
        profiles.expert?.custom != true && project?.expertUsesDeepSeek == true
    }
    var selectedExpert: String {
        if let expert = profiles.expert, expert.custom { return expert.endpoint.model }
        return project?.expertModel ?? ModelSource.project.title
    }
    var modelSummary: String {
        let primary = primaryIsLocal ? tr("本地主模型", "本機主模型", "Local primary") : tr("远程主模型", "遠端主模型", "Remote primary")
        let expert = needsExpert ? tr("专家模型已开", "專家模型已開", "Expert on") : tr("专家模型已关", "專家模型已關", "Expert off")
        return primary + " · " + expert
    }
    private(set) var stage: Stage?
    private(set) var playback = Playback.starting
    private var rawPauseReason = ""
    var pauseReason: String {
        guard playback == .paused, rawPauseReason.isEmpty else { return rawPauseReason }
        return tr("请手动处理游戏画面。", "請手動處理遊戲畫面。", "Take over in the game.")
    }
    private(set) var log = [String]()
    private(set) var verified = false
    // Session-only. No defaults or model settings store a capture or authorize a future launch.
    private(set) var calibratedSize: String?
    private var failure: InterfaceError?
    var problem: String? { failure?.text }
    private(set) var services = [String: StoryEvent]()
    private(set) var passed = [Stage]()
    private(set) var startAfterChecks = false
    private var simulationDirectory: URL?
    private(set) var budget = 0
    private(set) var current = 0
    private var rawTestSummary = ""
    var testSummary: String {
        // Keep the unittest output unchanged in the log and validation check.
        let fields = rawTestSummary.split(separator: " ")
        guard fields.count == 5, fields[4].hasSuffix("s") else { return rawTestSummary }
        let count = fields[1], seconds = fields[4].dropLast()
        return tr("已运行 \(count) 项测试，用时 \(seconds) 秒", "已執行 \(count) 項測試，耗時 \(seconds) 秒", rawTestSummary)
    }
    var showCheck = false
    var showLog = false
    var projectError: InterfaceError?

    init(root: URL? = StoryProject.find(), defaults: UserDefaults = .standard) {
        self.defaults = defaults
        players = AtlasPlayers.load(in: root, defaults: defaults)
        profiles = ModelProfiles.load(root: root, defaults: defaults)
        project = root.map { StoryProject($0) }
        storedOptions = defaults.data(forKey: "runOptions").flatMap {
            try? JSONDecoder().decode(RunOptions.self, from: $0)
        } ?? RunOptions()
        // Entering a hunt is an explicit choice for the current app session.
        storedOptions.collection = nil
    }

    var busy: Bool { stage != nil || atlasProcess != nil }
    var live: Bool { stage == .live }
    var canPause: Bool { live && (playback == .running || playback == .paused) }
    var status: String {
        if atlasProcess != nil { return tr("创建图鉴中", "建立圖鑑中", "Creating atlas") }
        if !busy {
            if problem != nil { return tr("需要检查", "需要檢查", "Check needed") }
            return verified ? tr("已就绪", "已就緒", "Ready") : tr("未运行", "未執行", "Idle")
        }
        if playback == .stopping { return tr("正在停止", "正在停止", "Stopping") }
        if !live { return stage?.title ?? "" }
        switch playback {
        case .starting: return tr("正在连接", "正在連線", "Connecting")
        case .pausing: return tr("正在暂停", "正在暫停", "Pausing")
        case .paused: return tr("等待接管", "等待接管", "Awaiting input")
        case .resuming: return tr("正在继续", "正在繼續", "Resuming")
        default:
            if surveying { return tr("盘点中", "盤點中", "Surveying") }
            return options.collecting ? tr("寻宝中", "尋寶中", "Hunting chests") : tr("推图中", "推圖中", "Running")
        }
    }

    func setProject(_ url: URL) {
        guard !busy else { return }
        guard StoryProject.isProject(url) else {
            projectError = InterfaceError("请选择包含 main.py 和 gui_control.py 的 bd2-story-cua 项目文件夹。",
                                          "請選擇包含 main.py 和 gui_control.py 的 bd2-story-cua 專案資料夾。",
                                          "Choose the bd2-story-cua project folder containing main.py and gui_control.py.")
            return
        }
        projectError = nil
        defaults.set(url, forKey: "storyRoot")
        updateProject(StoryProject(url))
        players = AtlasPlayers.load(in: url, defaults: defaults)
        testedRevision = nil
        profiles = ModelProfiles.load(root: url, defaults: defaults)
        log.removeAll()
        resetChecks()
        Task { await history.load(url) }
    }

    func updatePlayers(_ change: (inout AtlasPlayers) -> Void) {
        guard !busy, let root = project?.root else { return }
        let previous = players.selected
        change(&players)
        guard previous != players.selected else { return }
        players.save(in: root, defaults: defaults)
        collectionSession = UUID()
        history.begin(nil)
    }

    func openAtlas(open: @escaping (URL) -> Bool = { NSWorkspace.shared.open($0) }) {
        guard let project, atlasProcess == nil else { return }
        let url = players.url(in: project.root)
        let error = InterfaceError("无法打开收集图鉴。请检查项目脚本与 Python 环境。",
                                   "無法開啟收集圖鑑。請檢查專案指令碼與 Python 環境。",
                                   "Could not open the atlas. Check the project and Python environment.")
        if FileManager.default.isReadableFile(atPath: url.path) {
            if !open(url) { atlasError = error }
            return
        }
        guard !busy, let python = project.python else { atlasError = error; return }
        // Rendering an empty atlas must not run preflight, load model keys or connect to the game.
        let runner = StoryProcess()
        atlasProcess = runner
        do {
            try runner.run(python: python, root: project.root,
                           arguments: ["-u", "main.py", "--init-atlas", "--atlas-profile", players.selected],
                           gui: false, onLine: { _, _ in }) { [weak self] code in
                self?.atlasProcess = nil
                guard code == 0, FileManager.default.isReadableFile(atPath: url.path), open(url) else {
                    self?.atlasError = error
                    return
                }
            }
        } catch { atlasProcess = nil; atlasError = InterfaceError(error) }
    }

    func saveModel(source: ModelSource, draft: ModelEndpoint, key: String, removeKey: Bool,
                   expert: Bool? = nil, webSearch: Bool? = nil, secondary: ModelEdit? = nil) throws {
        guard let root = project?.root, !busy else {
            throw InterfaceError("请先选择项目并停止当前运行。", "請先選擇專案並停止目前的執行。",
                                "Select a project and stop any active run first.")
        }
        // Validate both roles before performing any keychain changes.
        let primary = try ModelEdit(source: source, draft: draft, key: key, clearKey: removeKey)
            .validated(isExpert: false)
        let secondary = try secondary?.validated(isExpert: true)
        var updated = profiles
        updated.source = source
        if source != .project {
            updated.active = try primary.saveEndpoint(root: root, original: updated.active, isExpert: false)
        }
        if let secondary {
            var profile = updated.expert ?? ExpertProfile()
            profile.custom = secondary.source == .api
            if profile.custom {
                profile.endpoint = try secondary.saveEndpoint(root: root, original: profile.endpoint, isExpert: true)
            }
            updated.expert = profile
        }
        defaults.set(try JSONEncoder().encode(updated), forKey: ModelProfiles.key(for: root))
        profiles = updated
        var next = options
        if let expert { next.usesExpert = expert }
        if let webSearch, !next.collecting { next.webSearch = webSearch }
        options = next
        resetChecks()
        showModels = false
    }

    private func updateProject(_ updated: StoryProject) {
        let gameChanged = updated.playCover != project?.playCover || updated.gameBundle != project?.gameBundle
        if gameChanged || updated.root != project?.root { collectionSession = UUID() }
        if gameChanged { calibratedSize = nil }
        project = updated
    }

    // Connection checks and screen calibration have different lifetimes.
    private func resetChecks() {
        modelEnvironment = [:]
        services.removeAll()
        passed.removeAll()
        startAfterChecks = false
        simulationDirectory = nil
        rawTestSummary = ""
        verified = false
        failure = nil
    }

    func check() { runChecks(startWhenReady: false) }

    private func runChecks(startWhenReady: Bool) {
        guard !busy, let root = project?.root else { return }
        resetChecks()
        // Check Only is also the explicit way to force a fresh three-frame calibration.
        if !startWhenReady { calibratedSize = nil }
        startAfterChecks = startWhenReady
        showCheck = true
        log.removeAll()
        let updated = StoryProject(root)
        updateProject(updated)
        revision = updated.revision()
        do {
            modelEnvironment = try profiles.environment(expertEnabled: needsExpert) { source, address, isExpert in
                try ModelKeychain(root: root, source: source, address: address, isExpert: isExpert).read()
            }
        } catch {
            fail(InterfaceError(error))
            return
        }
        if startWhenReady, testedRevision == revision {
            passed.append(.tests)
            launch(.check)
        } else {
            testedRevision = nil
            launch(.tests)
        }
    }

    func start(survey: Bool = false) {
        guard !busy, let project else { return }
        surveying = survey && options.collecting
        if surveying && options.usesExpert { resetChecks() }
        guard verified, calibratedSize != nil, revision == StoryProject(project.root).revision() else {
            runChecks(startWhenReady: true)
            return
        }
        startVerifiedRun()
    }

    private func endSurvey() {
        // A survey verifies only the local services. Keep the calibrated screen size.
        if surveying && options.usesExpert { verified = false }
        surveying = false
    }

    private func startVerifiedRun() {
        guard !busy, verified, calibratedSize != nil, let project else { return }
        guard revision == StoryProject(project.root).revision() else {
            resetChecks()
            failure = InterfaceError("脚本、攻略或连接配置已更新，请重新启动任务。",
                                     "腳本、攻略或連線設定已更新，請重新啟動任務。",
                                     "The script, guide or connection settings changed. Start the task again.")
            showCheck = true
            return
        }
        failure = nil
        showLog = false
        history.begin(nil)
        launch(.live)
    }

    func pauseOrResume() {
        guard canPause, let process else { return }
        let resume = playback == .paused
        playback = resume ? .resuming : .pausing
        do { try process.send(resume ? "resume" : "pause") }
        catch { stop() }
    }

    func stop() {
        if let atlasProcess { atlasProcess.stop(); return }
        guard busy, playback != .stopping else { return }
        startAfterChecks = false
        playback = .stopping
        process?.stop()
    }

    private func launch(_ next: Stage) {
        guard let project, let python = project.python else {
            fail(.init("未找到 Python 3。请安装 MFABD2 或检查项目的 Python 路径。",
                    "找不到 Python 3。請安裝 MFABD2 或檢查專案的 Python 路徑。",
                    "Python 3 was not found. Install MFABD2 or check the project’s Python path."))
            return
        }
        stage = next
        playback = .starting
        rawPauseReason = ""
        current = 0
        if next == .calibration { history.begin(nil) }
        let runner = StoryProcess()
        process = runner
        append("—— " + next.title(in: LanguageSettings.shared.language, collecting: options.collecting) + " ——")
        do {
            var environment = modelEnvironment
            // A previous shell session cannot designate a hotfix target for a fresh app run.
            environment["_BD2_HOTFIX_FROM"] = ""
            environment["BD2_COLLECTION_SESSION"] = next == .live && options.collecting ? collectionSession.uuidString : ""
            let args = options.arguments(for: next, atlasProfile: players.selected, survey: surveying)
            try runner.run(python: python, root: project.root, arguments: args,
                           gui: next != .tests, modelEnvironment: environment,
                           calibratedSize: next == .live ? calibratedSize : nil) { [weak self] line, event in
                guard let self else { return }
                if let event { self.receive(event) }
                else if !line.hasPrefix("@@BD2 ") { self.append(self.sanitized(line)) }
            } onExit: { [weak self] code in
                Task { await self?.finished(next, code) }
            }
        } catch {
            let detail = sanitized(error.localizedDescription)
            fail(.init("脚本无法启动。\(detail)", "腳本無法啟動。\(detail)", "Couldn’t start the script. \(detail)"))
        }
    }

    func sanitized(_ text: String) -> String {
        let original = project?.redacted(text) ?? text
        return ["OMLX_API_KEY", "EXPERT_API_KEY"].compactMap { modelEnvironment[$0] }
            .filter { !$0.isEmpty }.sorted { $0.count > $1.count }
            .reduce(original) { $0.replacingOccurrences(of: $1, with: "••••") }
    }

    private func append(_ text: String) {
        log.append(String(text.prefix(4096)))
        if log.count > 500 { log.removeFirst(100) }
        if stage == .tests, text.hasPrefix("Ran ") { rawTestSummary = text }
    }

    private func receive(_ event: StoryEvent) {
        if event.event == "calibration_invalid", live {
            // An authenticated size change wins even if Stop and the event crossed in flight.
            collectionSession = UUID()
            calibratedSize = nil
            verified = false
            passed.removeAll { $0 == .calibration }
            return
        }
        guard playback != .stopping, let project else { return }
        switch event.event {
        case "check" where stage == .check:
            if let service = event.service { services[service] = event }
        case "run" where live || stage == .calibration:
            guard let name = event.name,
                  name.range(of: #"^[0-9]{8}_[0-9]{6}(_[0-9]{2,})?$"#, options: .regularExpression) != nil
            else { stop(); return }
            history.begin(project.root.appendingPathComponent("runs/\(name)", isDirectory: true))
            if stage == .calibration { simulationDirectory = history.directory }
            budget = event.maxSteps ?? 0
            current = 0
            playback = .running
        case "step":
            current = event.step ?? current
            Task { await history.refresh() }
        case "paused" where live:
            rawPauseReason = sanitized(event.reason ?? "")
            history.selection = nil
            playback = .paused
        case "resumed" where live:
            playback = .running
            rawPauseReason = ""
        default: break
        }
    }

    private func finished(_ ended: Stage, _ code: Int32) async {
        process = nil
        if ended == .live || ended == .calibration {
            await history.load(project?.root)
        }
        if playback == .stopping {
            endSurvey()
            stage = nil
            append(tr("已停止。", "已停止。", "Stopped."))
            if ended != .live { showCheck = false }
            return
        }
        if ended == .live, calibratedSize == nil {
            fail(.init("游戏连接或截图尺寸已改变。下次启动任务时将自动重新校准。",
                       "遊戲連線或截圖尺寸已改變。下次啟動任務時將自動重新校準。",
                       "The game connection or capture size changed. The next run will recalibrate automatically."))
            return
        }
        guard code == 0 else {
            fail(ended == .check
                 ? .init("连接检查未通过。请检查上方的连接信息后重试。",
                      "連線檢查未通過。請檢查上方的連線資訊後再試。",
                      "Connection check failed. Review the connection details above and try again.")
                 : .init("\(ended.title(in: .simplified, collecting: options.collecting))未完成（退出码 \(code)）。请查看控制台。",
                         "\(ended.title(in: .traditional, collecting: options.collecting))未完成（結束代碼 \(code)）。請查看控制台。",
                         "\(ended.title(in: .english, collecting: options.collecting)) failed (exit code \(code)). Check the console."))
            return
        }
        switch ended {
        case .tests:
            guard rawTestSummary.range(of: #"^Ran [1-9][0-9]* tests? in "#, options: .regularExpression) != nil else {
                fail(.init("未获取到单元测试结果，请检查项目和 Python 环境。",
                        "未取得單元測試結果，請檢查專案和 Python 環境。",
                        "No unit test results received. Check the project and Python environment."))
                return
            }
            testedRevision = revision
            passed.append(.tests)
            launch(.check)
        case .check:
            guard services["local"]?.status == "ok", services["game"]?.status == "ok",
                  services["expert"]?.status == (needsExpert ? "ok" : "disabled") else {
                fail(.init("未收到完整的检查结果，请检查脚本版本。", "未收到完整的檢查結果，請檢查腳本版本。",
                        "Some check results are missing. Check the script version."))
                return
            }
            passed.append(.check)
            // The PlayCover self-check reports the capture in pixels at the end of its message.
            if let message = services["game"]?.message,
               let range = message.range(of: #"[0-9]+x[0-9]+$"#, options: .regularExpression),
               let size = calibratedSize, size != String(message[range]) {
                calibratedSize = nil
            }
            if let size = calibratedSize {
                append(tr("沿用本次校准 \(size)", "沿用本次校準 \(size)", "Using session calibration \(size)"))
                ready()
            } else {
                launch(.calibration)
            }
        case .calibration:
            let steps = history.steps
            guard let simulationDirectory, history.directory == simulationDirectory,
                  current == 3, steps.map(\.id) == [1, 2, 3], steps.allSatisfy({ $0.status == "simulated" }) else {
                if let last = steps.last, last.status == "paused" {
                    fail(last.reason.isEmpty
                         ? .init("请处理当前画面后重试。", "請處理目前畫面後再試。", "Take over in the game and try again.")
                         : .init(verbatim: sanitized(last.reason)))
                } else {
                    fail(.init("未完成三步模拟，请检查游戏画面后重试。", "未完成三步模擬，請檢查遊戲畫面後再試。",
                               "The three-step simulation didn’t finish. Check the game screen and try again."))
                }
                return
            }
            let actions = steps.filter { ["click", "swipe", "long_press"].contains($0.action) }
            guard !actions.isEmpty, actions.allSatisfy({ $0.hasValidTarget && $0.imageURL != nil }) else {
                fail(.init("未检测到有效操作位置。请检查游戏画面后重试。",
                        "未偵測到有效操作位置。請檢查遊戲畫面後再試。",
                        "No valid target detected. Check the game screen and try again."))
                return
            }
            // RunLogger preserves the capture pixels. AppKit's image size may be in Retina points.
            var sizes = Set<String>()
            for url in steps.compactMap(\.imageURL) {
                guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
                      let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
                      image.width > 0, image.height > 0 else {
                    fail(.init("无法读取校准截图，请重新检查。", "無法讀取校準截圖，請重新檢查。",
                               "Could not read a calibration screenshot. Run checks again."))
                    return
                }
                sizes.insert("\(image.width)x\(image.height)")
            }
            guard sizes.count == 1, let size = sizes.first else {
                fail(.init("校准期间截图尺寸有变化。请保持游戏窗口大小不变后重新检查。",
                           "校準期間截圖尺寸有變化。請保持遊戲視窗大小不變後重新檢查。",
                           "Capture size changed during calibration. Keep the game window size fixed and repeat checks."))
                return
            }
            calibratedSize = size
            ready()
        case .live:
            endSurvey()
            stage = nil
        }
    }

    private func ready() {
        passed.append(.calibration)
        verified = true
        stage = nil
        showCheck = false
        let shouldStart = startAfterChecks
        startAfterChecks = false
        if shouldStart { startVerifiedRun() }
    }

    private func fail(_ error: InterfaceError) {
        endSurvey()
        if stage == .live { showLog = true }
        process = nil
        stage = nil
        verified = false
        startAfterChecks = false
        failure = error
        append(error.text)
    }
}
