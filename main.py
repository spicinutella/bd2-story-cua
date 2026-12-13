"""
main.py — Brown Dust 2 主线剧情混合 CUA 主入口。

运行架构：
  PlayCover (127.0.0.1:1717) 截屏
    -> 防卡死护栏检测（画面停滞 / 同点连击）
    -> 本地 PaddleOCR 快路径（自动战斗等待 / 战败拦截）
    -> 本地 oMLX Qwen4-35B-A3B 视觉决策（免 Key、直连零成本）
    -> 按需升级：
         - action == "web_search" -> DeepSeek Search 查 BD2 攻略并回注上下文
         - action == "ask_expert" 或低置信度/停滞 -> 专家模型（可选联网） 协同决策
    -> 坐标映射执行点击 / 暂停并通知人工接管

常用命令示例：
  # 1. 三路连通性自检（本地/主 VLM + 专家模型 + PlayCover）
  ~/Applications/MFABD2/python/bin/python3 main.py --check

  # 2. Dry-Run 视觉定位校准（只保存准星图，不真正点击）
  ~/Applications/MFABD2/python/bin/python3 main.py --dry-run --max-steps 3

  # 3. 正式运行（默认自动跳过剧情 + 小怪自动开打）
  ~/Applications/MFABD2/python/bin/python3 main.py --max-steps 30
"""

from __future__ import annotations

import argparse
import os
import queue
import re
import sys
import threading
import time
from collections import deque
from statistics import median
from typing import Deque, Optional

from config import ActionDecision, CUAConfig
from controller import PlayCoverGameController
from deepseek_expert import DeepSeekExpertClient
from fast_path import LocalOCRFastPath
from gui_control import GUIControl
from guardrails import (
    EXPLORATION_BUTTONS,
    RunLogger,
    StuckGuardrail,
    is_ground_walk,
    detect_puzzle_feedback_bubble,
    notify_human,
)
from knowledge_base import StoryKnowledgeBase
from terminal_pause import TerminalPause
from vlm_client import LocalQwenClient


def apply_requested_hotfix(run_dir, max_steps, step, *, before_exec=None):
    """只在动作边界或可恢复的技术暂停处，用原终端和原解释器载入已验证的版本。"""
    marker = run_dir / "reload.request"
    if not marker.is_file() or (max_steps > 0 and step >= max_steps):
        return
    # 每个运行目录只消费自己的请求；其他终端、干跑或历史记录不会被一起重启。
    marker.unlink(missing_ok=True)
    env = os.environ.copy()
    # 新进程只认刚刚替换的任务目录，不读其他玩家或校准的收集记录。
    env["_BD2_HOTFIX_FROM"] = run_dir.name
    if max_steps > 0:
        env["_BD2_HOTFIX_REMAINING"] = str(max_steps - step)
    argv = getattr(sys, "orig_argv", [sys.executable, *sys.argv])
    print(f"🔄 {run_dir.name} 已收到热修，原终端接续，重新截取游戏画面。", flush=True)
    sys.stderr.flush()
    # exec 不会执行 finally；须在替换进程前交还原终端属性。
    if before_exec is not None:
        before_exec()
    os.execve(sys.executable, [sys.executable, *argv[1:]], env)


def technical_pause_input(prompt, run_dir, max_steps, step):
    """允许人工回车或经验证的热修唤醒技术暂停；消费、战败等仍走原人工输入。"""
    replies = queue.Queue()

    def read_reply():
        try:
            replies.put(input(prompt))
        except EOFError:
            replies.put("q")

    # 单个读取线程保留终端输入习惯，主线程可在没有键盘输入时处理定向热修。
    threading.Thread(target=read_reply, daemon=True).start()
    while True:
        try:
            return replies.get(timeout=0.5)
        except queue.Empty:
            apply_requested_hotfix(run_dir, max_steps, step)


def wait_for_player(gui, reason, prompt, run_dir, max_steps, step, *, technical):
    """终端与图形界面共用相同的接管规则。仅技术暂停允许定向热修。"""
    if gui.enabled:
        def check_reload():
            apply_requested_hotfix(run_dir, max_steps, step)

        gui.wait_for_resume(reason, on_idle=check_reload if technical else None)
        return ""
    if technical:
        return technical_pause_input(prompt, run_dir, max_steps, step)
    return input(prompt)


def parse_args(argv=None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="《棕色尘埃2》主线剧情混合 CUA（主视觉模型 + 专家模型）"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="仅执行三路连通性自检（主模型、专家模型、PlayCover）后退出",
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
        help="禁用专家模型与联网搜索，仅使用主模型和本地识别",
    )
    parser.add_argument(
        "--no-fast-path",
        action="store_true",
        help="禁用本地 PaddleOCR 快路径，每步均交由视觉模型判断",
    )
    parser.add_argument("--collect-map", choices=("current", "chapter", "all"),
                        help="巡查当前地图、指定章节或已解锁主线卡带的传送阵和宝箱")
    parser.add_argument("--chapter", type=int, choices=range(1, 21), metavar="1–20",
                        help="与 --collect-map chapter 一起使用，只进入指定主线卡带")
    parser.add_argument("--survey-only", action="store_true", help="只切换剧情卡、翻地图并记录，跳过场景寻路与交互")
    parser.add_argument("--atlas-profile", default="default", help="独立的本地收集档案 ID")
    parser.add_argument("--init-atlas", action="store_true", help="仅创建或读取本地 HTML 图鉴，不连接游戏")
    parser.add_argument("--hunt-chests", action="store_true", help="先盘点章节，再按攻略寻找缺失宝箱，顺路点亮传送阵")
    parser.add_argument("--hunt-expert", action="store_true", help="寻宝识别不确定时允许专家复核截图，仍禁用联网搜索")
    parser.add_argument("--no-field-chests", action="store_true", help="忽略地图宝箱，保留主线与机关交互")
    parser.add_argument("--no-quick-explore", action="store_true", help="禁用快速探索入口与详情页自动进行")
    parser.add_argument("--no-auto-puzzle", action="store_true", help="识别到解谜场景就暂停接管")
    parser.add_argument("--puzzle-thinking", action=argparse.BooleanOptionalAction, default=None,
                        help="解谜时按需深度思考，默认沿用 .env 配置")
    parser.add_argument("--no-knowledge-base", action="store_true", help="关闭本地攻略查表与写入")
    parser.add_argument("--no-guide-learning", action="store_true", help="只查本地攻略，不写入新攻略")
    parser.add_argument("--no-web-search", action="store_true", help="禁止攻略联网搜索，保留已开启的专家看图")
    parser.add_argument("--save-wait-screenshots", action="store_true", help="快速识别的等待步骤也保留截图")
    frames = parser.add_mutually_exclusive_group()
    frames.add_argument(
        "--dual-frame", dest="dual_frame_mode", choices=("adaptive", "always", "off"),
        help="双图策略：adaptive 仅解谜/疑似停滞时附上前帧（默认），always 总是，off 关闭",
    )
    frames.add_argument("--no-dual-frame", dest="dual_frame_mode", action="store_const",
                        const="off", help="兼容旧版，等同 --dual-frame off")
    frames.add_argument("--always-dual-frame", dest="dual_frame_mode", action="store_const",
                        const="always", help="等同 --dual-frame always")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", args.atlas_profile):
        parser.error("无效的玩家档案 ID")
    if args.init_atlas and (args.collect_map or args.check or args.dry_run):
        parser.error("--init-atlas 只用于离线初始化图鉴")
    if (args.collect_map == "chapter") != (args.chapter is not None):
        parser.error("--collect-map chapter 与 --chapter 1–20 必须一起指定")
    if args.survey_only and args.collect_map not in ("all", "chapter"):
        parser.error("--survey-only 只适用于全部或指定章节地图收集")
    if args.hunt_chests and (not args.collect_map or args.survey_only or args.no_field_chests or args.no_knowledge_base):
        parser.error("--hunt-chests 需要指定地图范围、开启宝箱与攻略，不能与仅盘点同时使用")
    if args.hunt_expert and (not args.hunt_chests or args.no_expert):
        parser.error("--hunt-expert 仅用于 --hunt-chests，不能与 --no-expert 同时使用")
    return args


def format_history(history: Deque[dict], limit: int = 8) -> str:
    """每步压为一行；精简描述，保留实际点击位置，完整解谜备忘另传。"""
    lines = []
    for item in list(history)[-limit:]:
        coords = ""
        if item.get("x") is not None and item.get("y") is not None:
            coords = f"@{int(item['x'])},{int(item['y'])}"
        reason = " ".join(item["thought"].split())[:22]
        lines.append(f"{item['step']} {item['scene']}/{item['action']}{coords} {reason}")
    return "\n".join(lines)


def is_puzzle_interaction(decision: Optional[ActionDecision]) -> bool:
    """判定是否点击右下交互槽，用同一坐标范围路由深思与反馈抓拍。"""
    return (
        decision is not None and decision.action == "click"
        and decision.scene in ("quest_map", "puzzle")
        and decision.x is not None and decision.y is not None
        and abs(decision.x - 683) <= 45 and abs(decision.y - 785) <= 45
    )


def targets_quest_tracker(decision: ActionDecision) -> bool:
    """识别点任务栏的意图，包括误瞄到其上方工具栏的本地或专家决策。"""
    if (
        decision.source not in ("local", "deepseek_expert") or decision.scene != "quest_map" or decision.action != "click"
        or decision.x is None or decision.y is None
        or not (750 <= decision.x <= 960 and 0 <= decision.y <= 260)
        # 「任务栏下方的快速探索」是独立按钮，不可把它吸附到上方的任务文字。
        or "快速探索" in decision.thought
    ):
        return False
    return bool(re.search(
        r"(?:点[击按]?|按下?|轻触|选择)[^，。；\n]{0,9}"
        r"(?:任务(?:栏|名|文字|标题|追踪)|主线(?:栏|文字|寻路|任务)|文字条寻路)"
        r"|(?:主线)?任务栏寻路|任务栏[^。；\n]{0,20}点击寻路",
        decision.thought,
    ))


def verify_hud_click(decision, fast_path, bgr_img, tracker_observation, story_mode, in_puzzle, previous_image=None,
                     *, auto_battle=True):
    """在实际派发前，用本帧证据复核可能与背包重叠的目标。"""
    if decision.source not in ("local", "deepseek_expert") or decision.action != "click":
        return decision
    x, y = decision.x, decision.y
    if x is None or y is None:
        return decision
    text = decision.thought
    if re.search(r"(?:点击?|按|使用)\s*(?:一键|一鍵)(?:使用|開啟|开启)箱子", text):
        reason = "背包中只允许退出，等待识别返回键"
    elif ("背包" in text or "消耗品" in text) and "左上" in text and not (x < 200 and y < 160):
        reason = "背包返回意图与左上角落点不符"
    elif re.search(r"REWARD|[奖獎][励勵][弹彈]窗|[钻鑽]石(?:[说說]明|[详詳]情)", text, re.I) and fast_path.enabled:
        # 即使专家在循环里改判，也不能点奖励物品来关闭弹窗。
        reward = fast_path.reward_action(bgr_img)
        if reward is not None:
            return reward
        reason = "未确认奖励页或道具说明的返回操作"
    elif re.search(r"快速探索|[领領]取探索|[难難]度.{0,16}立刻前往|(?:点[击擊]?|按)[^，。]{0,6}自[动動][进進]行", text):
        # 模型想点快速探索时也要核对当前按钮，避免误按任务栏、消耗确认或取消自动进行。
        if story_mode == "skip" and auto_battle and not in_puzzle:
            explore = fast_path.quick_exploration_action(bgr_img)
            if explore is not None:
                return explore
        reason = "当前模式或画面未确认可启动快速探索"
    elif targets_quest_tracker(decision):
        # 转场、布局变化或缺失标题时，不能沿用历史文字框或模型的工具栏坐标。
        if not in_puzzle:
            _, center = tracker_observation if tracker_observation is not None else fast_path.read_quest_tracker(bgr_img)
            if center is not None and 750 <= center[0] <= 950 and 145 <= center[1] <= 260:
                decision.x, decision.y = center
                return decision
            # 显式纯模型模式仍可瞄准任务文字所在的窄带，顶栏继续受保护。
            if not fast_path.enabled and 775 <= x <= 910 and 170 <= y <= 202:
                return decision
        reason = "本帧未确认可寻路的主线文字，等待重新定位"
    elif 750 <= x <= 960 and y <= 135 and (
        decision.scene == "dialogue" or re.search(r"SKIP|跳[过過]|快进|快進", text, re.I)
    ):
        # 地图播一句台词时，背包占据与剧情 SKIP 相同的位置；检查箭头与相邻控件。
        dialogue = fast_path.dialogue_action(bgr_img, story_mode) if not in_puzzle else None
        if dialogue is not None:
            return dialogue
        # 从过场中途启动时没有先前的剧情工具栏，须有模型与连续两帧的动画证据。
        if (story_mode == "skip" and not in_puzzle and previous_image is not None
                and decision.scene == "dialogue" and decision.confidence >= 0.80
                and re.search(r"SKIP|跳[过過]|快[进進]", text, re.I)):
            movie = fast_path.confirm_movie_skip(bgr_img, previous_image)
            if movie is not None:
                return movie
        reason = "右上未确认可用的剧情跳过键，等待台词或转场"
    elif decision.scene == "quest_map" and 750 <= x <= 960 and y <= 135 and re.search(
        r"寻路|探索|主线|任务栏|左上返回", text
    ):
        # 目标描述含糊时也不得把地图的背包一排当成任务文字或快速探索按钮。
        reason = "地图导航落点位于顶部工具栏，等待重新定位"
    else:
        return decision
    return ActionDecision(scene=decision.scene, action="wait", wait_sec=0.6, source="guardrail",
                          thought=f"{reason}（拦截 {x:.0f},{y:.0f}）")


def interaction_hand_hint(center, *, field_chests=True) -> str:
    """描述本帧手掌槽的位置；任务归属仍由模型结合角色附近实物与主线判定。"""
    if center is None:
        return ""
    x, y = center
    condition = "明确吻合主线，或人物正贴着可见的未开宝箱时" if field_chests else "仅在确认是主线目标或机关时"
    return (
        f"当前帧手掌交互槽({x:.0f},{y:.0f})亮起。核对角色身旁带标记或发光的目标与主线任务；"
        f"{condition}，点手掌。仅凭手掌不能认定目标。"
    )


def recent_field_chest(history):
    """短暂记住刚走近或开启的宝箱。换场景即失效，避免卡在同一只箱子旁反复点击。"""
    for item in list(history)[-3:][::-1]:
        if item.get("scene") != "quest_map":
            break
        if item.get("fast_path_rule") in ("field_chest_approach", "field_chest_wait", "field_chest_open"):
            return item["fast_path_rule"]
    return ""


def request_previous_frame(config, in_puzzle, last_decision, stuck_steps, mse) -> bool:
    """常规步只发当前帧；点后变化小、已卡住或正在解谜时才比较两帧。"""
    if not config.enable_dual_frame_compare or config.dual_frame_mode == "off":
        return False
    click_unchanged = last_decision is not None and last_decision.action == "click" and mse < 150
    return config.dual_frame_mode == "always" or in_puzzle or stuck_steps >= 1 or click_unchanged


def needs_puzzle_thinking(config, in_puzzle, last_decision, signal, new_prompt, stuck_steps, mse) -> bool:
    """反馈、重置提示和无效操作需要推理；走位及单纯点掉后续提示无需深思。"""
    if not in_puzzle or not config.omlx_puzzle_enable_thinking:
        return False
    if signal or new_prompt or stuck_steps >= 1 or is_puzzle_interaction(last_decision):
        return True
    if last_decision is None:
        return False
    return (
        last_decision.confidence < config.escalate_confidence_threshold
        or (last_decision.action == "click" and mse < 150)
    )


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
    gui = GUIControl()

    # 1. 检查本地 oMLX
    ok_omlx, msg_omlx = qwen.check_health()
    print(f"[1/3 主视觉模型]     {'✅' if ok_omlx else '❌'} {msg_omlx}")
    gui.emit("check", service="local", status="ok" if ok_omlx else "error", message=msg_omlx)
    all_ok = all_ok and ok_omlx

    # 2. 检查独立的专家模型
    if config.enable_expert:
        ok_expert, msg_expert = expert.check_health()
        print(f"[2/3 专家模型]  {'✅' if ok_expert else '❌'} {msg_expert}")
        gui.emit("check", service="expert", status="ok" if ok_expert else "error", message=msg_expert)
        all_ok = all_ok and ok_expert
    else:
        print("[2/3 专家模型]  ⏭️  已通过 --no-expert 禁用")
        gui.emit("check", service="expert", status="disabled", message="已禁用专家模型")

    # 3. 检查 PlayCover MaaTools 连接与截屏
    ok_pc, msg_pc = ctrl.connect()
    if ok_pc:
        try:
            _, _, (w, h) = ctrl.capture()
            msg_pc = f"{msg_pc}，截屏分辨率 {w}x{h}"
            print(f"[3/3 PlayCover]     ✅ {msg_pc}")
        except Exception as exc:  # noqa: BLE001
            ok_pc = False
            msg_pc = f"连接成功但截屏失败：{exc}"
            print(f"[3/3 PlayCover]     ⚠️  {msg_pc}")
            all_ok = False
    else:
        print(f"[3/3 PlayCover]     ❌ {msg_pc}")
        all_ok = False
    gui.emit("check", service="game", status="ok" if ok_pc else "error", message=msg_pc)

    print("=" * 60)
    return 0 if all_ok else 1


def execute_action(
    ctrl: PlayCoverGameController,
    decision: ActionDecision,
    dry_run: bool,
    step_interval: float,
    skip_wait_sec: float = 1.0,
    fast_skip_delay_sec: float = 0.40,
    fast_confirm_delay_sec: float = 0.55,
    dialogue_click_delay_sec: float = 0.45,
) -> None:
    """根据最终决策向 PlayCover 发送操作，或在 dry-run 模式下只打印日志。"""
    if decision.action == "wait":
        # OCR 等待值已由确定场景给出，保留寻路的 1.2 秒；模型等待仍受原有上限保护。
        max_wait = 5.0 if decision.scene == "battle_running" or decision.fast_path_rule in (
            "auto_moving", "collect_battle_wait", "collect_story_wait") else skip_wait_sec
        wait_s = max(0.5, min(max_wait, decision.wait_sec))
        print(f"    ⏳ 等待 {wait_s:.2f}s ...")
        time.sleep(wait_s)
        return

    # 用识别器的规则标记区分同一场景的不同按钮，避免靠描述文本猜测动作。
    post_wait = step_interval
    if decision.action == "click":
        if decision.scene == "collection":
            post_wait = max(step_interval, min(decision.wait_sec, 5.0))
        elif decision.source == "fast_path" and decision.fast_path_rule in ("skip_icon", "cinematic_skip", "skip_confirm", "victory_leave"):
            rule_delay = {"skip_icon": fast_skip_delay_sec, "cinematic_skip": fast_skip_delay_sec,
                          "skip_confirm": fast_confirm_delay_sec, "victory_leave": 0.8}
            post_wait = min(step_interval, rule_delay[decision.fast_path_rule])
        elif decision.scene == "dialogue":
            post_wait = min(step_interval, dialogue_click_delay_sec)
        elif decision.scene == "popup":
            post_wait = min(step_interval, skip_wait_sec)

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


def capture_puzzle_interaction(ctrl, decision, pil_img, step_interval):
    """点击交互后抓拍短暂绿圈/红叉，再等足走位基础间隔并交回精确的反馈帧。"""
    started = time.perf_counter()
    px, py = ctrl.click_norm(decision.x, decision.y)
    print(
        f"    👆 点击解谜交互键 ({px}, {py}) [norm=({decision.x:.0f}, {decision.y:.0f})]，监听绿圈 ⭕ 反馈..."
    )
    pending_puzzle_signal = ""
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
    time.sleep(max(0.0, step_interval - (time.perf_counter() - started)))
    return pending_puzzle_signal, feedback_snap


def guard_map_features(decision: ActionDecision, config: CUAConfig) -> ActionDecision:
    """复核模型或模板最终指定的目标。主线、机关和宝箱共用交互槽，不能按槽位一律封禁。"""
    if decision.action not in ("click", "long_press", "swipe") or (config.enable_field_chests and config.enable_quick_explore):
        return decision
    rule, text = decision.fast_path_rule, decision.thought
    x, y = decision.x, decision.y
    if not config.enable_field_chests and rule.startswith("field_chest_"):
        reason = "地图宝箱拾取已关闭，请继续主线"
    elif not config.enable_quick_explore and (rule == "quick_explore" or rule in EXPLORATION_BUTTONS):
        reason = "快速探索已关闭，请按主线任务文字寻路"
    elif rule or decision.source not in ("local", "deepseek_expert") or x is None or y is None:
        return decision
    elif x < 200 and y < 160 and re.search(r"返回|退出|[关關][闭閉]", text):
        return decision
    elif not config.enable_field_chests and re.search(
        r"[宝寶]箱|箱[体體盖蓋]|[开開贴貼金银銀]箱|箱子|\bchests?\b", text, re.I
    ) and not targets_quest_tracker(decision):
        reason = "地图宝箱拾取已关闭，请继续主线"
    elif not config.enable_quick_explore and (
        re.search(r"快速探索|quick[ _-]?explor|自[动動][进進]行(?![战戰][斗鬥])", text, re.I)
        # 不依赖 OCR：地图上两个快捷按钮的文字区域。避免误拦普通战斗、胜利结算和主线任务文字。
        or (decision.scene == "quest_map" and 785 <= x <= 955 and 205 <= y <= 263)
        or (decision.scene == "quest_map" and 780 <= x <= 900 and 887 <= y <= 960)
    ) and not re.search(r"REWARD|[奖獎][励勵][弹彈]窗", text, re.I):
        reason = "快速探索已关闭，请按主线任务文字寻路"
    else:
        return decision
    return ActionDecision(scene=decision.scene, source="guardrail", action="wait", wait_sec=0.6,
                          confidence=1.0, thought=reason)


def enforce_manual_modes(decision: ActionDecision, config: CUAConfig) -> ActionDecision:
    """决策可能来自模板、主模型或专家。统一执行需要玩家接管的偏好。"""
    if decision.action == "pause_for_human":
        return decision
    if decision.scene == "puzzle" and not config.enable_auto_puzzle:
        reason = "自动解谜已关闭，请手动处理机关后继续。"
    elif decision.scene == "battle_prep" and config.battle_mode == "pause":
        reason = "已到战斗准备画面，请手动处理后继续。"
    else:
        return guard_map_features(decision, config)
    return ActionDecision(scene=decision.scene, source="guardrail", action="pause_for_human",
                          pause_reason=reason, thought=reason)


def main() -> int:
    args = parse_args()
    if args.init_atlas:
        # 初始化图鉴不需要读取模型密钥、游戏连接或校准信息。
        from treasure_atlas import TreasureAtlas
        print(TreasureAtlas(CUAConfig().runs_dir, args.atlas_profile).path)
        return 0
    config = CUAConfig.from_env()
    config.dry_run = args.dry_run
    config.story_mode = args.story_mode
    config.battle_mode = args.battle_mode
    config.max_steps = args.max_steps
    remaining = os.environ.pop("_BD2_HOTFIX_REMAINING", "")
    if config.max_steps > 0 and remaining.isdecimal() and int(remaining) > 0:
        config.max_steps = min(int(remaining), config.max_steps)
    config.step_interval_sec = args.step_interval
    config.keep_recent_screenshots = args.keep_screenshots
    config.enable_expert = not args.no_expert
    config.enable_fast_path = not args.no_fast_path
    config.enable_field_chests = not args.no_field_chests
    config.enable_quick_explore = not args.no_quick_explore and args.story_mode == "skip" and args.battle_mode == "auto"
    config.enable_auto_puzzle = not args.no_auto_puzzle
    if args.puzzle_thinking is not None:
        config.omlx_puzzle_enable_thinking = args.puzzle_thinking
    if args.no_knowledge_base:
        config.enable_knowledge_base = False
    config.enable_guide_learning = not args.no_guide_learning and not config.dry_run
    config.enable_web_search = config.enable_expert and config.expert_provider == "deepseek" and not args.no_web_search
    if args.save_wait_screenshots:
        config.save_fast_wait_screenshots = True
    if args.dual_frame_mode is not None:
        config.dual_frame_mode = args.dual_frame_mode
        config.enable_dual_frame_compare = args.dual_frame_mode != "off"

    if args.collect_map:
        if args.hunt_chests or args.survey_only:
            # 寻宝依赖本地攻略，主线的攻略偏好不影响独立的寻宝任务。
            config.enable_knowledge_base = True
        if not config.enable_fast_path:
            print("地图收集需要本地 OCR 和模板定位，请移除 --no-fast-path。")
            return 1
        # 寻宝单独授权专家看图。主线偏好不会自动为寻宝开启截图发送或搜索。
        config.enable_expert = args.hunt_expert
        config.enable_web_search = config.enable_guide_learning = False
        config.enable_auto_puzzle = config.enable_quick_explore = False
        config.story_mode, config.battle_mode = "read", "pause"
        config.save_fast_wait_screenshots = True

    qwen = LocalQwenClient(config)
    expert = DeepSeekExpertClient(config)
    ctrl = PlayCoverGameController(config.playcover_address, config.playcover_bundle_id)

    # 仅执行自检模式
    if args.check:
        return run_connectivity_check(config, qwen, expert, ctrl)

    # 启动前检查核心组件
    ok_omlx, msg_omlx = qwen.check_health()
    if not ok_omlx:
        print(f"❌ 主视觉模型检测失败：{msg_omlx}")
        return 1
    print(f"✅ {msg_omlx}")

    if config.enable_expert:
        ok_expert, msg_expert = expert.check_health()
        print(f"{'✅' if ok_expert else '⚠️ '} {msg_expert}")
        if not ok_expert:
            # 显式要求专家复核时，热重载和普通启动都不能静默退回本地寻宝。
            if args.hunt_expert:
                print("寻宝专家模型连接失败，未启动寻宝。请检查专家服务后重试。")
                return 1
            config.enable_expert = config.enable_web_search = False
            print("    专家模型暂不可用，本次运行仅使用主模型与本地识别。")

    ok_pc, msg_pc = ctrl.connect()
    if not ok_pc:
        print(f"❌ {msg_pc}")
        return 1
    print(f"✅ {msg_pc}")

    # 初始化本地 PaddleOCR 快路径（失败时自动静默降级）
    fast_path = LocalOCRFastPath(config.mfabd2_root, enabled=config.enable_fast_path,
                                 enable_field_chests=config.enable_field_chests,
                                 enable_quick_explore=config.enable_quick_explore)
    if config.enable_fast_path:
        if fast_path.setup(ctrl.raw_controller):
            print("✅ 本地 PaddleOCR 快路径已就绪")
        else:
            print(f"ℹ️  本地 OCR 快路径未启用（{fast_path.init_error}），使用纯视觉模型模式")

    # 初始化本地全章节主线攻略库（支持毫秒级查表与自动沉淀）
    kb = None
    if config.enable_knowledge_base and not args.collect_map:
        kb = StoryKnowledgeBase(
            builtin_path=config.knowledge_builtin_path,
            learned_path=config.knowledge_learned_path,
        )
        n_builtin, n_learned = kb.stats
        print(f"📚 本地主线攻略库已就绪：内置 {n_builtin} 条，本地自动沉淀 {n_learned} 条")

    guard = StuckGuardrail(config)
    logger = RunLogger(
        config.runs_dir,
        keep_recent_screenshots=config.keep_recent_screenshots,
        dry_run=config.dry_run,
    )
    collector = None
    if args.collect_map:
        from map_collection import MapCollector
        collector = MapCollector(config, args.collect_map, logger.run_dir, chapter=args.chapter,
                                 survey=args.survey_only, hunt_chests=args.hunt_chests, atlas_profile=args.atlas_profile)
        if collector.atlas:
            print(f"📖 收集图鉴 {collector.atlas.path} | {collector.route.atlas_summary}")
        if args.hunt_expert:
            print("✅ 寻宝专家模型已开启，按需复核游戏画面。联网搜索已关闭。")
        print(f"🗺 地图收集 {args.collect_map} | 历史待复查 {len(collector.route.hints)} 区 | {collector.path}")
    # 解谜保留较长历史，常规只发送最近几步；完整的机关备忘独立传给模型。
    history: Deque[dict] = deque(
        maxlen=max(config.history_window, config.puzzle_history_window)
    )
    guide_notes: str = ""
    last_action: str = ""
    last_scene: str = ""
    last_decision: Optional[ActionDecision] = None
    puzzle_review_due = False
    last_was_puzzle_prompt = False
    last_title_read_step = -100
    last_kb_hit_ids: tuple[str, ...] = ()
    current_quest_title: str = ""
    # 保存上一帧截图副本，供下一轮双图对比直观看出“点完之后画面哪变了”
    prev_pil_img = None
    # 解谜试错追踪：先让本地 oMLX 自主穷举最多 max_local_puzzle_attempts 步，超限再召唤专家模型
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
    gui = GUIControl()
    # App 在本次启动中只校准一次。换关不影响坐标，实际截图尺寸变化则停止旧输入。
    calibrated_size = os.environ.get("BD2_CALIBRATED_SIZE") if gui.enabled and not config.dry_run else None
    if gui.enabled:
        gui.emit("run", name=logger.run_dir.name, maxSteps=config.max_steps)
    else:
        print("提示：随时按 Ctrl+C 可安全中止。")
    print("-" * 60)

    step = 0
    run_status = 0
    logged_steps = fast_steps = 0
    blocked_hud_steps = 0  # 连续定位失败时触发原有的人工接管流程，避免无限等待。
    active_sec = 0.0
    local_call_seconds: list[float] = []
    skip_pair_seconds: list[float] = []
    last_skip_started = None
    # 仅已核实的普通剧情工具栏/跳过确认可以开启随后八步的过场上下文。
    last_toolbar_step = -100
    capture_fail_streak = 0  # 连续截屏失败次数（窗口最小化/隐藏时不直接崩溃）
    shortcut = TerminalPause()
    pause_requested = gui.pause_requested if gui.enabled else shortcut.requested.is_set
    reset_after_takeover = False
    try:
        if not gui.enabled and shortcut.start():
            print("快捷键：在本终端按 Ctrl+P 暂停并手动接管，Ctrl+C 退出。", flush=True)
        while True:
            if config.max_steps > 0 and step >= config.max_steps:
                print(f"🏁 已完成设定的 {config.max_steps} 步上限，安全退出。")
                break
            if pause_requested():
                if gui.enabled:
                    gui.wait_for_resume("已暂停，可手动操作游戏。")
                else:
                    shortcut.wait_for_resume()
                reset_after_takeover = True
            if reset_after_takeover:
                if collector:
                    collector.reset_after_takeover()
                # 玩家可能已经换地图、处理弹窗或解开机关；从新截图重新建立这些判断。
                guard.reset()
                history.clear()
                last_action = last_scene = guide_notes = current_quest_title = ""
                last_decision = prev_pil_img = last_skip_started = None
                last_toolbar_step = last_title_read_step = -100
                last_kb_hit_ids = ()
                puzzle_review_due = last_was_puzzle_prompt = in_puzzle_mode = puzzle_guide_fetched = False
                non_puzzle_map_streak = puzzle_local_attempts = puzzle_total_steps = 0
                puzzle_state_note = pending_puzzle_signal = ""
                capture_fail_streak = blocked_hud_steps = 0
                reset_after_takeover = False
            apply_requested_hotfix(logger.run_dir, config.max_steps, step, before_exec=shortcut.stop)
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
                    # 回车/q 提示期间由原有输入逻辑独占终端，不与快捷键抢读。
                    shortcut.stop()
                    try:
                        user_in = wait_for_player(
                            gui, "连续截屏失败，请恢复游戏窗口显示后继续。",
                            "恢复游戏窗口显示后按 [Enter] 继续，输入 q 回车退出: ",
                            logger.run_dir, config.max_steps, step, technical=True,
                        ).strip().lower()
                    except EOFError:
                        print("当前无人工输入，已停止等待游戏窗口。")
                        break
                    if user_in == "q":
                        print("👋 已退出。")
                        break
                    if not gui.enabled:
                        shortcut.start()
                    reset_after_takeover = True
                    capture_fail_streak = 0
                    ctrl.connect()
                else:
                    time.sleep(3.0)
                continue
            timings["capture_sec"] = time.perf_counter() - t0
            if calibrated_size and calibrated_size != f"{w}x{h}":
                print("游戏截图尺寸已改变，停止使用此前的校准。")
                gui.emit("calibration_invalid")
                break

            # 1. 护栏检测画面停滞状态
            stuck_state, mse = guard.observe_frame(pil_img, last_action=last_action)
            # 解谜模式读取较长历史，保留已尝试的机关及其反馈。
            hist_limit = (
                config.puzzle_history_window
                if in_puzzle_mode
                else config.history_window
            )
            history_text = format_history(history, limit=hist_limit)
            decision: ActionDecision
            # 这个框仅对当前原始截图有效；循环下一步必须重新定位。
            tracker_observation = None
            puzzle_on_capture = in_puzzle_mode

            fast_decision = None
            if not collector and stuck_state != "pause":
                # 正在解谜时保留提示对话，避免 SKIP 盖掉“不是这个”等关键反馈。
                t_fast = time.perf_counter()
                # 等待帧保留开卡栏的意图，其他点击或人工接管立即使之失效。
                previous_rule = next((item.get("fast_path_rule", "") for item in reversed(history)
                                      if item["action"] != "wait"), "")
                fast_decision = fast_path.check(bgr_img, story_mode="read" if in_puzzle_mode else config.story_mode,
                                                previous_rule=previous_rule,
                                                allow_field_interaction=not in_puzzle_mode,
                                                allow_dialogue=not in_puzzle_mode,
                                                allow_quick_explore=config.battle_mode == "auto",
                                                recent_chest=recent_field_chest(history) if config.enable_field_chests else "",
                                                after_skip_confirm=(not config.dry_run and last_decision is not None
                                                                    and last_decision.fast_path_rule == "skip_confirm"),
                                                recent_story=step - last_toolbar_step <= 8)
                timings["fast_path_sec"] = time.perf_counter() - t_fast

            if stuck_state == "pause":
                decision = ActionDecision(
                    scene="unknown",
                    thought=f"画面连续 {guard.stuck_steps} 步未发生变化 (MSE={mse:.1f})",
                    confidence=0.0,
                    action="pause_for_human",
                    pause_reason="画面连续多步无变化，可能卡在解谜/机关/弹窗中，请人工接管",
                    source="guardrail",
                )
            elif collector:
                # 寻宝只允许专家补充观察，不经过主线的专家动作分支。
                t_collect = time.perf_counter()
                decision = collector.decide(fast_path, qwen, pil_img, bgr_img, recapture=ctrl.capture, guard=guard,
                                            expert=expert if config.enable_expert else None, timings=timings)
                timings["collection_sec"] = time.perf_counter() - t_collect
                if collector.changed_page or config.dry_run:
                    # 翻页后箭头仍在原坐标。仅在新标题确实可读或无输入模拟时重置。
                    guard.reset()
            elif stuck_state == "escalate" and fast_decision is None and expert.is_configured:
                print(
                    f"[Step {step:03d}] ⚠️  画面连续 {guard.stuck_steps} 步无变化 (MSE={mse:.1f})，自动请教专家模型..."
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
                if fast_decision is not None:
                    decision = fast_decision
                    # 快路径也能首先发现战斗，及时退出上一张地图的机关上下文。
                    if in_puzzle_mode and decision.scene in ("battle_prep", "battle_running", "battle_result"):
                        in_puzzle_mode = False
                        non_puzzle_map_streak = puzzle_local_attempts = puzzle_total_steps = 0
                        puzzle_guide_fetched = puzzle_review_due = last_was_puzzle_prompt = False
                        pending_puzzle_signal = puzzle_state_note = ""
                else:
                    # 只把上一次刚点击或抓拍的反馈图放入必要请求，所有操作坐标仍基于当前帧。
                    compare_frames = request_previous_frame(config, in_puzzle_mode, last_decision, guard.stuck_steps, mse)
                    previous_for_request = prev_pil_img if compare_frames else None
                    use_puzzle_thinking = needs_puzzle_thinking(
                        config, in_puzzle_mode, last_decision, pending_puzzle_signal, puzzle_review_due, guard.stuck_steps, mse,
                    )
                    puzzle_hint = ""
                    if in_puzzle_mode:
                        puzzle_hint = (
                            f"机关试错 {puzzle_local_attempts + 1}/{config.max_local_puzzle_attempts}。"
                            "保留提示并更新机关备忘，点错重置后先回放已确认前缀。"
                        )
                        if pending_puzzle_signal:
                            puzzle_hint = f"{pending_puzzle_signal}\n{puzzle_hint}"

                    # 仅快路径未命中时识别手掌；同一帧的补判共用结果，下一帧重新检测。
                    t_hand = time.perf_counter()
                    hand_hint = interaction_hand_hint(fast_path.detect_interaction_hand(bgr_img),
                                                      field_chests=config.enable_field_chests)
                    timings["hand_template_sec"] = time.perf_counter() - t_hand
                    frame_hint = "\n".join(filter(None, (puzzle_hint, hand_hint)))

                    t_vlm = time.perf_counter()
                    try:
                        decision = qwen.decide(
                            pil_img=pil_img,
                            history_text=history_text,
                            guide_notes=guide_notes,
                            extra_hint=frame_hint,
                            prev_img=previous_for_request,
                            puzzle_state=puzzle_state_note if in_puzzle_mode else "",
                            enable_thinking_override=use_puzzle_thinking if in_puzzle_mode else None,
                            max_tokens_override=config.omlx_puzzle_max_tokens if use_puzzle_thinking else None,
                            timeout_override=config.omlx_puzzle_timeout_sec if use_puzzle_thinking else None,
                        )
                        timings["local_vlm_sec"] = time.perf_counter() - t_vlm
                        decision = enforce_manual_modes(decision, config)
                        pending_puzzle_signal = ""
                        puzzle_review_due = False

                        # 在本帧确认地图/机关后才读标题，进入新场景立即读，持续跑图每四步最多读一次。
                        prior_guide = guide_notes
                        field_scenes = ("quest_map", "puzzle")
                        title_due = kb is not None and decision.scene in field_scenes and (
                            decision.scene != last_scene or step - last_title_read_step >= 4
                        )
                        aiming_at_tracker = not in_puzzle_mode and targets_quest_tracker(decision)
                        if title_due or aiming_at_tracker:
                            t_title = time.perf_counter()
                            last_title_read_step = step
                            tracker_observation = fast_path.read_quest_tracker(bgr_img)
                            ocr_quest, _ = tracker_observation
                            timings["quest_title_sec"] = time.perf_counter() - t_title
                            if ocr_quest and kb is not None:
                                title_changed = bool(current_quest_title and ocr_quest != current_quest_title)
                                current_quest_title = ocr_quest
                                kb_hits = kb.lookup(ocr_quest)
                                hit_ids = tuple(e.id for e in kb_hits)
                                if title_changed and not kb_hits:
                                    guide_notes = ""
                                    last_kb_hit_ids = ()
                                if kb_hits and hit_ids != last_kb_hit_ids:
                                    guide_notes = kb.format_entries(kb_hits, max_chars=750)
                                    last_kb_hit_ids = hit_ids
                                    packs = " / ".join(e.pack for e in kb_hits)
                                    print(f"[Step {step:03d}] 📚 本地攻略库命中「{ocr_quest}」-> {packs}")

                        # 初次发现顺序机关且要选择目标时，先结合本帧标题/攻略建立计划，再动手。
                        # 已出现交互键或只需等待时，下轮根据实际反馈再推演。
                        initial_plan = (
                            not in_puzzle_mode and decision.scene == "puzzle"
                            and config.omlx_puzzle_enable_thinking and decision.action == "click"
                            and not is_puzzle_interaction(decision)
                        )
                        guide_changed = prior_guide != guide_notes and decision.action in ("click", "swipe", "long_press")
                        if initial_plan or guide_changed:
                            # 标题变更时复核这个尚未执行的动作。地图用短响应，解谜按同一规则选预算。
                            planning = initial_plan or use_puzzle_thinking
                            puzzle_request = decision.scene == "puzzle" or in_puzzle_mode
                            compare = request_previous_frame(config, puzzle_request, last_decision, guard.stuck_steps, mse)
                            plan_hint = "首次选择机关，请根据攻略和可见证据记录计划。" if initial_plan else "任务攻略已更新，请依据当前目标重新确认操作。"
                            t_vlm = time.perf_counter()
                            decision = qwen.decide(
                                pil_img=pil_img,
                                history_text=format_history(history, config.puzzle_history_window) if puzzle_request else history_text,
                                guide_notes=guide_notes, extra_hint="\n".join(filter(None, (frame_hint, plan_hint))),
                                prev_img=prev_pil_img if compare else None,
                                puzzle_state=puzzle_state_note if puzzle_request else "",
                                enable_thinking_override=planning if puzzle_request else None,
                                max_tokens_override=config.omlx_puzzle_max_tokens if planning else None,
                                timeout_override=config.omlx_puzzle_timeout_sec if planning else None,
                            )
                            timings["local_vlm_plan_sec"] = time.perf_counter() - t_vlm
                    except Exception as exc:  # noqa: BLE001 - 单步请求异常时平滑等待重试，不让程序闪退
                        timings["local_vlm_failed_sec"] = time.perf_counter() - t_vlm
                        print(f"[Step {step:03d}] ⚠️  主视觉模型本步请求异常：{exc}，等待 2 秒后重试...")
                        decision = ActionDecision(
                            scene=last_scene or "unknown",
                            thought=f"主视觉模型临时请求异常（{exc}），等待重试",
                            confidence=0.5,
                            action="wait",
                            wait_sec=2.0,
                            source="guardrail",
                        )

                    # 3a. 维护解谜状态机：点错机关弹出的短对话/弹窗不清空解谜记忆，
                    # 只有进入战斗或连续 3 步回到普通 quest_map（脱离解谜区域）才清零计数。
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

                    # 3b. 本地解谜试错超限 -> 自动召唤专家模型协助
                    if (
                        decision.scene == "puzzle"
                        and config.enable_auto_puzzle
                        and decision.action != "pause_for_human"
                        and not puzzle_guide_fetched
                        and puzzle_local_attempts >= config.max_local_puzzle_attempts
                    ):
                        if expert.is_configured:
                            search_q = build_puzzle_search_query(decision) if config.enable_web_search else ""
                            print(
                                f"[Step {step:03d}] 🧩 主模型已自主尝试解谜 {puzzle_local_attempts} 步未过，"
                                f"请专家模型协助判断。{search_q}"
                            )
                            t_exp = time.perf_counter()
                            decision = expert.consult_expert(
                                pil_img=pil_img,
                                history_text=history_text,
                                local_decision=decision,
                                question=(
                                    f"本地模型在这个主线机关解谜已自主尝试 {puzzle_local_attempts} 步仍未解开。"
                                    "请根据可用线索和当前截图判断确切的机关点击顺序，给出当前第一步坐标，并在 guide_note 中写清完整顺序。"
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
                                f"解谜已自主尝试 {puzzle_local_attempts} 步未过，且未启用专家模型"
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
                        if not config.enable_web_search:
                            decision.action = "ask_expert"
                            decision.question = "已关闭联网搜索，请仅根据当前截图和已有攻略判断。"
                        elif (step - last_search_step) < 4:
                            print(
                                f"[Step {step:03d}] ⏭️  刚搜过攻略，改为直接请专家模型看图协助..."
                            )
                            decision.action = "ask_expert"
                        else:
                            query = build_puzzle_search_query(decision)
                            print(f"[Step {step:03d}] 🌐 主模型请求查攻略: {query}")
                            t_s = time.perf_counter()
                            ok_s, summary = expert.search_guide(query, decision.thought)
                            timings["search_sec"] = time.perf_counter() - t_s
                            last_search_step = step
                            if ok_s:
                                guide_notes = summary[:800]
                                puzzle_guide_fetched = True
                                print("    📖 已获取攻略摘要，回注主模型重新决策...")
                                t_vlm2 = time.perf_counter()
                                decision = qwen.decide(
                                    pil_img=pil_img,
                                    history_text=history_text,
                                    guide_notes=guide_notes,
                                    extra_hint="\n".join(filter(None, (
                                        frame_hint, "已查到上述攻略，请结合截图给出具体操作，避免重复搜索。",
                                    ))),
                                    prev_img=prev_pil_img if request_previous_frame(
                                        config, in_puzzle_mode, last_decision, guard.stuck_steps, mse,
                                    ) else None,
                                    puzzle_state=puzzle_state_note if in_puzzle_mode else "",
                                )
                                timings["local_vlm_retry_sec"] = time.perf_counter() - t_vlm2
                            else:
                                print(f"    ⚠️  搜索不可用：{summary}")
                                decision.action = "pause_for_human"
                                decision.pause_reason = f"需要查攻略（{query}），但{summary}"

                    # 3d. 本地模型主动求助或置信度过低 -> 升级给专家模型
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
                                f"[Step {step:03d}] 🆘 主模型不确定 (act={decision.action}, conf={decision.confidence:.2f})，升级请教专家模型..."
                            )
                            t_exp = time.perf_counter()
                            auto_q = (
                                build_puzzle_search_query(decision)
                                if decision.scene == "puzzle" and config.enable_web_search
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
                                or f"本地模型置信度过低 ({decision.confidence:.2f}) 且未启用专家模型"
                            )

            decision = enforce_manual_modes(decision, config)
            # 复核最终决策，避免攻略重判或暂停后仍沿用先前候选。先修正再交防连点护栏。
            puzzle_guard = puzzle_on_capture or in_puzzle_mode
            # 上一帧来自同一段剧情或加载过程，不能借用地图、商店或人工暂停前的画面。
            movie_previous = prev_pil_img if last_scene in ("dialogue", "loading") else None
            decision = verify_hud_click(decision, fast_path, bgr_img, tracker_observation, config.story_mode, puzzle_guard,
                                        movie_previous, auto_battle=config.battle_mode == "auto")

            # 4. 重复点击同一点防死循环校验
            # 加载中旧按钮还在画面上。先把重复候选变成等待，再统计真正要派发的点击。
            if decision.fast_path_rule in EXPLORATION_BUTTONS:
                decision = guard.pace_exploration(decision)
            technical_pause = decision.fast_path_rule == "explore_timeout"
            battle_turn = fast_path.battle_button_turn(bgr_img, decision)
            # 收集走位在路线层已判定，卡住时会改为重新开图。主线需另验可行走场景。
            mini = None
            if (not collector and not puzzle_guard and decision.scene in ("quest_map", "field")
                    and decision.action == "click" and not decision.fast_path_rule
                    and getattr(bgr_img, "ndim", 0) == 3 and fast_path and fast_path._ready and fast_path._templates_ready):
                from map_vision import _field
                mini = (_field(fast_path, fast_path._template_frame(bgr_img)) or {}).get("minimap")
            if not (collector and decision.fast_path_rule == "collect_walk") and guard.check_repeated_click(
                    decision, battle_turn, minimap=mini, in_puzzle=puzzle_guard):
                if not collector and decision.source == "local" and expert.is_configured:
                    print(
                        f"[Step {step:03d}] 🔁 检测到连续重复点击同一点，请教专家模型破局..."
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
                    # 连点护栏可能在最后一刻换成新的专家坐标，仍要经过相同的复核。
                    decision = verify_hud_click(decision, fast_path, bgr_img, tracker_observation, config.story_mode, puzzle_guard,
                                                movie_previous, auto_battle=config.battle_mode == "auto")
                    # 专家重判经本地 OCR 确认为同一按钮时也遵循相同等待窗口。
                    if decision.fast_path_rule in EXPLORATION_BUTTONS:
                        decision = guard.pace_exploration(decision)
                        technical_pause = decision.fast_path_rule == "explore_timeout"
                else:
                    # 同一按钮确实未推进时仍暂停；热修通过验证后可以在这一类技术暂停处接手。
                    target = decision.fast_path_rule or (f"TURN.{battle_turn} BATTLE" if battle_turn is not None else decision.scene)
                    decision = ActionDecision(
                        scene=decision.scene,
                        thought="连续多次重复点击同一坐标区域，已触发防死循环护栏",
                        confidence=0.0,
                        action="pause_for_human",
                        pause_reason=f"{target} 的落点 ({decision.x:.0f},{decision.y:.0f}) 连续重复，已暂停",
                        source="guardrail",
                    )
                    technical_pause = True

            decision = enforce_manual_modes(decision, config)
            if decision.source == "guardrail" and decision.action == "wait":
                blocked_hud_steps += 1
                if blocked_hud_steps >= config.stuck_pause_steps:
                    decision.action = "pause_for_human"
                    decision.pause_reason = f"连续 {blocked_hud_steps} 次无法确认点击目标：{decision.thought}"
                    technical_pause = True
                    blocked_hud_steps = 0
            else:
                blocked_hud_steps = 0

            # 推理期间收到接管请求时，丢弃整步且不消耗预算。战败、消费仍进入人工确认。
            if pause_requested() and decision.action != "pause_for_human":
                step -= 1
                continue

            # 临时按钮坐标不属于机关攻略，尤其不能把连点护栏最后换来的坐标写入下步历史。
            puzzle_context = decision.scene == "puzzle" or (
                in_puzzle_mode and decision.scene in ("quest_map", "dialogue", "popup")
            )
            if not puzzle_context:
                decision.guide_note = decision.puzzle_state = ""
            elif decision.guide_note:
                guide_notes = decision.guide_note[:800]
                if kb is not None and config.enable_guide_learning and decision.source == "deepseek_expert":
                    title_for_kb = current_quest_title or decision.search_query or decision.scene
                    if kb.record_learned(title_for_kb, guide_notes, puzzle_type="puzzle"):
                        print(f"    💾 已将机关攻略加入 {kb.learned_path.name}")

            # 按动作实际使用的原始截图画准星。即使执行中断，也留下点击前依据。
            save_image = config.save_fast_wait_screenshots or not (decision.source == "fast_path" and decision.action == "wait")
            source_label = {"deepseek_expert": "专家模型", "local": "主模型"}.get(decision.source, decision.source)
            print(
                f"[Step {step:03d}] [{source_label}] scene={decision.scene} "
                f"act={decision.action} conf={decision.confidence:.2f} | {decision.thought}"
            )
            if decision.guide_note:
                print(f"    📝 攻略笔记已更新: {decision.guide_note[:100]}...")
            if decision.puzzle_state:
                print(f"    🧠 解谜状态备忘: {decision.puzzle_state}")
                puzzle_state_note = decision.puzzle_state

            history.append({"step": step, **decision.to_summary_dict()})
            if decision.fast_path_rule in ("skip_icon", "skip_confirm"):
                last_toolbar_step = step
            elif decision.scene not in ("dialogue", "loading") or puzzle_guard:
                last_toolbar_step = -100
            # 只在提示刚出现时推演一次；被转场帧隔开时，交互反馈保留到成功调用模型。
            if decision.source != "fast_path":
                is_prompt = in_puzzle_mode and decision.scene in ("dialogue", "popup")
                if is_prompt and not last_was_puzzle_prompt:
                    puzzle_review_due = True
                last_was_puzzle_prompt = is_prompt
            if in_puzzle_mode and is_puzzle_interaction(decision):
                puzzle_review_due = True
            last_decision = decision
            last_action = decision.action
            last_scene = decision.scene
            if not pending_puzzle_signal:
                prev_pil_img = pil_img

            # 临派发再检查一次；这时取消仍使用原步号，恢复后重新截屏，不占步数或日志行。
            if pause_requested() and decision.action != "pause_for_human":
                step -= 1
                continue
            action_started = time.perf_counter()
            action_status = "failed"
            action_error = ""
            try:
                if in_puzzle_mode and not config.dry_run and is_puzzle_interaction(decision):
                    pending_puzzle_signal, feedback_snap = capture_puzzle_interaction(ctrl, decision, pil_img, config.step_interval_sec)
                    if feedback_snap is not None:
                        prev_pil_img = feedback_snap
                elif decision.action != "pause_for_human":
                    # 同一方向可连续走，但要等角色和镜头都到位再截下一帧。
                    interval = config.step_interval_sec
                    if args.hunt_chests and decision.fast_path_rule in ("collect_walk", "collect_minimap", "collect_back"):
                        # 寻宝每次点击都有新截图和位置复核，常规推图的间隔设置独立保留。
                        interval = min(interval, .60)
                    elif is_ground_walk(decision, mini, puzzle_guard):
                        interval = max(interval, 3.0)
                    execute_action(
                        ctrl, decision, config.dry_run, interval, config.skip_wait_sec,
                        config.fast_skip_delay_sec, config.fast_confirm_delay_sec, config.dialogue_click_delay_sec,
                    )
                if decision.action == "pause_for_human":
                    action_status = "paused"
                elif config.dry_run:
                    action_status = "simulated"
                else:
                    action_status = "completed"
            except KeyboardInterrupt:
                action_status = "interrupted"
                raise
            except Exception as exc:  # 触控可能已部分完成，不重复点击。
                action_error = f"步骤 {step} 的 {decision.action} 未能确认完成：{exc}"
            finally:
                # 运行时异常和 Ctrl+C 也有本步轨迹；人工暂停后的等待不计入推进速度。
                finished = time.perf_counter()
                timings["action_sec"] = finished - action_started
                # 始终保存派发前捕获的原图；被手动接管取消的动作不生成同号截图。
                img_path = logger.save_step_image(step, pil_img, decision) if save_image else None
                finished = time.perf_counter()
                timings["step_sec"] = finished - t0
                logger.append_step_trace(step, decision, timings, mse, img_path, action_status=action_status)
                gui.emit("step", step=step)
                logged_steps += 1
                active_sec += time.perf_counter() - t0
                fast_steps += int(decision.source == "fast_path")
                local_call_seconds.extend(
                    timings[key] for key in ("local_vlm_sec", "local_vlm_plan_sec", "local_vlm_retry_sec") if key in timings
                )
                # 仅统计相邻的实际 SKIP 和确认两步，包含两次截图、识别、点击与等待。
                if action_status == "completed" and decision.source == "fast_path":
                    if last_skip_started is not None and decision.fast_path_rule == "skip_confirm":
                        skip_pair_seconds.append(finished - last_skip_started)
                    last_skip_started = t0 if decision.fast_path_rule in ("skip_icon", "cinematic_skip") else None
                else:
                    last_skip_started = None

            if collector and collector.route.done and not action_error:
                print(f"本轮巡查结束。各区域实际验证状态请查看 {collector.path}")
                break

            if action_error:
                help_img, help_json = logger.save_help_bundle(pil_img, action_error, list(history), guide_notes)
                print(f"❌ {action_error}。已停止，求助包：{help_img} & {help_json}")
                notify_human("BD2 主线 CUA 操作中断", action_error)
                run_status = 1
                break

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
                if config.dry_run:
                    print("🧪 [DRY-RUN] 暂停状态已记录，退出干跑。")
                    break
                notify_human("BD2 主线 CUA 请求接管", reason)

                # 等待用户手动处理完毕后按回车继续
                shortcut.stop()
                try:
                    prompt = "手动处理完后按 [Enter] 继续运行，输入 q 回车退出: "
                    user_in = wait_for_player(
                        gui, reason, prompt, logger.run_dir, config.max_steps, step, technical=technical_pause,
                    ).strip().lower()
                except EOFError:
                    print("当前无人工输入，已停在人工接管处。")
                    break
                if user_in == "q":
                    print("👋 已退出。")
                    break
                if not gui.enabled:
                    shortcut.start()
                reset_after_takeover = True
                continue

    except KeyboardInterrupt:
        print("\n👋 收到 Ctrl+C，已安全停止 CUA。")
    except EOFError:
        print("\n终端输入已关闭，助手已停止。")
    finally:
        shortcut.stop()

    print(
        f"📊 本次统计：已记录 {logged_steps} 步 | 专家模型求助 {expert.expert_calls} 次 | "
        f"联网搜索 {expert.search_calls} 次 | 轨迹目录: {logger.run_dir}"
    )
    if logged_steps:
        print(f"    快路径 {fast_steps}/{logged_steps} ({fast_steps / logged_steps:.1%})，平均每步 {active_sec / logged_steps:.2f}s（含动作等待）")
    if local_call_seconds:
        print(f"    主模型成功调用 {len(local_call_seconds)} 次，中位 {median(local_call_seconds):.2f}s")
    if skip_pair_seconds:
        print(f"    SKIP + 确认连续实机动作 {len(skip_pair_seconds)} 组，中位 {median(skip_pair_seconds):.2f}s")
    return run_status


if __name__ == "__main__":
    sys.exit(main())
