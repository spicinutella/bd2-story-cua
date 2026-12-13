"""
guardrails.py — 防卡死护栏、可视化落点标注、求助包导出与 macOS 人工接管提醒。

职责：
1. 计算相邻帧的 64x36 灰度均方误差（MSE），识别画面是否停滞；
2. 追踪近期点击坐标，防止模型反复点同一无效位置陷入死循环；
3. 每步输出带准星标注的调试图（本地红色准星、DeepSeek 专家蓝色准星）及 trace.jsonl；
4. 触发人工接管时保存 `runs/latest_help.png` 与 `runs/latest_help.json`，并弹 macOS 系统通知与提示音。
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Deque, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

from config import ActionDecision, CUAConfig
from controller import norm_to_pixel


def compute_frame_mse(img_a: Image.Image, img_b: Image.Image) -> float:
    """
    将两张图像缩放到 64x36 灰度图后计算均方误差（MSE）。
    值越小表示两帧画面越接近；完全静止的画面 MSE 通常接近 0~5。
    """
    size = (64, 36)
    arr_a = np.asarray(img_a.convert("L").resize(size, Image.Resampling.BILINEAR), dtype=np.float32)
    arr_b = np.asarray(img_b.convert("L").resize(size, Image.Resampling.BILINEAR), dtype=np.float32)
    return float(np.mean((arr_a - arr_b) ** 2))


def detect_puzzle_feedback_bubble(
    before_img: Image.Image,
    after_img: Image.Image,
) -> Optional[Tuple[str, Tuple[int, int]]]:
    """
    通过点击 (683,785) 前后两帧的色彩差分，检测 BD2 机关激活后瞬间弹出的反馈气泡：
    - `"green_circle"`：发绿光的白色气泡 + 绿色圆圈 ⭕（形似绿眼睛），代表机关激活成功！
    - `"red_cross"`：发红光的错误反馈气泡 ❌，代表点错且机关已重置。

    使用前后帧差分（after 中新出现且 before 中没有的纯绿/纯红像素）并结合周围亮白色气泡核验证，
    可彻底避免被背景绿树、绿矿石、角色血条误触发。

    返回：
        ("green_circle" | "red_cross", (x_norm, y_norm)) 或 None（未检测到）。
    """
    size = (640, 360)
    bef = np.asarray(before_img.convert("RGB").resize(size, Image.Resampling.BILINEAR), dtype=np.int16)
    aft = np.asarray(after_img.convert("RGB").resize(size, Image.Resampling.BILINEAR), dtype=np.int16)

    # 只检查游戏主体操作区（避开顶部货币栏与底部边缘按钮）
    y0, y1 = int(size[1] * 0.08), int(size[1] * 0.84)
    x0, x1 = int(size[0] * 0.03), int(size[0] * 0.97)
    b_roi = bef[y0:y1, x0:x1]
    a_roi = aft[y0:y1, x0:x1]

    # 1. 检测新出现的鲜艳纯绿色圆环像素（实测绿圈 ⭕ 均值 RGB ≈ 80,159,82：G 显著高于 R 和 B，且不是青蓝色）
    def _green_ring_mask(arr: np.ndarray) -> np.ndarray:
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        return (g >= 135) & ((g - r) >= 40) & ((g - b) >= 40) & (r <= 140) & (b <= 140)

    new_green = _green_ring_mask(a_roi) & (~_green_ring_mask(b_roi))
    green_count = int(new_green.sum())
    if green_count >= 35:
        ys, xs = np.where(new_green)
        # 检查绿环紧凑包围盒内是否存在对应的亮白/淡绿气泡底色（排除零散特效噪点）
        by0, by1 = max(0, int(ys.min()) - 10), min(a_roi.shape[0], int(ys.max()) + 10)
        bx0, bx1 = max(0, int(xs.min()) - 10), min(a_roi.shape[1], int(xs.max()) + 10)
        patch = a_roi[by0:by1, bx0:bx1]
        pr, pg, pb = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
        bright_core = int(((pg >= 185) & (pr >= 165) & (pb >= 155) & (pg >= pr)).sum())
        if bright_core >= 50:
            cx_norm = int(round(((float(xs.mean()) + x0) / size[0]) * 1000))
            cy_norm = int(round(((float(ys.mean()) + y0) / size[1]) * 1000))
            return "green_circle", (cx_norm, cy_norm)

    # 2. 检测新出现的鲜红错误叉号像素 ❌（并校验亮白气泡底色）
    def _red_cross_mask(arr: np.ndarray) -> np.ndarray:
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        return (r >= 170) & ((r - g) >= 65) & ((r - b) >= 65) & (g <= 125) & (b <= 125)

    new_red = _red_cross_mask(a_roi) & (~_red_cross_mask(b_roi))
    if int(new_red.sum()) >= 35:
        ys, xs = np.where(new_red)
        by0, by1 = max(0, int(ys.min()) - 10), min(a_roi.shape[0], int(ys.max()) + 10)
        bx0, bx1 = max(0, int(xs.min()) - 10), min(a_roi.shape[1], int(xs.max()) + 10)
        patch = a_roi[by0:by1, bx0:bx1]
        pr, pg, pb = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
        bright_core = int(((pr >= 185) & (pg >= 165) & (pb >= 165)).sum())
        if bright_core >= 50:
            cx_norm = int(round(((float(xs.mean()) + x0) / size[0]) * 1000))
            cy_norm = int(round(((float(ys.mean()) + y0) / size[1]) * 1000))
            return "red_cross", (cx_norm, cy_norm)

    return None


_WALK_GRACE_SEC = 15.0
_EXPLORE_RETRY_SEC = 4.0
_EXPLORE_TIMEOUT_SEC = 15.0
# 这些按钮都有同帧文字核实。只对它们等待响应，不放宽普通模型坐标的限制。
EXPLORATION_BUTTONS = {
    "explore_auto": "自动进行", "explore_accept": "领取探索",
    "explore_go": "立刻前往", "explore_guide": "前往游戏卡珍藏集",
    "explore_cancel_replay": "取消再次挑战", "explore_packs": "打开游戏卡",
    "explore_story_tab": "剧情游戏卡", "explore_next_pack": "下一章",
}


def _explore_feedback(frame):
    """探索详情加载期间底部按钮仍然可见。只看中央转圈和任务标题，忽略立绘动画。"""
    if frame is None:
        return None, False
    if frame.size != (1280, 720):
        frame = frame.resize((1280, 720), Image.Resampling.BILINEAR)
    # 右侧标题不含头像、任务图标或奖励数字。文字太少时不凭空认定换了任务。
    title = np.asarray(frame.crop((727, 143, 1120, 173)).convert("L")) > 180
    # 实机转圈半径约 15 像素。白弧要比内外侧都亮，避免把立绘里的白色当成加载。
    tile = np.asarray(frame.crop((618, 258, 662, 302)).convert("RGB")).min(axis=2)
    y, x = np.ogrid[:44, :44]
    radius = np.hypot(x - 21.5, y - 21.5)
    ring = tile[(radius >= 13) & (radius < 17)]
    edge = max(tile[(radius >= 8) & (radius < 12)].mean(), tile[(radius >= 18) & (radius < 22)].mean())
    loading = (ring > 190).sum() >= 24 and ring.mean() > edge + 22
    return title if title.sum() >= 80 else None, loading


def _minimap_geometry(minimap):
    """仅使用本帧已确认的大小两种小地图，拒绝把任务栏、地面当成地图。"""
    if (not isinstance(minimap, (tuple, list)) or len(minimap) != 2
            or not all(type(n) in (int, float) and 0 < n < 1000 for n in minimap)):
        return None
    center = minimap[0] * 1.28, minimap[1] * .72
    for x, y, radius in ((211, 182, 94), (165, 138, 54)):
        if math.dist(center, (x, y)) <= 4:
            return x, y, radius
    return None


def is_ground_walk(decision, minimap=None, in_puzzle=False):
    """仅对已约束的收集走位或有小地图证据的普通地面移动延长观察时间。"""
    if (in_puzzle or decision.action != "click" or decision.x is None or decision.y is None
            or not (270 <= decision.x <= 716 and 245 <= decision.y <= 725)):
        return False
    if decision.scene == "collection":
        return decision.fast_path_rule == "collect_walk"
    if (decision.scene not in ("quest_map", "field") or decision.fast_path_rule
            or not _minimap_geometry(minimap)):
        return False
    # 常规模式下的中央坐标也可能是确认弹窗、物件或任务文字，不能只凭坐标放行。
    text = decision.thought or ""
    if re.search(r"确认|同意|购买|钻石|商店|支付|复活|对话|弹窗|按钮|文字条|机关|解谜|战斗|"
                 r"宝箱|手掌|交互槽|互动|技能|任务栏|confirm|buy|battle|puzzle|button", text, re.I):
        return False
    return bool(re.search(r"地面|空地|走位|向[前后左右上下].{0,4}(?:走|移动)|步行|走近|"
                          r"\b(?:walk|ground|move toward)\b", text, re.I))


def _minimap_roads(frame, minimap):
    """保留小地图的浅色道路，去掉中心头像、外框和闪烁的彩色标志。"""
    geometry = _minimap_geometry(minimap)
    if frame is None or not geometry:
        return None
    x, y, radius = geometry
    sx, sy = frame.width / 1280, frame.height / 720
    box = ((x-radius)*sx, (y-radius)*sy, (x+radius)*sx, (y+radius)*sy)
    crop = frame.crop(box).convert("RGB").resize((96, 96), Image.Resampling.BILINEAR)
    rgb = np.asarray(crop)
    dy, dx = np.ogrid[-48:48, -48:48]
    r2 = dx**2 + dy**2
    roads = (rgb.min(axis=2) > 107) & (np.ptp(rgb, axis=2) < 55)
    roads &= (r2 < 48**2) & (r2 > (12 if radius == 54 else 7)**2)
    if 175 <= roads.sum() <= 5600:
        return radius, roads
    return None


def minimap_displacement(before, after):
    """平移对齐道路，给出与卷动方向相反的角色位移，单位为原始小地图像素。"""
    if before is None or after is None or before[0] != after[0]:
        return None
    a, b = before[1], after[1]
    # 频域互相关一次比较所有方向。补零防止把边缘卷回对侧产生假匹配。
    shape = (192, 192)
    left = np.fft.rfft2(a, s=shape, axes=(0, 1))
    right = np.fft.rfft2(b, s=shape, axes=(0, 1))
    overlap = 2 * np.fft.irfft2(left * right.conj()) / (a.sum() + b.sum())
    y, x = np.unravel_index(overlap.argmax(), overlap.shape)
    distance = math.hypot(min(x, shape[1]-x), min(y, shape[0]-y))
    if 3 <= distance <= 36 and overlap[y, x] >= .74 and overlap[y, x] - overlap[0, 0] >= .10:
        scale = before[0]/48
        return ((int(x)+96)%192-96)*scale, ((int(y)+96)%192-96)*scale
    return None


def _roads_moved(before, after):
    """明暗变化或地图缩放不能证明位移。"""
    return minimap_displacement(before, after) is not None


class StuckGuardrail:
    """
    两级防卡死护栏：
    - 轻度卡死（达到 `stuck_escalate_steps`）：建议升级请教 DeepSeek 专家；
    - 重度卡死（达到 `stuck_pause_steps` 或反复点击同一点达上限）：强制暂停交给人工。
    """

    def __init__(self, config: CUAConfig, *, clock=time.monotonic) -> None:
        self.config = config
        self._clock = clock
        self._reset_walk()
        self._reset_explore()
        self._prev_img: Optional[Image.Image] = None
        self.stuck_steps: int = 0
        # 仅记录最近若干次 click / long_press 的归一化坐标
        self._recent_clicks: Deque[Tuple[float, float]] = deque(
            maxlen=max(1, config.max_same_click_repeats)
        )
        # 战斗和结算共用右下角槽位，只有实际识别出的按钮/回合变化才开始重新计数。
        self._last_battle_button: Optional[str] = None

    def _reset_explore(self):
        self._explore_rule = None
        self._explore_since = self._explore_last = self._explore_title = None
        self._explore_attempts = 0

    def pace_exploration(self, decision: ActionDecision) -> ActionDecision:
        """同一个探索按钮等待重读不算点击，切换到下个弹窗或任务时立刻响应。"""
        rule = decision.fast_path_rule
        if decision.source != "fast_path" or rule not in EXPLORATION_BUTTONS or decision.action != "click":
            return decision
        now = self._clock()
        label = EXPLORATION_BUTTONS[rule]
        if rule != self._explore_rule:
            self._reset_explore()
        title, loading = _explore_feedback(self._prev_img) if rule == "explore_auto" else (None, False)
        old = self._explore_title
        if (not loading and old is not None and title is not None
                and (old ^ title).sum() > .45 * (old | title).sum()):
            # 同一个右下按钮可以连续推进不同任务，任务标题确实改变才释放旧的点击历史。
            self._reset_explore()
            self._recent_clicks.clear()
            self.stuck_steps = 0
        if self._explore_since is None:
            self._explore_rule = rule
            self._explore_since = now
        if self._explore_title is None:
            self._explore_title = title
        elapsed = now - self._explore_since
        if elapsed >= _EXPLORE_TIMEOUT_SEC:
            reason = f"「{label}」已等待 {elapsed:.0f} 秒，任务仍未推进（点击 {self._explore_attempts} 次），请检查网络或游戏画面"
            return ActionDecision(scene=decision.scene, source="guardrail", action="pause_for_human",
                                  fast_path_rule="explore_timeout", thought=reason, pause_reason=reason)
        # 首次及时点击。转圈时只等待；未响应最多补点一次，且必须重新识别到按钮。
        if (loading or self._explore_attempts >= 2
                or self._explore_last is not None and now - self._explore_last < _EXPLORE_RETRY_SEC):
            message = "探索加载中" if loading else f"等待「{label}」响应"
            return ActionDecision(scene=decision.scene, source="fast_path", action="wait", wait_sec=.8,
                                  confidence=.99, fast_path_rule=f"{rule}_wait",
                                  thought=f"{message}，稍后复查任务和按钮（已等 {elapsed:.1f} 秒）")
        self._explore_last = now
        self._explore_attempts += 1
        return decision

    def _reset_walk(self):
        # 单独记录地面动作。检查地图和原地等待不应重置走位失败的计时。
        self._last_ground = False
        self._walk_since = self._target_since = None
        self._walk_target = self._walk_roads = None
        self._walk_count = 0

    def confirm_map_movement(self):
        """大地图确认角色有位移。按钮与战斗历史独立保留。"""
        self._reset_walk()

    def _check_walk(self, decision, minimap):
        now = self._clock()
        roads = _minimap_roads(self._prev_img, minimap)
        if self._walk_since is None or _roads_moved(self._walk_roads, roads):
            self._reset_walk()
            self._walk_since = now
            self.stuck_steps = 0
        if self._walk_roads is None:
            self._walk_roads = roads
        point = (decision.x, decision.y)
        if not self._walk_target or math.dist(point, self._walk_target) > self.config.same_click_radius_norm:
            self._walk_target = point
            self._target_since = now
            self._walk_count = 0
        self._walk_count += 1
        self._last_ground = True
        return (self._walk_count >= max(2, self.config.max_same_click_repeats)
                and now - self._target_since >= _WALK_GRACE_SEC)

    def reset(self) -> None:
        """人工接管并按回车恢复后，清空停滞计数与历史点击缓存。"""
        self._prev_img = None
        self.stuck_steps = 0
        self._recent_clicks.clear()
        self._last_battle_button = None
        self._reset_walk()
        self._reset_explore()

    def observe_frame(self, pil_img: Image.Image, last_action: str = "") -> Tuple[str, float]:
        """
        记录新的一帧并评估画面停滞状态。

        参数：
            pil_img: 当前帧
            last_action: 上一步动作（若上一步是 wait，例如等待自动战斗，不计为异常停滞）

        返回：
            (状态: "ok" | "escalate" | "pause", 当前帧与上一帧的 MSE)
        """
        if self._prev_img is None:
            self._prev_img = pil_img.copy()
            return "ok", 999.0

        mse = compute_frame_mse(self._prev_img, pil_img)
        self._prev_img = pil_img.copy()

        # 上一步如果本来就是在等待自动战斗或加载，则不累加停滞计数
        if last_action == "wait":
            return "ok", mse

        # 角色移动前常有数帧停顿。仅上一动作确为地面点击才延后静帧判断。
        if (last_action == "click" and self._last_ground
                and self._clock() - self._walk_since < _WALK_GRACE_SEC):
            self.stuck_steps = 0
            return "ok", mse

        if mse < self.config.stuck_mse_threshold:
            self.stuck_steps += 1
        else:
            self.stuck_steps = 0
            # 注意：不要在这里清空 `_recent_clicks`！
            # 雨天/屏障闪电流等背景特效会让静止画面的 MSE 达到 40~90，
            # 保留 `_recent_clicks` 才能在有特效的地图中准确抓出“原地连点 3 次同一点”死循环。

        if self.stuck_steps >= self.config.stuck_pause_steps:
            return "pause", mse
        if self.stuck_steps >= self.config.stuck_escalate_steps:
            return "escalate", mse
        return "ok", mse

    def check_repeated_click(self, decision: ActionDecision, battle_turn: Optional[int] = None,
                             *, minimap=None, in_puzzle=False) -> bool:
        """
        检查本次点击是否与最近多次点击几乎重合（陷入原地连点死循环）。
        返回 True 表示触发重复点击告警。

        注意：在 `dialogue`（剧情对话）场景下，连续多次点击屏幕中下同一位置翻页本就是正常操作，
        只要画面在持续推进（`stuck_steps < 2`）绝不误判为死循环。
        """
        self._last_ground = False
        if decision.action not in ("click", "long_press"):
            return False
        if decision.x is None or decision.y is None:
            return False

        # 奖励、战斗等新操作结束上一轮探索。单纯等待或漏读一帧不重置期限。
        if decision.source != "fast_path" or decision.fast_path_rule not in EXPLORATION_BUTTONS:
            self._reset_explore()

        if battle_turn is None and is_ground_walk(decision, minimap, in_puzzle):
            self._recent_clicks.clear()
            return self._check_walk(decision, minimap)
        if decision.scene != "collection" or decision.fast_path_rule not in ("collect_minimap", "collect_back"):
            self._reset_walk()

        # 剧情对话翻页只要画面没真卡死，允许连续点同一区域推进下一句
        if decision.scene == "dialogue" and self.stuck_steps < 2:
            self._recent_clicks.clear()
            return False

        # 探索、开战、回合和结算共用右下槽位。只有已识别的操作发生变化才重新计数。
        # 普通等待、动画变化、OCR 漏读均保留历史，避免无效连点通过等一帧绕开。
        button = None
        if battle_turn is not None:
            button = f"TURN.{battle_turn} BATTLE"
        elif decision.source == "fast_path" and decision.fast_path_rule in ("explore_auto", "explore_battle", "victory_leave"):
            button = decision.fast_path_rule
        if button is not None and button != self._last_battle_button:
            self._recent_clicks.clear()
            self._last_battle_button = button

        pt = (float(decision.x), float(decision.y))
        self._recent_clicks.append(pt)

        if len(self._recent_clicks) < self.config.max_same_click_repeats:
            return False

        # 判断最近 max_same_click_repeats 次点击是否全部落在同一小半径内
        ref_x, ref_y = self._recent_clicks[-1]
        for old_x, old_y in self._recent_clicks:
            dist = math.hypot(old_x - ref_x, old_y - ref_y)
            if dist > self.config.same_click_radius_norm:
                return False
        return True


def draw_annotated_image(
    pil_img: Image.Image,
    decision: ActionDecision,
    step_idx: int,
) -> Image.Image:
    """
    在游戏截图副本上绘制落点准星与顶部状态栏，方便人工复盘模型瞄准精度。
    - 本地 Qwen4 决策：红色准星
    - DeepSeek 专家决策：蓝色准星
    - OCR 快路径 / 护栏：绿色标记
    """
    canvas = pil_img.copy().convert("RGB")
    draw = ImageDraw.Draw(canvas)
    w, h = canvas.size

    # 根据决策来源区分准星颜色
    color_map = {
        "local": (255, 59, 48),  # 红
        "deepseek_expert": (10, 132, 255),  # 蓝
        "fast_path": (52, 199, 89),  # 绿
        "guardrail": (255, 159, 10),  # 橙
    }
    color = color_map.get(decision.source, (255, 59, 48))

    # 靠近顶部的返回键与 SKIP 需完整可见，校准时不要用文字条覆盖目标。
    near_top = any(y is not None and y * h / 1000 < 64 for y in (decision.y, decision.y2))
    banner_top = max(0, h - 35) if near_top else 0
    draw.rectangle([(0, banner_top), (w, banner_top + 34)], fill=(18, 18, 22))
    banner = (
        f"Step {step_idx:03d} | src={decision.source} | scene={decision.scene} | "
        f"act={decision.action} | conf={decision.confidence:.2f}"
    )
    if decision.x is not None and decision.y is not None:
        banner += f" | norm=({int(decision.x)},{int(decision.y)})"
    draw.text((12, banner_top + 10), banner, fill=(245, 245, 245))

    # 若包含目标点，绘制双圈十字准星
    if decision.action in ("click", "long_press", "swipe") and (
        decision.x is not None and decision.y is not None
    ):
        px, py = norm_to_pixel(decision.x, decision.y, w, h)
        r = max(14, int(min(w, h) * 0.02))
        draw.ellipse([(px - r, py - r), (px + r, py + r)], outline=color, width=4)
        draw.line([(px - r - 10, py), (px + r + 10, py)], fill=color, width=3)
        draw.line([(px, py - r - 10), (px, py + r + 10)], fill=color, width=3)

        # 如果是滑动操作，连线标出起点到终点
        if (
            decision.action == "swipe"
            and decision.x2 is not None
            and decision.y2 is not None
        ):
            px2, py2 = norm_to_pixel(decision.x2, decision.y2, w, h)
            draw.line([(px, py), (px2, py2)], fill=color, width=4)
            draw.ellipse(
                [(px2 - 8, py2 - 8), (px2 + 8, py2 + 8)],
                fill=color,
                outline=(255, 255, 255),
                width=2,
            )

    return canvas


class RunLogger:
    """管理单次运行的调试截图（支持滚动清理旧图）、JSONL 轨迹日志与最新求助包导出。"""

    def __init__(self, runs_root: Path, keep_recent_screenshots: int = 50, *, dry_run=False) -> None:
        self.runs_root = runs_root
        # 仅保留最近 N 步截图（0 或负数表示不自动删除），避免长时间挂机撑爆磁盘
        self.keep_recent_screenshots = int(keep_recent_screenshots)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.run_dir = runs_root / ts
        # 快速热修、并行干跑可能处于同一秒；独占新目录，避免轨迹和热修请求串线。
        runs_root.mkdir(parents=True, exist_ok=True)
        suffix = 0
        while True:
            try:
                self.run_dir.mkdir()
                break
            except FileExistsError:
                suffix += 1
                self.run_dir = runs_root / f"{ts}_{suffix:02d}"
        self.trace_path = self.run_dir / "trace.jsonl"
        # 并行校准时，干跑求助包只放在本轮目录，不覆盖玩家实际暂停时的截图。
        self.help_dir = self.run_dir if dry_run else runs_root
        # 按写入顺序记录已保存的截图路径，用于 O(1) 滚动删除 50 步以前的旧图
        self._saved_images: Deque[Path] = deque()

    def _prune_old_screenshots(self) -> int:
        """
        删除超出 `keep_recent_screenshots` 窗口的早期截图文件，返回本次删除张数。
        """
        if self.keep_recent_screenshots <= 0:
            return 0
        deleted = 0
        while len(self._saved_images) > self.keep_recent_screenshots:
            old_path = self._saved_images.popleft()
            try:
                if old_path.exists():
                    old_path.unlink()
                    deleted += 1
            except OSError:
                pass
        return deleted

    def save_step_image(
        self,
        step_idx: int,
        pil_img: Image.Image,
        decision: ActionDecision,
    ) -> Path:
        """在执行动作前保存原始分辨率的落点，按实际写入的图片数滚动清理。"""
        annotated = draw_annotated_image(pil_img, decision, step_idx)
        img_path = self.run_dir / f"step_{step_idx:03d}.jpg"
        annotated.save(img_path, format="JPEG", quality=85)
        self._saved_images.append(img_path)
        self._prune_old_screenshots()
        return img_path

    def append_step_trace(
        self,
        step_idx: int,
        decision: ActionDecision,
        timings: dict[str, float],
        mse: float,
        img_path: Optional[Path],
        action_status: str = "",
    ) -> None:
        """每次决策都留一条轨迹。纯等待步省略截图时，image 字段写入 JSON null。"""
        record = {
            "step": step_idx,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "mse": round(mse, 2),
            "timings": {k: round(v, 3) for k, v in timings.items()},
            "image": str(img_path) if img_path is not None else None,
            **decision.to_summary_dict(),
        }
        # 记录实机、模拟或中断状态，便于区分“提出动作”和“完成动作”。
        if action_status:
            record["action_status"] = action_status
        with self.trace_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def save_step(
        self,
        step_idx: int,
        pil_img: Image.Image,
        decision: ActionDecision,
        timings: dict[str, float],
        mse: float,
        save_image: bool = True,
    ) -> Optional[Path]:
        """兼容原有调用方式。关闭截图时仅追加轨迹，不绘图或挤占截图窗口。"""
        img_path = self.save_step_image(step_idx, pil_img, decision) if save_image else None
        self.append_step_trace(step_idx, decision, timings, mse, img_path)
        return img_path

    def save_help_bundle(
        self,
        pil_img: Image.Image,
        reason: str,
        history: list[dict],
        guide_notes: str,
    ) -> Tuple[Path, Path]:
        """
        保存固定路径的求助包（latest_help.png + latest_help.json），
        方便用户随时在对话中让我直接读取截图和上下文协同排障。
        """
        img_path = self.help_dir / "latest_help.png"
        json_path = self.help_dir / "latest_help.json"
        pil_img.save(img_path, format="PNG")
        payload = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "reason": reason,
            "guide_notes": guide_notes,
            "recent_history": history[-8:],
            "screenshot": str(img_path),
        }
        json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return img_path, json_path


def notify_human(title: str, message: str) -> None:
    """
    发送 macOS 系统横幅通知并播放轻微提示音（静默忽略非 GUI 环境异常）。
    """
    safe_title = title.replace('"', '\\"')
    safe_msg = message.replace('"', '\\"')[:160]
    try:
        subprocess.run(
            [
                "osascript",
                "-e",
                f'display notification "{safe_msg}" with title "{safe_title}"',
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except Exception:  # noqa: BLE001
        pass

    sound_file = Path("/System/Library/Sounds/Glass.aiff")
    if sound_file.exists():
        try:
            subprocess.Popen(
                ["afplay", str(sound_file)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:  # noqa: BLE001
            pass
