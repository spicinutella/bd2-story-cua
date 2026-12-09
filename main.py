"""
main.py — Brown Dust 2 主线剧情混合 CUA 主入口。

运行架构：
  PlayCover (127.0.0.1:1717) 截屏
    -> 防卡死护栏检测（画面停滞 / 同点连击）
    -> 本地 PaddleOCR 快路径（自动战斗等待 / 战败拦截）
    -> 本地 oMLX Qwen4-35B-A3B 视觉决策（免 Key、直连零成本）
    -> 按需升级：
         - action == "web_search" -> DeepSeek Search 查 BD2 攻略并回注上下文
         - action == "ask_expert" 或低置信度/停滞 -> DeepSeek Flash (Vision + 联网) 协同决策
    -> 坐标映射执行点击 / 暂停并通知人工接管

常用命令示例：
  # 1. 三路连通性自检（本地/主 VLM + 云端专家 + PlayCover）
  ~/Applications/MFABD2/python/bin/python3 main.py --check

  # 2. Dry-Run 视觉定位校准（只保存准星图，不真正点击）
  ~/Applications/MFABD2/python/bin/python3 main.py --dry-run --max-steps 3

  # 3. 正式运行（默认自动跳过剧情 + 小怪自动开打）
  ~/Applications/MFABD2/python/bin/python3 main.py --max-steps 30
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import deque
from typing import Deque

from config import ActionDecision, CUAConfig
from controller import PlayCoverGameController
from deepseek_expert import DeepSeekExpertClient
from fast_path import LocalOCRFastPath
from guardrails import (
    RunLogger,
    StuckGuardrail,
    detect_puzzle_feedback_bubble,
    notify_human,
)
from vlm_client import LocalQwenClient


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="《棕色尘埃2》主线剧情混合 CUA（本地 Qwen4 + 云端 DeepSeek Flash 联网专家）"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="仅执行三路连通性自检（oMLX、DeepSeek Flash、PlayCover）后退出",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="校准模式：截屏、推理并输出准星标注图，但不真正向游戏发送点击",
    )
    parser.add_argument(
        "--story-mode",
        choices=["skip", "read"],
        default="skip",
        help="剧情对话策略：skip=尽量点跳过（默认）；read=逐步推进不强跳",
    )
    parser.add_argument(
        "--battle-mode",
        choices=["auto", "pause"],
        default="auto",
        help="战斗策略：auto=普通小怪自动开打（默认）；pause=进入布阵即暂停交由人工",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=0,
        help="最多执行多少步后自动停止（0 表示不限步数，按 Ctrl+C 退出）",
    )
    parser.add_argument(
        "--step-interval",
        type=float,
        default=1.0,
        help="每次点击后的基础等待秒数（默认 1.0）",
    )
    parser.add_argument(
        "--keep-screenshots",
        type=int,
        default=50,
        help="滚动保留最近多少步的截图，超出自动删除旧图（默认 50，设 0 表示全部保留）",
    )
    parser.add_argument(
        "--no-expert",
        action="store_true",
        help="禁用云端 DeepSeek Flash 联网搜索与专家升级，仅跑纯本地 Qwen4",
    )
    parser.add_argument(
        "--no-fast-path",
        action="store_true",
        help="禁用本地 PaddleOCR 快路径，每步均交由视觉模型判断",
    )
    parser.add_argument(
        "--no-dual-frame",
        action="store_true",
        help="禁用上一帧+当前帧双图对比，仅发送单张当前截图",
    )
    return parser.parse_args()


def format_history(history: Deque[dict], limit: int = 5) -> str:
    """将最近若干步历史决策格式化为紧凑文本，供视觉模型参考。"""
    if not history:
        return ""
    recent = list(history)[-limit:]
    lines = []
    for item in recent:
        coord = ""
        if item.get("x") is not None and item.get("y") is not None:
            coord = f" ({int(item['x'])},{int(item['y'])})"
        lines.append(
            f"- Step {item['step']} [{item['source']}] scene={item['scene']} "
            f"act={item['action']}{coord} conf={item['confidence']:.2f} | {item['thought']}"
        )
    return "\n".join(lines)


def build_puzzle_search_query(decision: ActionDecision) -> str:
    """
    从本地模型在解谜场景的思考文本中构造精准的《棕色尘埃2》中文攻略搜索词。
    """
    if decision.search_query:
        return decision.search_query
    # 提取思考文本前 40 字拼上游戏名与“机关 顺序 攻略”关键词
    snippet = decision.thought.replace("\n", " ").strip()[:40]
    if snippet:
        return f"棕色尘埃2 主线 解谜 顺序 攻略 {snippet}"
    return "棕色尘埃2 主线 依次启动魔力装置 机关 顺序 攻略"


def run_connectivity_check(
    config: CUAConfig,
    qwen: LocalQwenClient,
    expert: DeepSeekExpertClient,
    ctrl: PlayCoverGameController,
) -> int:
    """
    执行三路连通性自检，逐项打印明确状态与排查提示。
    """
    print("=" * 60)
    print("🔍 BD2 主线 CUA 三路连通性自检")
    print("=" * 60)

    all_ok = True

    # 1. 检查本地 oMLX
    ok_omlx, msg_omlx = qwen.check_health()
    print(f"[1/3 本地 oMLX]     {'✅' if ok_omlx else '❌'} {msg_omlx}")
    all_ok = all_ok and ok_omlx

    # 2. 检查云端 DeepSeek Flash + 搜索
    if config.enable_expert:
        ok_ds, msg_ds = expert.check_health()
        print(f"[2/3 DeepSeek API]  {'✅' if ok_ds else '❌'} {msg_ds}")
        all_ok = all_ok and ok_ds
    else:
        print("[2/3 DeepSeek API]  ⏭️  已通过 --no-expert 禁用")

    # 3. 检查 PlayCover MaaTools 连接与截屏
    ok_pc, msg_pc = ctrl.connect()
    if ok_pc:
        try:
            _, _, (w, h) = ctrl.capture()
            print(f"[3/3 PlayCover]     ✅ {msg_pc}，截屏分辨率 {w}x{h}")
        except Exception as exc:  # noqa: BLE001
            print(f"[3/3 PlayCover]     ⚠️  连接成功但截屏失败：{exc}")
            all_ok = False
    else:
        print(f"[3/3 PlayCover]     ❌ {msg_pc}")
        all_ok = False

    print("=" * 60)
    return 0 if all_ok else 1


def execute_action(
    ctrl: PlayCoverGameController,
    decision: ActionDecision,
    dry_run: bool,
    step_interval: float,
    skip_wait_sec: float = 1.0,
) -> None:
    """根据最终决策向 PlayCover 发送操作，或在 dry-run 模式下只打印日志。"""
    if decision.action == "wait":
        # 仅在自动战斗中允许较长等待；跳过剧情/转场/弹窗等场景统一压缩到 skip_wait_sec (1.0s)
        max_wait = 5.0 if decision.scene == "battle_running" else skip_wait_sec
        wait_s = max(0.5, min(max_wait, decision.wait_sec))
        print(f"    ⏳ 等待 {wait_s:.1f}s ...")
        time.sleep(wait_s)
        return

    # 跳过剧情/弹窗点击后直接采用较短的 1.0s 间隔加快节奏
    post_wait = (
        min(step_interval, skip_wait_sec)
        if decision.scene in ("dialogue", "popup")
        else step_interval
    )

    if dry_run:
        print(
            f"    🧪 [DRY-RUN] 模拟执行 {decision.action} "
            f"norm=({decision.x}, {decision.y})，未真实点击"
        )
        time.sleep(min(1.0, post_wait))
        return

    if decision.action == "click" and decision.x is not None and decision.y is not None:
        px, py = ctrl.click_norm(decision.x, decision.y)
        print(f"    👆 点击像素 ({px}, {py}) [norm=({decision.x:.0f}, {decision.y:.0f})]")
        time.sleep(post_wait)
    elif (
        decision.action == "long_press"
        and decision.x is not None
        and decision.y is not None
    ):
        dur = decision.duration_ms or 800
        px, py = ctrl.long_press_norm(decision.x, decision.y, dur)
        print(f"    👇 长按像素 ({px}, {py}) {dur}ms")
        time.sleep(post_wait)
    elif (
        decision.action == "swipe"
        and decision.x is not None
        and decision.y is not None
        and decision.x2 is not None
        and decision.y2 is not None
    ):
        dur = decision.duration_ms or 400
        p1, p2 = ctrl.swipe_norm(decision.x, decision.y, decision.x2, decision.y2, dur)
        print(f"    👉 滑动 {p1} -> {p2} ({dur}ms)")
        time.sleep(post_wait)


def main() -> int:
    args = parse_args()
    config = CUAConfig.from_env()
    config.dry_run = args.dry_run
    config.story_mode = args.story_mode
    config.battle_mode = args.battle_mode
    config.max_steps = args.max_steps
    config.step_interval_sec = args.step_interval
    config.keep_recent_screenshots = args.keep_screenshots
    config.enable_expert = not args.no_expert
    config.enable_fast_path = not args.no_fast_path
    config.enable_dual_frame_compare = not args.no_dual_frame

    qwen = LocalQwenClient(config)
    expert = DeepSeekExpertClient(config)
    ctrl = PlayCoverGameController(config.playcover_address, config.playcover_bundle_id)

    # 仅执行自检模式
    if args.check:
        return run_connectivity_check(config, qwen, expert, ctrl)

    # 启动前检查核心组件
    ok_omlx, msg_omlx = qwen.check_health()
    if not ok_omlx:
        print(f"❌ 本地 oMLX 检测失败：{msg_omlx}")
        return 1
    print(f"✅ {msg_omlx}")

    if config.enable_expert:
        ok_ds, msg_ds = expert.check_health()
        print(f"{'✅' if ok_ds else '⚠️ '} {msg_ds}")
        if not ok_ds:
            print("    将先以纯本地模式运行（云端专家暂不可用）")

    ok_pc, msg_pc = ctrl.connect()
    if not ok_pc:
        print(f"❌ {msg_pc}")
        return 1
    print(f"✅ {msg_pc}")

    # 初始化本地 PaddleOCR 快路径（失败时自动静默降级）
    fast_path = LocalOCRFastPath(config.mfabd2_root, enabled=config.enable_fast_path)
    if config.enable_fast_path:
        if fast_path.setup(ctrl.raw_controller):
            print("✅ 本地 PaddleOCR 快路径已就绪")
        else:
            print(f"ℹ️  本地 OCR 快路径未启用（{fast_path.init_error}），使用纯视觉模型模式")

    guard = StuckGuardrail(config)
    logger = RunLogger(
        config.runs_dir,
        keep_recent_screenshots=config.keep_recent_screenshots,
    )
    # 历史缓存保留解谜窗口长度（默认 12 步），常规对话/跑图时只取最近 5 步
    history: Deque[dict] = deque(
        maxlen=max(config.history_window, config.puzzle_history_window)
    )
    guide_notes: str = ""
    last_action: str = ""
    last_scene: str = ""
    # 保存上一帧截图副本，供下一轮双图对比直观看出“点完之后画面哪变了”
    prev_pil_img = None
    # 解谜试错追踪：先让本地 oMLX 自主穷举最多 max_local_puzzle_attempts 步，超限再召唤 DeepSeek 查攻略
    in_puzzle_mode: bool = False  # 一旦进入解谜，保持开启直至进入战斗或连续 3 步回到普通地图
    non_puzzle_map_streak: int = 0  # 连续处于非解谜 quest_map 的步数（防止点错弹出的短对话误清零解谜记忆）
    puzzle_local_attempts: int = 0
    puzzle_total_steps: int = 0
    puzzle_guide_fetched: bool = False
    puzzle_state_note: str = ""  # 跨步持久化的解谜推理备忘（已知正确前缀、已排除分支、当前进度）
    pending_puzzle_signal: str = ""  # 点击交互键后瞬时抓拍到的绿圈 ⭕ / 红叉 ❌ 强信号提示
    last_search_step: int = -999  # 防止连续多步反复触发 web_search 刷爆搜索配额

    print("-" * 60)
    print(
        f"🚀 开始运行 BD2 主线 CUA | story={config.story_mode} | battle={config.battle_mode} "
        f"| dry_run={config.dry_run} | 日志目录: {logger.run_dir}"
    )
    print("提示：随时按 Ctrl+C 可安全中止。")
    print("-" * 60)

    step = 0
    capture_fail_streak = 0  # 连续截屏失败次数（窗口最小化/隐藏时不直接崩溃）
    try:
        while True:
            if config.max_steps > 0 and step >= config.max_steps:
                print(f"🏁 已完成设定的 {config.max_steps} 步上限，安全退出。")
                break
            step += 1

            timings: dict[str, float] = {}
            t0 = time.perf_counter()
            try:
                pil_img, bgr_img, (w, h) = ctrl.capture()
                capture_fail_streak = 0
            except Exception as exc:  # noqa: BLE001
                capture_fail_streak += 1
                step -= 1  # 未成功截屏不消耗步数
                print(
                    f"⚠️  截屏失败（第 {capture_fail_streak}/5 次）：{exc}\n"
                    "    请确保《棕色尘埃2》窗口未最小化、未隐藏在后台全屏桌面，且游戏未闪退。"
                )
                if capture_fail_streak >= 5:
                    notify_human("BD2 主线 CUA 截屏中断", "请检查游戏窗口是否可见或已重启")
                    if config.dry_run:
                        break
                    user_in = input("恢复游戏窗口显示后按 [Enter] 继续，输入 q 回车退出: ").strip().lower()
                    if user_in == "q":
                        print("👋 已退出。")
                        break
                    capture_fail_streak = 0
                    ctrl.connect()
                else:
                    time.sleep(3.0)
                continue
            timings["capture_sec"] = time.perf_counter() - t0

            # 1. 护栏检测画面停滞状态
            stuck_state, mse = guard.observe_frame(pil_img, last_action=last_action)
            # 解谜模式下提供更长（30 步）历史，帮助本地模型完整记住尝试过的雕像与“不是这个”提示
            hist_limit = (
                config.puzzle_history_window
                if in_puzzle_mode
                else config.history_window
            )
            history_text = format_history(history, limit=hist_limit)
            decision: ActionDecision

            if stuck_state == "pause":
                decision = ActionDecision(
                    scene="unknown",
                    thought=f"画面连续 {guard.stuck_steps} 步未发生变化 (MSE={mse:.1f})",
                    confidence=0.0,
                    action="pause_for_human",
                    pause_reason="画面连续多步无变化，可能卡在解谜/机关/弹窗中，请人工接管",
                    source="guardrail",
                )
            elif stuck_state == "escalate" and expert.is_configured:
                print(
                    f"[Step {step:03d}] ⚠️  画面连续 {guard.stuck_steps} 步无变化 (MSE={mse:.1f})，自动请教 DeepSeek Flash..."
                )
                t_exp = time.perf_counter()
                decision = expert.consult_expert(
                    pil_img=pil_img,
                    history_text=history_text,
                    question=f"画面已经连续 {guard.stuck_steps} 步没有变化，请看图判断卡在哪里，必要时联网查攻略并给出下一步点击坐标。",
                    guide_notes=guide_notes,
                )
                timings["expert_sec"] = time.perf_counter() - t_exp
            else:
                # 2. 尝试本地 OCR 快路径（毫秒级精准处理「跳过对话->确认」、自动战斗等待、战败拦截）
                fast_decision = fast_path.check(bgr_img, story_mode=config.story_mode)
                if fast_decision is not None:
                    decision = fast_decision
                else:
                    # 3. 常规走本地 oMLX Qwen4-35B-A3B
                    # 解谜模式下自动开启深度思考（enable_thinking=True, max_tokens=2048），
                    # 让模型有充足时间完成“前缀重置 + 排除法”推理；常规跑图/对话保持极速无思考。
                    puzzle_hint = ""
                    use_puzzle_thinking = False
                    if in_puzzle_mode:
                        use_puzzle_thinking = config.omlx_puzzle_enable_thinking
                        puzzle_hint = (
                            f"当前处于机关解谜深度推理阶段（第 {puzzle_local_attempts + 1}/{config.max_local_puzzle_attempts} 步）。"
                            "严禁凭雕像本身发白判断已激活，只认雕像上方弹出的【发绿光白色气泡 + 绿色圆圈 ⭕】作为激活成功标志！"
                            "请严格遵循前缀回溯规律：若第1只成功、第2只失败重置，下一轮必须先重按已确认的第1只，再试未排除的下一只！"
                            "走近雕像后若右下角(683,785)亮起(!)必须先点(683,785)激活；请务必更新 puzzle_state 字段。"
                        )
                        if pending_puzzle_signal:
                            puzzle_hint = f"{pending_puzzle_signal}\n{puzzle_hint}"
                            pending_puzzle_signal = ""

                    t_vlm = time.perf_counter()
                    try:
                        decision = qwen.decide(
                            pil_img=pil_img,
                            history_text=history_text,
                            guide_notes=guide_notes,
                            extra_hint=puzzle_hint,
                            prev_img=prev_pil_img,
                            puzzle_state=puzzle_state_note if in_puzzle_mode else "",
                            enable_thinking_override=use_puzzle_thinking,
                            max_tokens_override=(
                                config.omlx_puzzle_max_tokens if use_puzzle_thinking else None
                            ),
                            timeout_override=(
                                config.omlx_puzzle_timeout_sec if use_puzzle_thinking else None
                            ),
                        )
                    except Exception as exc:  # noqa: BLE001 - 单步请求异常时平滑等待重试，不让程序闪退
                        print(f"[Step {step:03d}] ⚠️  本地 oMLX 本步请求异常：{exc}，等待 2 秒后重试...")
                        decision = ActionDecision(
                            scene=last_scene or "unknown",
                            thought=f"本地 oMLX 临时请求异常（{exc}），等待重试",
                            confidence=0.5,
                            action="wait",
                            wait_sec=2.0,
                            source="guardrail",
                        )
                    timings["local_vlm_sec"] = time.perf_counter() - t_vlm

                    # 3a. 维护解谜状态机：点错机关弹出的短对话/弹窗不清空解谜记忆，
                    # 只有进入战斗或连续 3 步回到普通 quest_map（脱离解谜区域）才清零计数。
                    if decision.puzzle_state:
                        puzzle_state_note = decision.puzzle_state[:500]

                    if decision.scene == "puzzle":
                        in_puzzle_mode = True
                        non_puzzle_map_streak = 0
                        puzzle_total_steps += 1
                        if not puzzle_guide_fetched:
                            puzzle_local_attempts += 1
                    elif decision.scene in ("battle_prep", "battle_running", "battle_result"):
                        in_puzzle_mode = False
                        non_puzzle_map_streak = 0
                        puzzle_local_attempts = 0
                        puzzle_total_steps = 0
                        puzzle_guide_fetched = False
                        puzzle_state_note = ""
                    elif decision.scene == "quest_map" and in_puzzle_mode:
                        non_puzzle_map_streak += 1
                        if non_puzzle_map_streak >= 3:
                            in_puzzle_mode = False
                            non_puzzle_map_streak = 0
                            puzzle_local_attempts = 0
                            puzzle_total_steps = 0
                            puzzle_guide_fetched = False
                            puzzle_state_note = ""
                    elif in_puzzle_mode and decision.scene in ("dialogue", "popup"):
                        # 解谜过程中点错雕像弹出“不是这个”对话，仅计入解谜步数，不重置记忆
                        puzzle_total_steps += 1
                        if not puzzle_guide_fetched:
                            puzzle_local_attempts += 1

                    # 3b. 本地解谜试错超限 -> 自动召唤 DeepSeek 查攻略帮忙解开！
                    if (
                        decision.scene == "puzzle"
                        and not puzzle_guide_fetched
                        and puzzle_local_attempts >= config.max_local_puzzle_attempts
                    ):
                        if expert.is_configured:
                            search_q = build_puzzle_search_query(decision)
                            print(
                                f"[Step {step:03d}] 🧩 本地 Qwen4 已自主尝试解谜 {puzzle_local_attempts} 步未过，"
                                f"自动召唤 DeepSeek Flash 联网查攻略：{search_q}"
                            )
                            t_exp = time.perf_counter()
                            decision = expert.consult_expert(
                                pil_img=pil_img,
                                history_text=history_text,
                                local_decision=decision,
                                question=(
                                    f"本地模型在这个主线机关解谜已自主尝试 {puzzle_local_attempts} 步仍未解开。"
                                    "请根据联网攻略和当前截图判断确切的机关点击顺序，给出当前第一步坐标，并在 guide_note 中写清完整顺序。"
                                ),
                                guide_notes=guide_notes,
                                auto_search_query=search_q,
                            )
                            timings["expert_puzzle_sec"] = time.perf_counter() - t_exp
                            puzzle_guide_fetched = True
                            puzzle_local_attempts = 0
                        else:
                            decision.action = "pause_for_human"
                            decision.pause_reason = (
                                f"解谜已自主尝试 {puzzle_local_attempts} 步未过，且未启用 DeepSeek 查攻略"
                            )
                    elif (
                        decision.scene == "puzzle"
                        and puzzle_total_steps > config.max_puzzle_total_steps
                    ):
                        decision = ActionDecision(
                            scene="puzzle",
                            thought=f"该谜题累计执行已超过 {config.max_puzzle_total_steps} 步仍未解开",
                            confidence=0.0,
                            action="pause_for_human",
                            pause_reason="查攻略后仍未能解开当前机关，已暂停交由人工接管（攻略已附下方）",
                            source="guardrail",
                        )

                    # 3c. 本地模型主动请求联网查攻略（加冷却防连续刷屏：4 步内已搜过则直接请看图专家）
                    if decision.action == "web_search":
                        if (step - last_search_step) < 4:
                            print(
                                f"[Step {step:03d}] ⏭️  刚搜过攻略，改为直接请 DeepSeek Flash 看图协助..."
                            )
                            decision.action = "ask_expert"
                        else:
                            query = build_puzzle_search_query(decision)
                            print(f"[Step {step:03d}] 🌐 本地 Qwen4 请求查攻略: {query}")
                            t_s = time.perf_counter()
                            ok_s, summary = expert.search_guide(query, decision.thought)
                            timings["search_sec"] = time.perf_counter() - t_s
                            last_search_step = step
                            if ok_s:
                                guide_notes = summary[:800]
                                puzzle_guide_fetched = True
                                print("    📖 已获取攻略摘要，回注本地 Qwen4 重新决策...")
                                t_vlm2 = time.perf_counter()
                                decision = qwen.decide(
                                    pil_img=pil_img,
                                    history_text=history_text,
                                    guide_notes=guide_notes,
                                    extra_hint="刚刚已为你查到上述攻略，请直接结合攻略和截图输出具体点击动作（不要再次重复搜索同一问题）。",
                                    prev_img=prev_pil_img,
                                )
                                timings["local_vlm_retry_sec"] = time.perf_counter() - t_vlm2
                            else:
                                print(f"    ⚠️  搜索不可用：{summary}")
                                decision.action = "pause_for_human"
                                decision.pause_reason = f"需要查攻略（{query}），但{summary}"

                    # 3d. 本地模型主动求助或置信度过低 -> 升级给 DeepSeek Flash
                    # （解谜阶段先让本地模型大胆试错，使用更宽松的 puzzle_escalate_confidence_threshold）
                    conf_threshold = (
                        config.puzzle_escalate_confidence_threshold
                        if decision.scene == "puzzle"
                        else config.escalate_confidence_threshold
                    )
                    need_expert = (
                        decision.source == "local"
                        and (
                            decision.action == "ask_expert"
                            or (
                                decision.confidence < conf_threshold
                                and decision.action not in ("wait", "pause_for_human")
                            )
                        )
                    )
                    if need_expert:
                        if expert.is_configured:
                            print(
                                f"[Step {step:03d}] 🆘 本地 Qwen4 不确定 (act={decision.action}, conf={decision.confidence:.2f})，升级请教 DeepSeek Flash..."
                            )
                            t_exp = time.perf_counter()
                            auto_q = (
                                build_puzzle_search_query(decision)
                                if decision.scene == "puzzle"
                                else ""
                            )
                            decision = expert.consult_expert(
                                pil_img=pil_img,
                                history_text=history_text,
                                local_decision=decision,
                                question=decision.question or decision.thought,
                                guide_notes=guide_notes,
                                auto_search_query=auto_q,
                            )
                            timings["expert_sec"] = time.perf_counter() - t_exp
                        else:
                            decision.action = "pause_for_human"
                            decision.pause_reason = (
                                decision.question
                                or f"本地模型置信度过低 ({decision.confidence:.2f}) 且未启用云端专家"
                            )

            # 若云端专家附带了攻略笔记，更新短期记忆供后续本地步骤复用
            if decision.guide_note:
                guide_notes = decision.guide_note[:800]

            # 4. 重复点击同一点防死循环校验
            if guard.check_repeated_click(decision):
                if decision.source == "local" and expert.is_configured:
                    print(
                        f"[Step {step:03d}] 🔁 检测到连续重复点击同一点，请教 DeepSeek Flash 破局..."
                    )
                    t_exp = time.perf_counter()
                    decision = expert.consult_expert(
                        pil_img=pil_img,
                        history_text=history_text,
                        local_decision=decision,
                        question="连续多次点击屏幕同一位置没有效果，请重新定位正确按钮或告知是否需要人工接管。",
                        guide_notes=guide_notes,
                    )
                    timings["expert_repeat_sec"] = time.perf_counter() - t_exp
                else:
                    decision = ActionDecision(
                        scene=decision.scene,
                        thought="连续多次重复点击同一坐标区域，已触发防死循环护栏",
                        confidence=0.0,
                        action="pause_for_human",
                        pause_reason="反复点击同一位置无效，已暂停等待人工处理",
                        source="guardrail",
                    )

            # 5. 保存准星标注图和 JSONL 轨迹
            img_path = logger.save_step(step, pil_img, decision, timings, mse)
            print(
                f"[Step {step:03d}] [{decision.source}] scene={decision.scene} "
                f"act={decision.action} conf={decision.confidence:.2f} | {decision.thought}"
            )
            if decision.guide_note:
                print(f"    📝 攻略笔记已更新: {decision.guide_note[:100]}...")
            if decision.puzzle_state:
                print(f"    🧠 解谜状态备忘: {decision.puzzle_state}")

            history.append({"step": step, **decision.to_summary_dict()})
            last_action = decision.action
            last_scene = decision.scene
            prev_pil_img = pil_img.copy()

            # 6. 处理人工接管暂停
            if decision.action == "pause_for_human":
                reason = decision.pause_reason or decision.thought or "需要人工接管"
                help_img, help_json = logger.save_help_bundle(
                    pil_img, reason, list(history), guide_notes
                )
                print("\n" + "!" * 60)
                print(f"⏸️  已暂停等待人工接管：{reason}")
                if guide_notes:
                    print(f"📖 当前攻略笔记：\n{guide_notes}")
                print(f"🖼️  当前标注图：{img_path}")
                print(f"📦 求助包已保存：{help_img} & {help_json}")
                print("!" * 60)
                notify_human("BD2 主线 CUA 请求接管", reason)

                if config.dry_run:
                    print("🧪 [DRY-RUN] 暂停状态已记录，退出干跑。")
                    break

                # 等待用户手动处理完毕后按回车继续
                user_in = input("手动处理完后按 [Enter] 继续运行，输入 q 回车退出: ").strip().lower()
                if user_in == "q":
                    print("👋 已退出。")
                    break
                guard.reset()
                last_action = ""
                last_scene = ""
                prev_pil_img = None
                in_puzzle_mode = False
                non_puzzle_map_streak = 0
                puzzle_local_attempts = 0
                puzzle_total_steps = 0
                puzzle_guide_fetched = False
                puzzle_state_note = ""
                pending_puzzle_signal = ""
                continue

            # 7. 执行实际动作（或 Dry-Run 模拟）
            # 若处于解谜模式且刚点击了右下角交互槽 (683, 785)，在 0.35s / 0.75s 两次快速抓拍，
            # 防止激活成功的「发绿光 ⭕ 气泡」一闪而过被 1.0s 等待错过！
            is_puzzle_interact = (
                in_puzzle_mode
                and not config.dry_run
                and decision.action == "click"
                and decision.x is not None
                and decision.y is not None
                and abs(decision.x - 683.0) <= 45.0
                and abs(decision.y - 785.0) <= 45.0
            )
            if is_puzzle_interact:
                px, py = ctrl.click_norm(decision.x, decision.y)
                print(
                    f"    👆 点击解谜交互键 ({px}, {py}) [norm=({decision.x:.0f}, {decision.y:.0f})]，监听绿圈 ⭕ 反馈..."
                )
                detected_feedback = None
                feedback_snap = None
                for delay_s in (0.35, 0.40):
                    time.sleep(delay_s)
                    try:
                        snap_pil, _, _ = ctrl.capture()
                        fb = detect_puzzle_feedback_bubble(pil_img, snap_pil)
                        if fb is not None:
                            detected_feedback = fb
                            feedback_snap = snap_pil
                            break
                    except Exception:  # noqa: BLE001
                        pass

                if detected_feedback is not None:
                    fb_kind, (fx, fy) = detected_feedback
                    if fb_kind == "green_circle":
                        print(
                            f"    🟢 抓拍到激活成功信号【发绿光 ⭕ 气泡】位置 norm=({fx}, {fy})！"
                        )
                        pending_puzzle_signal = (
                            f"【系统视觉强信号 🟢】刚刚点击(683,785)后，在画面 ({fx},{fy}) 处清晰抓拍到机关上方弹出"
                            "【发绿光的白色气泡 + 绿色圆圈 ⭕（绿眼睛）】！这明确证明刚才激活的那只机关【已成功点亮】！"
                            "请立即将其写入 puzzle_state 的「已知正确前缀」和「当前场上已点亮」，并继续去点下一只未激活的雕像！"
                        )
                    elif fb_kind == "red_cross":
                        print(
                            f"    🔴 抓拍到激活失败信号【红色 ❌ 气泡】位置 norm=({fx}, {fy})！"
                        )
                        pending_puzzle_signal = (
                            f"【系统视觉强信号 ❌】刚刚点击(683,785)后，在画面 ({fx},{fy}) 处抓拍到【红色 ❌ 错误气泡】！"
                            "说明刚才激活的机关顺序不对且整组机关已重置归零！请将其记入「失败排除」，并先重放「已知正确前缀」再试其他候选！"
                        )
                    # 把带有绿圈/红叉反馈的那一帧设为下一轮的【图1】，让模型亲眼看到反馈气泡
                    if feedback_snap is not None:
                        prev_pil_img = feedback_snap.copy()
                    time.sleep(0.35)
                else:
                    time.sleep(0.25)
            else:
                execute_action(
                    ctrl,
                    decision,
                    config.dry_run,
                    config.step_interval_sec,
                    skip_wait_sec=config.skip_wait_sec,
                )

    except KeyboardInterrupt:
        print("\n👋 收到 Ctrl+C，已安全停止 CUA。")

    print(
        f"📊 本次统计：共 {step} 步 | DeepSeek 专家求助 {expert.expert_calls} 次 | "
        f"联网搜索 {expert.search_calls} 次 | 轨迹目录: {logger.run_dir}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
