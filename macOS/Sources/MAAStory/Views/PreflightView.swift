import SwiftUI

struct PreflightView: View {
    @Bindable var session: StorySession
    @State private var details = false

    var body: some View {
        VStack(alignment: .leading, spacing: 17) {
            Text(tr("启动前检查", "啟動前檢查", "Preflight checks")).font(.title2.bold())
            Text(session.startAfterChecks
                 ? tr("检查通过后会自动开始操作游戏。", "檢查通過後會自動開始操作遊戲。",
                      "The run starts automatically when these checks pass.")
                 : tr("仅检查连接和识别结果，不会操作游戏。", "僅檢查連線與辨識結果，不會操作遊戲。",
                      "Checks only. No input will be sent to the game."))
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 15) {
                stage(.tests, summary: session.passed.contains(.tests) && session.testSummary.isEmpty
                      ? tr("脚本未变，沿用已通过的测试", "腳本未變，沿用已通過的測試", "Scripts unchanged. Reusing passed tests.")
                      : session.testSummary.isEmpty
                      ? tr("验证识别规则和操作保护", "驗證識別規則和操作保護", "Test recognition and action safeguards")
                      : session.testSummary)
                Divider()
                stage(.check, summary: "")
                if !session.services.isEmpty {
                    VStack(alignment: .leading, spacing: 7) {
                        service("local", tr("主模型", "主模型", "Primary model"))
                        service("expert", tr("专家模型", "專家模型", "Expert model"))
                        service("game", "PlayCover")
                    }.padding(.leading, 30)
                }
                Divider()
                stage(.calibration, summary: session.calibratedSize.map {
                    tr("沿用本次校准 \($0)", "沿用本次校準 \($0)", "Using session calibration \($0)")
                } ?? (session.stage == .calibration
                      ? tr("已模拟 \(session.current) / 3 步", "已模擬 \(session.current) / 3 步",
                           "Simulated \(session.current) of 3 steps")
                      : tr("核对截图尺寸与操作坐标", "核對截圖尺寸與操作座標",
                           "Check capture size and action coordinates")))
            }
            .padding(16).background(.background, in: RoundedRectangle(cornerRadius: 12))
            if let problem = session.problem {
                Label(problem, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true).lineLimit(3)
            }
            DisclosureGroup(tr("运行日志", "執行日誌", "Run log"), isExpanded: $details) {
                LogView(lines: session.log).frame(height: 112)
            }
            HStack {
                Spacer()
                if session.busy {
                    Button(tr("停止检查", "停止檢查", "Stop checks")) { session.stop() }
                        .disabled(session.playback == .stopping)
                } else {
                    Button(tr("关闭", "關閉", "Close")) { session.showCheck = false }.keyboardShortcut(.cancelAction)
                    Button(tr("重新检查", "重新檢查", "Check again")) { session.check() }.buttonStyle(.borderedProminent)
                }
            }
        }
        .padding(24).frame(width: 580).tint(.story)
    }

    private func stage(_ item: Stage, summary: String) -> some View {
        HStack(spacing: 10) {
            Group {
                if session.passed.contains(item) {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(Color.story)
                } else if session.stage == item {
                    ProgressView().controlSize(.small)
                } else if session.problem != nil && session.passed.count == [Stage.tests, .check, .calibration].firstIndex(of: item) {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.red)
                } else {
                    Image(systemName: "circle").foregroundStyle(.tertiary)
                }
            }.font(.title3).frame(width: 20)
            Text(item.title).fontWeight(.semibold).fixedSize()
            Spacer()
            Text(summary).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.trailing)
        }
    }

    @ViewBuilder private func service(_ key: String, _ name: String) -> some View {
        if let event = session.services[key] {
            let failed = event.status == "error"
            let info = session.sanitized(event.message ?? "")
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: failed ? "xmark" : event.status == "ok" ? "checkmark" : "minus")
                    .foregroundStyle(failed ? Color.red : event.status == "ok" ? Color.story : .secondary)
                    .frame(width: 12)
                Text(name).frame(width: LanguageSettings.shared.language == .english ? 90 : 75, alignment: .leading)
                Text(serviceSummary(key, event, info)).lineLimit(2)
                    .help(tr(info, "原始訊息\n\(info)", "Original message\n\(info)")).textSelection(.enabled)
                    .foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
            }.font(.callout)
        }
    }

    // 自检事件只提供状态和 Python 原文。保留原文供排查，同时解释已验证的内容及下一步。
    private func serviceSummary(_ key: String, _ event: StoryEvent, _ info: String) -> String {
        if event.status == "disabled" { return tr("已禁用", "已停用", "Disabled") }
        if key == "game" {
            if event.status == "ok" {
                let size = info.range(of: #"[0-9]+x[0-9]+$"#, options: .regularExpression)
                    .map { " · " + String(info[$0]) } ?? ""
                return tr("截屏成功", "截圖成功", "Screen captured") + size
            }
            if info.contains("无法导入 maa") {
                return tr("无法加载 MaaFramework，请使用 MFABD2 内置 Python。",
                          "無法載入 MaaFramework，請使用 MFABD2 內建 Python。",
                          "Could not load MaaFramework. Use the Python bundled with MFABD2.")
            }
            if info.contains("截屏失败") {
                return tr("连接成功但截屏失败，请将游戏窗口恢复到前台。",
                          "連線成功但截圖失敗，請將遊戲視窗移到前景。",
                          "Connected, but capture failed. Bring the game window to the front.")
            }
            return tr("请启用 MaaTools 并重启游戏，确认连接端口未被占用。",
                      "請啟用 MaaTools 並重啟遊戲，確認連接埠未被佔用。",
                      "Enable MaaTools and restart the game. Check that the port is free.")
        }
        if event.status == "ok" {
            if info.contains("未提供 /models") {
                return tr("服务未提供 /models，沿用手填 ID。未验证鉴权和图像输入。",
                          "服務未提供 /models，沿用手填 ID。未驗證授權和圖像輸入。",
                          "No /models endpoint. Using the entered ID. Authentication and image input are unverified.")
            }
            if info.contains("未在列表中找到") {
                return tr("DeepSeek 已通过鉴权，但列表中没有指定模型。",
                          "DeepSeek 已通過驗證，但清單中沒有指定模型。",
                          "DeepSeek accepted the key, but the selected model was not listed.")
            }
            if key == "expert" {
                return tr(info, "已找到指定模型，未測試圖像輸入。", "Model found. Image input was not tested.")
            }
            let name = session.sanitized(session.selectedModel)
            return tr(info, "已找到指定模型 \(name)", "Model found · \(name)")
        }
        if info.contains("未找到配置模型") || info.contains("没有指定模型") {
            return tr("服务在线，但列表中没有指定模型。请检查模型 ID。",
                      "服務已連線，但清單中沒有指定模型。請檢查模型 ID。",
                      "The service is online, but the model is not listed. Check the model ID.")
        }
        if info.contains("未配置 DEEPSEEK_API_KEY") {
            return tr("请配置 DEEPSEEK_API_KEY 或关闭专家模型。",
                      "請設定 DEEPSEEK_API_KEY 或關閉專家模型。",
                      "Set DEEPSEEK_API_KEY or disable the expert model.")
        }
        if info.contains("配置无效") || info.contains("重定向") {
            return tr("请核对服务类型、最终 HTTPS 地址和模型 ID。",
                      "請核對服務類型、最終 HTTPS 位址和模型 ID。",
                      "Check the service type, final HTTPS address and model ID.")
        }
        if info.contains("无权限") || info.contains("401 Client Error") || info.contains("403 Client Error") {
            return tr("鉴权失败，请核对密钥和访问权限。", "驗證失敗，請核對金鑰和存取權限。",
                      "Authentication failed. Check the API key and access permissions.")
        }
        if info.contains("超时") || info.localizedCaseInsensitiveContains("timed out") {
            return tr("连接超时，请确认服务已启动。", "連線逾時，請確認服務已啟動。",
                      "Connection timed out. Check that the service is running.")
        }
        return tr(info, "服務檢查失敗。請核對 API 位址並查看執行日誌。",
                  "Service check failed. Check the API address and review the run log.")
    }
}
