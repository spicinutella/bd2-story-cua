import Foundation

struct StoryStep: Identifiable, Equatable, Sendable {
    let id: Int
    let timestamp: String
    let source: String
    let scene: String
    let action: String
    let reason: String
    let status: String
    let seconds: Double?
    let confidence: Double?
    var imageURL: URL?
    let x: Double?
    let y: Double?
    let x2, y2: Double?

    var hasValidTarget: Bool {
        func valid(_ value: Double?) -> Bool {
            guard let value else { return false }
            return value.isFinite && (0...1000).contains(value)
        }
        return valid(x) && valid(y) && (action != "swipe" || (valid(x2) && valid(y2)))
    }
    let primaryInvolved: Bool
    let expertReason: ExpertReason?
    let requestedSearch: Bool

    var usedExpert: Bool { expertReason != nil }
    var routeLabel: String {
        if usedExpert {
            return primaryInvolved
                ? tr("主模型 → 专家模型", "主模型 → 專家模型", "Primary model → Expert model")
                : tr("专家模型", "專家模型", "Expert model")
        }
        if requestedSearch { return tr("请求攻略", "請求攻略", "Guide request") }
        return sourceLabel
    }

    var sourceLabel: String {
        switch source {
        case "local": tr("主模型", "主模型", "Primary model")
        case "fast_path": tr("快速识别", "快速識別", "Fast recognition")
        case "deepseek_expert": tr("专家模型", "專家模型", "Expert model")
        case "guardrail": tr("安全保护", "安全保護", "Safety check")
        default: source
        }
    }
}

// 读取日志时只记录原因类别，切换语言后已加载的步骤也能更新。
enum ExpertReason: Equatable, Sendable {
    case repeatedClick, puzzleLimit, stalled, primaryRequest, consulted

    var title: String {
        switch self {
        case .repeatedClick:
            tr("重复点击，向专家模型求助", "重複點擊，向專家模型求助",
               "Repeated clicks triggered an expert model review.")
        case .puzzleLimit:
            tr("解谜尝试达到上限，向专家模型求助", "解謎嘗試達到上限，向專家模型求助",
               "The expert model was consulted after the puzzle attempt limit was reached.")
        case .stalled:
            tr("画面停滞，直接向专家模型求助", "畫面停滯，直接向專家模型求助",
               "The screen stopped changing, so the expert model was consulted directly.")
        case .primaryRequest:
            tr("主模型请求协助或置信度低", "主模型請求協助或信心不足",
               "The primary model requested help or reported low confidence.")
        case .consulted:
            tr("专家模型参与判断", "專家模型參與判斷", "The expert model reviewed this step.")
        }
    }
}

// 旧版日志没有 action_status 或 step_sec，不能由动作名称推断是否实际执行。
struct TraceLine: Decodable {
    let step: Int
    let timestamp, source, scene, action, thought, pause_reason, action_status, image: String?
    let timings: [String: Double]?
    let confidence, x, y, x2, y2: Double?

    // 轨迹的 source 是最终决策来源。安全保护复核并改判后，仍需保留本步曾向专家模型求助的事实。
    private var expertReason: ExpertReason? {
        if timings?["expert_repeat_sec"] != nil { return .repeatedClick }
        if timings?["expert_puzzle_sec"] != nil { return .puzzleLimit }
        if timings?["expert_sec"] != nil {
            return timings?["local_vlm_sec"] == nil ? .stalled : .primaryRequest
        }
        return source == "deepseek_expert" ? .consulted : nil
    }

    func storyStep(in directory: URL) -> StoryStep {
        let pause = pause_reason?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return StoryStep(
            id: step, timestamp: timestamp ?? "", source: source ?? "",
            scene: scene ?? "", action: action ?? "",
            reason: pause.isEmpty ? (thought ?? "") : pause,
            status: action_status ?? "", seconds: timings?["step_sec"],
            confidence: confidence, imageURL: localImage(in: directory), x: x, y: y, x2: x2, y2: y2,
            primaryInvolved: source == "local" || timings?.keys.contains(where: { $0.hasPrefix("local_vlm_") }) == true,
            expertReason: expertReason, requestedSearch: timings?["search_sec"] != nil
        )
    }

    private func localImage(in directory: URL) -> URL? {
        // 仓库移动后日志中的绝对路径可能失效。只按本轮步号构建文件名，拒绝符号链接。
        let stem = String(format: "step_%03ld", step)
        guard let image else { return nil }
        let name = (image as NSString).lastPathComponent
        guard name == stem + ".jpg" || name == stem + ".png" else { return nil }
        let file = directory.appendingPathComponent(name)
        return file.isLocalFile ? file : nil
    }
}

extension URL {
    var isLocalFile: Bool {
        (try? FileManager.default.attributesOfItem(atPath: path)[.type] as? FileAttributeType) == .typeRegular
    }
}
