"""高频剧情动作的本地像素、模板及 OCR 识别。坐标统一归一化到 [0, 1000]。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageFilter

from config import ActionDecision


def is_black_transition_frame(bgr_img: np.ndarray) -> bool:
    """按 16 像素间隔采样；残留清晰 HUD 的夜景交给模型检查。"""
    small = bgr_img[::16, ::16]
    if not small.size or small.mean() >= 14 or small.std() >= 18:
        return False
    # 微小的压缩噪点允许通过，能辨认的亮色界面元素则保留给下游。
    return np.mean(small.max(axis=2) >= 72) < 0.001


def _pale_button_row(img: np.ndarray, x_samples: tuple[int, ...], top: int, bottom: int) -> Optional[int]:
    """用多个水平采样点寻找浅色按钮底，只用于决定是否投入 OCR。"""
    rows = img[top:bottom:2, x_samples, :]
    minima = rows.min(axis=(1, 2))
    uniform = (minima > 165) & ((rows.max(axis=(1, 2)) - minima) < 40)
    # 至少连续三行满足底色条件，单个高光/粒子不能触发此预筛。
    indices = np.flatnonzero(uniform[:-2] & uniform[1:-1] & uniform[2:])
    return top + int(indices[0]) * 2 if indices.size else None


def _field_alert_is_lit(img: np.ndarray) -> bool:
    """在 1280×720 副本中核对交互槽的白气泡、深色竖笔、间隙和圆点。"""
    bubble = img[555:574, 860:886]
    sides = bubble[:, [3, 20]].min(axis=2)
    stroke = bubble[1:10, 12].max(axis=1)
    return bool(np.mean(sides > 175) > 0.9 and stroke.mean() < 105
                and bubble[13, 12].min() > 165 and bubble[16, 12].max() < 110)


def _marked_name(img, item) -> bool:
    """独立确认 OCR 名称左侧有金色菱形，且菱形位于深色互动条上。"""
    if not item or not item.box or item.score < 0.85 or not re.search(r"[\u3400-\u9fff]{2,}", item.text):
        return False
    x, y, _, h = item.box
    if not 13 <= h <= 34 or x < 38:
        return False
    cy = y + h // 2
    badge = img[cy-9:cy+10, x-34:x-5].astype(np.int16)
    blue, green, red = badge.transpose(2, 0, 1)
    gold = (red > 165) & (green > 125) & (red - blue > 75) & (green - blue > 40)
    # 菱形横轴比上下端宽。两侧暗底排除散落的世界标记与金色场景高光。
    widths = gold.sum(axis=1)
    return bool(8 <= np.median(widths[7:12]) <= 23
                and widths[7:12].mean() > widths[[0, 1, -2, -1]].mean() + 3
                and np.median(badge[:, [0, -1]]) < 122)


# 主线左边的章节徽标可能被 OCR 读成圈号、罗马数字或 O。
_QUEST_HEADING = re.compile(r"[0O①-⑳Ⅰ-Ⅻ]?(?:主线|主線)(?:任务|任務)?", re.I)


def _is_quest_title_line(text: str) -> bool:
    """清除标点、货币计数与孤立的栏目名，保留中英文标题和带数字的章节名。"""
    if not any(ch.isalpha() for ch in text):
        return False
    compact = re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE)
    return not (_QUEST_HEADING.fullmatch(compact) or re.fullmatch(r"[0O]?(?:任务|任務|MainQuest)", compact, re.I))


def _quest_tracker_from_lines(items, w: int, h: int) -> tuple[str, Optional[tuple[float, float]]]:
    """标题行和目标行的几何关系只使用同一次识别得到的坐标。"""
    sx, sy = w / 1280.0, h / 720.0
    headings, objectives, texts = [], [], []
    for item in items:
        text = str(getattr(item, "text", "") or "").strip()
        box = getattr(item, "box", None)
        score = float(getattr(item, "score", 0) or 0)
        if _is_quest_title_line(text):
            texts.append(text)
            if box and score >= 0.85 and len(text) >= 2 and text not in {"确认", "確認", "取消", "返回", "离开", "離開"}:
                objectives.append(box)
        elif box and score >= 0.65 and _QUEST_HEADING.fullmatch(text):
            headings.append(box)
    # 栏目可能缺失或被截掉。这时保留攻略检索文字，但不纠正任何点击坐标。
    label = " ".join(texts)
    if len(headings) != 1:
        return label, None
    hx, hy, _, hh = headings[0]
    children = [box for box in objectives if abs(box[0]-hx) <= 28*sx
                and hy+hh/2 <= box[1] <= hy+hh+18*sy and box[0]+box[2] < 1188*sx]
    if len(children) != 1:
        return label, None
    x, y, bw, bh = children[0]
    return label, (round((x + bw / 2) * 1000 / w, 1), round((y + bh / 2) * 1000 / h, 1))


DEFEAT_WORDS = ["战斗失败", "戰鬥失敗", "DEFEAT", "挑战失败", "挑戰失敗"]


def _auto_wait() -> ActionDecision:
    """已确认正在自动战斗时只等待，不触碰战斗控件。"""
    return ActionDecision(
        scene="battle_running", action="wait", wait_sec=2.5, confidence=0.99,
        thought="自动战斗中，等待结算", source="fast_path", fast_path_rule="auto_battle",
    )


def _defeat_pause(text: str) -> ActionDecision:
    """各套结算布局共同使用原有的战败暂停规则。"""
    return ActionDecision(
        scene="battle_result", action="pause_for_human", confidence=0.99,
        thought="本地 OCR 检测到战斗失败", pause_reason=f"检测到{text}，请调整站位或角色",
        source="fast_path", fast_path_rule="battle_defeat",
    )


class LocalOCRFastPath:
    """复用 MFABD2 随附的 MaaFramework 模板和 PaddleOCR 资源。"""

    def __init__(self, mfabd2_root: Path, enabled: bool = True, *,
                 enable_field_chests: bool = True, enable_quick_explore: bool = True) -> None:
        self.enabled = enabled
        self.enable_field_chests = enable_field_chests
        self.enable_quick_explore = enable_quick_explore
        self.ocr_dir = mfabd2_root / "resource" / "base" / "model" / "ocr"
        self.image_dir = mfabd2_root / "resource" / "base" / "image"
        self._resource = None
        self._tasker = None
        self._ready = False
        self._templates_ready = False
        self._chests_ready = False
        self._story_masks = {}  # 白色笔画和相邻背景只在加载模板时计算一次。
        self.init_error = ""

    def setup(self, raw_controller=None) -> bool:
        """模板库可选，缺图时保留 OCR；OCR 初始化失败时仍可识别纯黑帧。"""
        if not self.enabled:
            return False
        if not self.ocr_dir.exists():
            self.init_error = f"未找到 OCR 模型目录: {self.ocr_dir}"
            return False
        try:
            from maa.resource import Resource
            from maa.tasker import Tasker

            res = Resource()
            if not res.post_ocr_model(self.ocr_dir).wait().succeeded:
                self.init_error = "MaaFramework 加载 OCR 模型失败"
                return False
            # 部分旧版 MFABD2 仅附 OCR 或没有 post_image 接口，平滑退回 OCR。
            if self.image_dir.is_dir() and hasattr(res, "post_image"):
                try:
                    self._templates_ready = bool(res.post_image(self.image_dir).wait().succeeded)
                except Exception:
                    self._templates_ready = False
            if self._templates_ready:
                # 单独加载项目内的小尺寸箱体模板，继续使用同一个 Maa 识别器。
                chest_dir = Path(__file__).resolve().parent / "assets" / "field"
                if self.enable_field_chests and chest_dir.is_dir():
                    self._chests_ready = bool(res.post_image(chest_dir).wait().succeeded)
                for name in ("UI_Skip.png", "Talk_Status.png"):
                    try:
                        with Image.open(self.image_dir / name) as template:
                            white = np.asarray(template.convert("RGB")).min(axis=2) > 235
                    except OSError:
                        continue
                    # 在笔画周围取一圈局部背景，避开一像素的抗锯齿边缘。
                    mask = Image.fromarray(white.astype(np.uint8) * 255)
                    ring = ((np.asarray(mask.filter(ImageFilter.MaxFilter(9))) > 0)
                            & (np.asarray(mask.filter(ImageFilter.MaxFilter(3))) == 0))
                    if white.any() and ring.any():
                        self._story_masks[name] = white, ring
            tasker = Tasker()
            if not tasker.bind(res, raw_controller):
                self.init_error = "Tasker 绑定 Resource/Controller 失败"
                return False
            self._resource, self._tasker = res, tasker
            self._ready = True
            return True
        except Exception as exc:
            self.init_error = f"OCR 快路径初始化跳过: {exc}"
            return False

    def _recognize(self, img, kind, params):
        """Maa 的 TaskDetail 保存单次任务的识别节点；失败时不推测任何点击坐标。"""
        try:
            job = self._tasker.post_recognition(kind, params, img).wait()
            if not job.succeeded:
                return None
            detail = job.get()
            reco = detail.nodes[0].recognition if getattr(detail, "nodes", None) else detail
            if reco and reco.hit:
                best = reco.best_result
                box = getattr(best, "box", None)
                if box and len(box) == 4 and box[2] > 0 and box[3] > 0:
                    return best
        except Exception:
            # 资源版本不匹配、识别器断开等情况交由视觉模型继续处理。
            return None
        return None

    def _match_template(self, img, name, roi, threshold, *, order_by="Horizontal"):
        """按原版 1280×720 模板像素尺寸匹配，返回真实命中框。"""
        from maa.pipeline import JRecognitionType, JTemplateMatch

        params = JTemplateMatch(template=[name], roi=roi, threshold=[threshold], green_mask=True, order_by=order_by)
        return self._recognize(img, JRecognitionType.TemplateMatch, params)

    def _match_ocr(self, img, expected, roi, *, only_rec=False, threshold=0.65):
        """使用原文字框，避免识别节点没有坐标时错误点击屏幕中心。"""
        from maa.pipeline import JOCR, JRecognitionType

        params = JOCR(expected=expected, roi=roi, threshold=threshold, only_rec=only_rec)
        return self._recognize(img, JRecognitionType.OCR, params)

    @staticmethod
    def _click(scene, rule, label, box):
        """点击使用当前识别框中心，同一归一化坐标适用于缩放前的原始窗口。"""
        x, y, w, h = box
        return ActionDecision(
            scene=scene, action="click", thought=label,
            x=round((x + w / 2) * 1000 / 1280, 1), y=round((y + h / 2) * 1000 / 720, 1),
            confidence=0.99, source="fast_path", fast_path_rule=rule,
        )

    def _story_glyph(self, img, name, roi):
        """低门槛模板只提出候选位置；用白色笔画覆盖率和局部对比度验证图形。"""
        if name not in self._story_masks:
            return None
        hit = self._match_template(img, name, roi, 0.35, order_by="Score")
        if hit is None:
            return None
        x, y, w, h = hit.box
        white, ring = self._story_masks[name]
        tile = img[y:y+h, x:x+w].min(axis=2)
        if tile.shape != white.shape:
            return None
        ink = tile[white]
        if np.mean(ink >= 205) < 0.82 or ink.mean() - tile[ring].mean() < 42:
            return None
        return hit

    def _story_skip(self, img):
        """需要独立命中对话工具栏的眼睛图标；地图和抽卡也可能有快进箭头。"""
        if not self._templates_ready:
            return None
        skip = self._match_template(img, "UI_Skip.png", (850, 0, 420, 140), 0.72)
        eye = None
        if skip is not None:
            x, y, w, h = skip.box
            if np.mean(img[y:y+h, x:x+w].min(axis=2) > 175) >= 0.06:
                eye_roi = (max(0, x - 215), max(0, y - 16), 96, h + 32)
                eye = self._match_template(img, "Talk_Status.png", eye_roi, 0.76)
        if eye is None:
            # 移动镜头会改变按钮背后的场景。只在同一排找到形状吻合的两个明亮图标才放行。
            skip = self._story_glyph(img, "UI_Skip.png", (970, 0, 210, 115))
            if skip is None:
                return None
            x, y, _, _ = skip.box
            # 1280×720 工具栏上，两模板左边缘相距 182 像素，允许轻微偏移。
            eye = self._story_glyph(img, "Talk_Status.png", (x - 194, max(0, y - 8), 63, 57))
            if eye is None:
                return None
        if self._has_balance(img):
            return None
        return self._click("dialogue", "skip_icon", "本地模板命中明亮 SKIP 和剧情工具栏", skip.box)

    def _has_balance(self, img):
        """图标与右侧数字必须同时出现，水面高光不能单独判成货币栏。"""
        for currency in ("Currency/Gold.png", "Currency/Diamond.png"):
            icon = self._match_template(img, currency, (350, 8, 790, 68), 0.87)
            if icon is not None:
                ix, iy, iw, ih = icon.box
                balance_roi = (ix + iw, max(0, iy - 8), 108, ih + 16)
                if self._match_ocr(img, [r"^[0-9][0-9,.， ]*[万萬亿億KkMm]?$"], balance_roi, threshold=0.75):
                    return True
        return False

    def _cinematic_arrow_box(self, img):
        """在动画按钮槽里逐一验证三段笔画及其间隙，避免强光改变模板的最佳匹配位置。"""
        masks = self._story_masks.get("UI_Skip.png")
        if masks is None:
            return None
        white, ring = masks
        h, w = white.shape
        # 1280×720 基准下模板框中心约 (1055, 45)。仅容许缩放取整造成的小偏移。
        luminance = img[22:30+h, 1022:1030+w].min(axis=2)
        left, right = np.flatnonzero(white.any(axis=0))[[0, -1]]
        # 实心三角、折线、末端竖线分别需要足够的亮度和独立轮廓。
        offsets = (4, 3, 5, 2, 6, 1, 7, 0, 8)
        for dy in offsets:
            for dx in offsets:
                tile = luminance[dy:dy+h, dx:dx+w]
                if np.mean(tile[white] >= 210) < 0.94:
                    continue
                for region in (slice(left, left+12), slice(left+12, right-2), slice(right-2, right+4)):
                    ink = tile[:, region][white[:, region]]
                    background = tile[:, region][ring[:, region]]
                    if not ink.size or not background.size or ink.mean() - background.mean() < 38:
                        break
                else:
                    return 1022+dx, 22+dy, w, h
        return None

    def confirm_movie_skip(self, bgr_img, previous_image=None, *, recent_story=False):
        """全屏剧情动画只有跳过键。已确认的剧情上下文或连续动画帧提供独立佐证。"""
        if not self._ready or not self.enabled or not self._templates_ready:
            return None
        img = self._template_frame(bgr_img)
        box = self._cinematic_arrow_box(img)
        if box is None:
            return None
        if not recent_story:
            # 中途启动时，调用方还须先由模型识别为剧情并明确提出跳过。
            if previous_image is None:
                return None
            prev = self._template_frame(np.asarray(previous_image)[:, :, ::-1])
            prior_box = self._cinematic_arrow_box(prev)
            if prior_box is None or max(abs(box[i] - prior_box[i]) for i in (0, 1)) > 3:
                return None
            # 同一按钮固定在画面上，而中部影片确实在播放；静态菜单不能满足这一条件。
            delta = np.abs(img[90:630:16, 80:1200:16].astype(np.int16) - prev[90:630:16, 80:1200:16])
            if np.mean(delta.max(axis=2) > 20) < 0.15:
                return None
        # 地图、商店、抽卡和弹窗里的相似按钮不应接收剧情点击。
        if self._has_balance(img) or self._match_ocr(
            img, ["主线|主線|招募|抽卡|商店|兑换|兌換|取消|确认|確認|购买|購買|战斗失败|戰鬥失敗|DEFEAT|VICTORY"], (100, 60, 1140, 620)
        ):
            return None
        return self._click("dialogue", "cinematic_skip", "全屏剧情动画，点击独立跳过键", box)

    def dialogue_action(self, bgr_img, story_mode):
        """优先跳过；战斗剧情缺少眼睛图标时，用底部说话人和台词确认对话。"""
        if not self.enabled or not self._ready:
            return None
        img = self._template_frame(bgr_img)
        if story_mode == "skip":
            toolbar = self._story_skip(img)
            if toolbar is not None:
                return toolbar

        # 左下两行共用起笔位置。只有两行都亮起白字才做一次 OCR，遮暗的弹窗底图不会翻页。
        for band in (img[583:613, 215:300], img[614:645, 215:320]):
            if np.count_nonzero(band.min(axis=2) > 205) < 12:
                return None
        lines = [r for r in self._ocr_lines(img, (200, 573, 850, 105))
                 if r.box and r.score >= 0.80 and 211 <= r.box[0] <= 251 and r.text.strip()]
        speaker = next((r for r in lines if 580 <= r.box[1] <= 601 and len(r.text.strip()) <= 24), None)
        caption = next((r for r in lines if 609 <= r.box[1] <= 634), None)
        if speaker is None or caption is None or self._has_balance(img):
            return None
        if story_mode == "skip":
            # ▶▶| 是图标；沿用笔画模板定位，台词 OCR 已经提供了独立的剧情证据。
            arrow = self._cinematic_arrow_box(img)
            if arrow is not None:
                return self._click("dialogue", "skip_icon", "底部台词 OCR 已确认，点击快进", arrow)
        # 阅读模式或没有可用快进时，只点当前台词文字框翻一页。
        return self._click("dialogue", "dialogue_advance", "点击底部台词翻页", caption.box)

    def confirm_story_skip(self, bgr_img):
        """旧接口只返回本帧确认的跳过键。"""
        result = self.dialogue_action(bgr_img, "skip")
        return result if result is not None and result.fast_path_rule == "skip_icon" else None

    @staticmethod
    def _template_frame(bgr_img: np.ndarray) -> np.ndarray:
        """只缩放识别副本，让所有模板共享 MFABD2 的 1280×720 坐标系。"""
        if bgr_img.shape[:2] == (720, 1280):
            return bgr_img
        return np.asarray(Image.fromarray(bgr_img).resize((1280, 720), Image.Resampling.BILINEAR))

    def detect_interaction_hand(self, bgr_img: np.ndarray, *, node=None) -> Optional[tuple[float, float]]:
        """查找当前画面上已亮起的交互手形，仅提供给模型判读，不生成动作。"""
        if not self.enabled or not self._ready or not self._templates_ready or not bgr_img.size:
            return None
        img = self._template_frame(bgr_img)
        # 沿用 MFABD2 Collect_Navigation 的窄 ROI、绿幕和阈值，避免将空槽误认成手形。
        hit = (self._recognize(img, node.type, node.param) if node else
               self._match_template(img, "IcoHand.png", (828, 519, 91, 90), 0.90))
        if hit is None:
            return None
        x, y, w, h = hit.box
        # 相关系数对变暗不敏感；遮罩下未激活的图标不能提示模型交互。
        if np.mean(img[y:y+h, x:x+w].min(axis=2) > 175) < 0.12:
            return None
        return round((x + w / 2) * 1000 / 1280, 1), round((y + h / 2) * 1000 / 720, 1)

    def quick_exploration_action(self, bgr_img):
        """复核探索建议。优先检查前景弹窗，避免穿透遮罩点到底下的任务栏。"""
        if not self.enabled or not self._ready or not self.enable_quick_explore:
            return None
        img = self._template_frame(bgr_img)
        decision = (self._exploration_popup(img) or self._quick_explore_map(img)
                    or self._exploration_detail(img, allow_exploration=True, auto_battle=True))
        return self._check_exploration_defeat(img, decision)

    def _check_exploration_defeat(self, img, decision):
        # 结算覆盖层有时仍露出底层 HUD。快速识别和模型复核都优先检查战败。
        if decision is not None:
            defeat = self._match_ocr(img, DEFEAT_WORDS, (300, 8, 780, 372), threshold=0.35)
            if defeat is not None:
                return _defeat_pause(defeat.text)
        return decision

    def _exploration_guide(self, img):
        """通关后的指南是进度展示，等盖章结束后点击书外的实际入口。"""
        # 先用书页下半部的白底筛选。普通地图和战斗不需要多做 OCR。
        if img[393:568:60, 450:820:160].min() < 200:
            return None
        labels = {r.text.strip() for r in self._ocr_lines(img, (405, 74, 194, 318)) if r.score >= .90}
        if ("指南" not in labels or not labels.intersection({"主线探索", "主線探索"})
                or "完成" not in labels):
            return None
        # 转场时「极难」一栏尚在解锁，不能点击列表文字或页签。
        if _pale_button_row(img, (974, 1154), 622, 678) is not None:
            button = self._match_ocr(img, ["^前往游戏卡珍藏集$", "^前往遊戲卡珍藏集$"],
                                     (933, 602, 258, 91), threshold=.90)
            if button:
                return self._click("popup", "explore_guide", "主线通关指南，点击「前往游戏卡珍藏集」", button.box)
        return ActionDecision(scene="popup", action="wait", source="guardrail", wait_sec=.8,
                              thought="等待通关指南显示「前往游戏卡珍藏集」")

    def _exploration_popup(self, img):
        """只接受主线难度及快速探索两种免费弹窗。坐标来自右键的实时文字框。"""
        # 先采样两枚按钮的空白边缘，避免在普通行走和战斗画面增加 OCR 开销。
        start = _pale_button_row(img, (523, 611, 661, 756), 500, 557) is not None
        go = _pale_button_row(img, (475, 600, 677, 809), 408, 467) is not None
        if start == go:
            return None
        # 整窗只识别一次，保留完整战力数字，同时检查奖励区有无消费提示。
        roi = (436, 151, 400, 417) if start else (364, 263, 552, 205)
        lines = self._ocr_lines(img, roi)

        def hit(pattern, left, right, top, bottom):
            # 标题、按钮和战力各自限区。模糊或多个候选都不能授权点击。
            matches = [r for r in lines if r.box and r.score >= .86
                       and left <= r.box[0] + r.box[2]/2 <= right
                       and top <= r.box[1] + r.box[3]/2 <= bottom
                       and re.fullmatch(pattern, r.text.strip())]
            return matches[0] if len(matches) == 1 else None

        # 「再次挑战」会回到已经通关的普通难度。只在本帧明确说明没有奖励时取消。
        if start and hit(r"再次挑[战戰]任[务務]", 550, 730, 195, 235):
            cancel = hit("取消", 450, 625, 492, 530)
            if (cancel and hit(r"同意", 655, 830, 492, 530)
                    and hit(r".*不[会會][发發]放[奖獎][励勵].*", 440, 840, 338, 377)):
                return self._click("popup", "explore_cancel_replay", "已通关且重玩不发奖励，取消再次挑战", cancel.box)
            return ActionDecision(scene="popup", source="guardrail", action="wait", wait_sec=.8,
                                  thought="等待确认再次挑战提示与取消按钮，不重开已通关的任务")
        if start:
            # 只有领取新任务才需要验证目标难度和战力。
            difficulty = r"(?:[①②③ⅡⅢⅠI123]+\s*)?(?:困[难難]|[极極][难難]|超困[难難])[难難]度[?？]?"
            if not hit(difficulty, 560, 716, 168, 211):
                return None
            prompt = hit(r".*是否[开開]始主[线線]任[务務][?？]?", 460, 816, 212, 245)
            cancel = hit("取消", 510, 629, 514, 547)
            button = hit("[领領]取探索", 653, 768, 514, 547)
            label, rule = "领取探索", "explore_accept"
        else:
            if not hit("[进進]行快速探索", 554, 723, 266, 306):
                return None
            # 此处只打开探索界面，不切换难度。徽章会被读作「①普通难度」或单独的罗马数字，
            # 因此以标题、前往问句和左右两个按钮验证导航，不依赖难度副标题。
            prompt = hit(r".*是否前往快速探索界面[?？]?", 372, 900, 347, 393)
            cancel = hit("取消", 452, 624, 420, 454)
            button = hit("立刻前往", 656, 828, 420, 454)
            label, rule = "立刻前往", "explore_go"

        # 标题已确认但按钮模糊时短等复读，不能把同帧退给模型猜测落点。
        missing = [name for name, found in (("提示正文", prompt), ("取消", cancel), (label, button)) if not found]
        if any(re.search(r"消耗|支付|[购購][买買]|花[费費]|扣除", r.text) for r in lines):
            missing.append("免费条件")
        if missing:
            return ActionDecision(scene="popup", source="guardrail", action="wait", wait_sec=.8,
                                  thought=f"主线探索「{label}」未确认：{'、'.join(missing)}")
        if start:
            # 与详情页同样保留战力保护。先核实上下行标签，再分别读右边的数字。
            recommended = hit(r"推[荐薦][战戰][斗鬥]力", 451, 569, 259, 289)
            current = hit(r"[当當]前[战戰][斗鬥]力", 451, 569, 294, 324)
            number = r"[⚔×]?\s*(?:[1-9][0-9]{0,2}(?:[,，][0-9]{3})+|[1-9][0-9]*)"
            need = hit(number, 710, 815, 259, 289) if recommended else None
            have = hit(number, 710, 815, 294, 324) if current else None
            reason = "主线难度弹窗的战斗力未读清，请核对"
            if need and have and min(need.score, have.score) >= .90:
                actual, target = (int(re.sub(r"\D", "", r.text)) for r in (have, need))
                if actual >= target:
                    return self._click("popup", rule, f"战力 {actual} ≥ 推荐 {target}，点击「{label}」", button.box)
                reason = f"当前战力 {actual} 低于推荐 {target}，等待玩家决定是否开始主线"
            return ActionDecision(scene="popup", source="fast_path", action="pause_for_human", confidence=.99,
                                  fast_path_rule=rule, thought=reason, pause_reason=reason)
        return self._click("popup", rule, f"确认快速探索弹窗，点击「{label}」", button.box)

    def _quick_explore_map(self, img):
        """任务栏入口可能与宝箱同帧，主循环先处理宝箱再查入口。"""
        if _pale_button_row(img, (1020, 1040, 1194, 1205), 146, 185) is not None:
            button = self._match_ocr(img, ["^进行快速探索$", "^進行快速探索$"], (993, 143, 248, 50))
            if button and self._match_ocr(img, ["主线|主線"], (975, 85, 145, 44)):
                return self._click("quest_map", "quick_explore", "点击任务栏下的进行快速探索", button.box)
        return None

    def _finished_story(self, img, previous_rule):
        """已通关的主线只提供无奖励重玩。由该提示进入剧情卡栏，核对编号后换章。"""
        if not self._templates_ready:
            return None
        if previous_rule in ("explore_packs", "explore_story_tab"):
            # 不接管玩家自己打开的卡栏。复用寻宝的剧情标签、封面、编号和播放标记识别。
            from map_vision import _packs
            from map_collection import pack_targets
            from map_shelf_vision import verified_packs
            shelf = _packs(self, img)
            if shelf and shelf.get("story_selected") is False:
                x, y = shelf["story_tab"]
                return ActionDecision(scene="quest_map", action="click", x=x, y=y, confidence=.99,
                                      source="fast_path", fast_path_rule="explore_story_tab", thought="切换到剧情游戏卡")
            if shelf and shelf.get("story_selected") is True:
                cards, current = verified_packs(self, img, pack_targets(self, img))
                # 已完成极难的卡面下没有进度条。只接受明确写着可进行困难或极难的剧情卡，
                # 并按章号而非置顶顺序选择。未核实的中间章号不能当成已完成。
                labels = [r for r in self._ocr_lines(img, (34, 633, 1208, 36))
                          if r.box and r.score >= .90 and re.fullmatch(
                              r"[ⅡⅢ②③I23]*可[进進]行(?:困|[极極])[难難][难難]度", r.text.strip())]
                if current:
                    for chapter in range(current + 1, 21):
                        if chapter not in cards:
                            break
                        x, y = cards[chapter]
                        if any(abs(r.box[0] + r.box[2]/2 - x*1.28) < 40 for r in labels):
                            return ActionDecision(scene="quest_map", action="click", x=x, y=y, confidence=.99,
                                                  source="fast_path", fast_path_rule="explore_next_pack",
                                                  thought=f"第 {current} 章仅可重玩，进入有待挑战难度的第 {chapter} 章")
            return ActionDecision(scene="quest_map", action="wait", wait_sec=.8, source="guardrail",
                                  thought="等待核实剧情卡栏的当前章与下一章编号，不重玩已完成的主线")

        # 只有真正的主线重玩提示和同一帧亮起的游戏卡入口同时存在才会切换。
        if not self._match_template(img, "UI_QuickPack_GE.png", (476, 610, 170, 90), .85):
            return None
        if not self._match_ocr(img, ["^再次挑战主线任务$", "^再次挑戰主線任務$"], (995, 110, 201, 39), threshold=.92):
            return None
        from map_vision import _field
        field = _field(self, img)
        if field and field.get("pack_button") and not field.get("moving"):
            x, y = field["pack_button"]
            return ActionDecision(scene="quest_map", action="click", x=x, y=y, confidence=.99,
                                  source="fast_path", fast_path_rule="explore_packs",
                                  thought="主线仅可再次挑战，打开剧情卡栏查找下一章")
        return None

    def _exploration_detail(self, img, *, allow_exploration, auto_battle):
        """详情页匹配右下按钮原文和左下页面标识，战前再读同一帧的战力。"""
        if _pale_button_row(img, (995, 1011, 1144, 1154), 641, 690) is not None:
            labels = ["^战斗$", "^戰鬥$"]
            if allow_exploration:
                labels.extend(["^自动进行$", "^自動進行$"])
            button = self._match_ocr(img, labels, (979, 627, 210, 72), threshold=0.86)
            if button and self._match_ocr(img, ["^前往当前探索$", "^前往當前探索$"], (105, 630, 223, 67)):
                if button.text in ("自动进行", "自動進行"):
                    if allow_exploration and self.enable_quick_explore:
                        return self._click("quest_map", "explore_auto", "点击探索详情右下的自动进行", button.box)
                    return None
                # 只有两个战力标签及数字都可读时才比较。章节难度、角色立绘上的叉均不是开战依据。
                reason = "手动战斗模式，等待玩家开战"
                if auto_battle:
                    lines = self._ocr_lines(img, (670, 12, 439, 54))
                    header = ("".join(r.text for r in sorted(lines, key=lambda r: r.box[0]))
                              if all(r.score >= 0.90 and r.box for r in lines) else "")
                    number = r"([1-9][0-9]{0,2}(?:[,，][0-9]{3})+|[1-9][0-9]*)"
                    match = re.fullmatch(r"(?:当前战斗力|當前戰鬥力)\s*[⚔×]?\s*" + number
                                         + r"\s*[|｜]?\s*(?:推荐战斗力|推薦戰鬥力)\s*[⚔×]?\s*" + number, header.strip())
                    reason = "已识别战斗按钮，当前或推荐战斗力未读清，请核对"
                    if match:
                        current, recommended = (int(re.sub("[,，]", "", n)) for n in match.groups())
                        if current >= recommended:
                            return self._click("battle_prep", "explore_battle",
                                               f"战力 {current} ≥ 推荐 {recommended}，点击战斗", button.box)
                        reason = f"当前战力 {current} 低于推荐 {recommended}，等待玩家决定是否开战"
                return ActionDecision(scene="battle_prep", action="pause_for_human", confidence=0.99,
                                      source="fast_path", fast_path_rule="explore_battle", thought=reason, pause_reason=reason)
        return None

    def field_chest_action(self, img, recent_chest, *, field_confirmed=False):
        """只在可见主线地图上顺路拾取。先点箱体靠近，手掌亮起后才点交互。"""
        if not self.enable_field_chests or not self._chests_ready or recent_chest == "field_chest_open":
            return None
        from maa.pipeline import JRecognitionType, JTemplateMatch
        # 箱锁和箱盖在半尺寸仍有清晰纹理。排除顶栏、底栏，兼容移动中的镜头。
        small = np.asarray(Image.fromarray(img).resize((640, 360), Image.Resampling.BILINEAR))
        threshold = 0.72 if recent_chest else 0.85
        hit = self._recognize(small, JRecognitionType.TemplateMatch, JTemplateMatch(
            template=["FieldChestGold.png", "FieldChestMine.png"], threshold=[threshold, threshold],
            roi=(20, 48, 600, 263), order_by="Score"))
        if hit is None:
            return None
        x, y, w, h = hit.box
        if np.max(small[y:y+h, x:x+w]) < 120 or (not field_confirmed and self.read_quest_tracker(img)[1] is None):
            return None
        if recent_chest:
            # 走近后角色可能挡住部分箱体。用仍然可见的箱体和本帧手掌同时确认，避免点到 NPC。
            hand = self.detect_interaction_hand(img)
            if hand is None:
                if recent_chest == "field_chest_approach":
                    return ActionDecision(scene="quest_map", action="wait", wait_sec=0.6, confidence=0.99,
                                          source="fast_path", fast_path_rule="field_chest_wait", thought="等待走近宝箱后出现手掌")
                return None
            return ActionDecision(scene="quest_map", action="click", x=hand[0], y=hand[1], confidence=0.99,
                                  source="fast_path", fast_path_rule="field_chest_open", thought="已到宝箱旁，点手掌开箱")
        return self._click("quest_map", "field_chest_approach", "点可见的地图宝箱，走近拾取", (2*x, 2*y, 2*w, 2*h))

    def reward_action(self, bgr_img):
        """先关闭叠在奖励上的道具说明，再从右下空白退出整张奖励页。"""
        if not self.enabled or not self._ready:
            return None
        img = self._template_frame(bgr_img)
        # 说明层的 X 在面板内；模型曾反复瞄准它上方。仅在 X 明亮且有「拥有」行时使用。
        if self._templates_ready and np.count_nonzero(img[172:205, 985:1022].min(axis=2) > 190) >= 12:
            close = self._match_template(img, "equipclose.png", (970, 150, 78, 76), 0.91)
            if close and self._match_ocr(img, ["^拥有", "^擁有"], (249, 224, 266, 54)):
                return self._click("popup", "reward_detail_close", "关闭道具说明面板上的叉号", close.box)
        # 只有蓝色奖励带、标题和返回提示均存在时才点空白。奖励物品在中央，底边还有底层按钮。
        band = img[295, [26, 125, 980, 1190]].astype(int)
        if not np.all(band[:, 0] - band[:, 2] > 60):
            return None
        if (self._match_ocr(img, ["^REWARD$"], (525, 151, 225, 78)) and
                self._match_ocr(img, ["^点击画面即可返回$", "^點擊畫面即可返回$"], (496, 601, 283, 86))):
            return ActionDecision(scene="battle_result", action="click", x=900, y=800, confidence=0.99,
                                  source="fast_path", fast_path_rule="reward_dismiss", thought="点击奖励页右下空白返回")
        return None

    def check(self, bgr_img: np.ndarray, story_mode: str = "skip", *, allow_field_interaction=True,
              recent_story=False, allow_dialogue=True, allow_quick_explore=True,
              after_skip_confirm=False, recent_chest="", previous_rule="") -> Optional[ActionDecision]:
        """从纯像素和高频状态开始短路；每一次点击都需要同帧的界面证据。"""
        if not self.enabled or not bgr_img.size:
            return None
        if after_skip_confirm:
            # 跳过确认后的第一帧常为 RGB(22,22,22) 的灰色幕布，外围可能已露出少量 HUD。
            # 只在这一个动作边界短等一次；正常暗色地牢和后续静止帧走原来的判定。
            h, w = bgr_img.shape[:2]
            sample = bgr_img[h//9:7*h//8:max(1,h//60), w//18:17*w//18:max(1,w//106)]
            if sample.size and np.mean(np.all((sample >= 19) & (sample <= 25), axis=2)) > 0.94:
                return ActionDecision(scene="loading", action="wait", wait_sec=0.6, confidence=0.99,
                                      thought="跳过已确认，等待灰幕淡出", source="fast_path", fast_path_rule="skip_fade")
        if is_black_transition_frame(bgr_img):
            return ActionDecision(
                scene="dialogue", action="wait", wait_sec=0.6, confidence=0.99,
                thought="画面近乎全黑，等待转场", source="fast_path", fast_path_rule="black_transition",
            )
        if not self._ready:
            return None
        # Maa 模板以 1280×720 制作。仅缩放识别用副本，保持原始截图和游戏坐标系。
        img = self._template_frame(bgr_img)

        # 进入战斗后的灰黑加载页并非纯黑。核对中央原生标识，避免模型照着上一帧重复点战斗。
        sample = img[40:704:12, ::12]
        if (self._templates_ready and np.mean(np.all((sample >= 19) & (sample <= 25), axis=2)) > .98
                and self._match_template(img, "UI_loading_black.png", (501, 290, 266, 119), .88)):
            return ActionDecision(scene="loading", action="wait", wait_sec=.6, confidence=.99,
                                  source="fast_path", fast_path_rule="loading_logo", thought="已识别加载标志，等待转场")

        # 详情页没有地图宝箱，先读它的固定底栏，避免扫描整张战前立绘。
        # 探索快捷入口可独立关闭。已进入战前页时仍由战斗策略与战力校验决定是否开战。
        explore_shortcuts = self.enable_quick_explore and allow_quick_explore and allow_field_interaction and story_mode == "skip"
        detail = (self._exploration_popup(img) or self._exploration_guide(img)) if explore_shortcuts else None
        if detail is None:
            detail = self._exploration_detail(img, allow_exploration=explore_shortcuts, auto_battle=allow_quick_explore)
        if detail is not None:
            return self._check_exploration_defeat(img, detail)

        if allow_dialogue:
            dialogue = self.dialogue_action(img, story_mode)
            if dialogue is not None:
                return dialogue
        if story_mode == "skip":
            if recent_story:
                movie = self.confirm_movie_skip(img, recent_story=True)
                if movie is not None:
                    return movie
            # 两种跳过框的确认按钮高度不同，通过同一行的左右按钮限定 OCR 范围。
            row = _pale_button_row(img, (530, 605, 665, 745), 365, 618)
            if row is not None:
                # 战斗矮框和剧情高框的标题各占一行。先识别标题，按钮仍走实时文字框定位。
                title_y = 274 if row < 485 else 151
                title = self._match_ocr(img, ["^跳过对话$", "^跳過對話$"],
                                        (577, title_y, 126, 47), only_rec=True)
                if title is not None:
                    button = self._match_ocr(img, ["^确认$", "^確認$"], (642, row - 8, 139, 56))
                    if button is not None:
                        return self._click("popup", "skip_confirm", "本地 OCR 确认跳过对话标题和按钮", button.box)

        # 运行中的战斗保留左右两个明亮状态条。只在按钮底色存在时投入两次单行 OCR。
        # 背景上的自动按钮或布阵界面的开始按钮，都不能证明自动战斗已经开始。
        battle_button = _pale_button_row(img, (1098, 1202), 632, 681)
        if battle_button is not None:
            active = self._match_ocr(img, ["^自动战斗中$", "^自動戰鬥中$"],
                                     (63, 593, 100, 30), only_rec=True, threshold=0.92)
            if active is not None:
                stop = self._match_ocr(img, ["^结束自动战斗$", "^結束自動戰鬥$"],
                                       (1102, 639, 109, 31), only_rec=True, threshold=0.92)
                if stop is not None:
                    # 快速复核结果页标题。如果出现胜利，沿用下面双证据结算流程。
                    title = self._match_ocr(img, DEFEAT_WORDS + ["VICTORY", "战斗胜利", "戰鬥勝利"],
                                            (835, 17, 187, 72), only_rec=True, threshold=0.35)
                    if title is None:
                        return _auto_wait()
                    if any(word in title.text for word in DEFEAT_WORDS):
                        return _defeat_pause(title.text)

        # 地图上先处理看得见的箱子，再继续自动寻路或打开快速探索页。解谜期间保留机关线索。
        if allow_field_interaction and self.enable_field_chests:
            chest = self.field_chest_action(img, recent_chest)
            if chest is not None:
                return chest
        # 白色移动提示覆盖在角色下方；精确匹配状态词，允许后接「：主线任务」。
        move = self._match_ocr(img, ["^自动移动中", "^自動移動中"], (510, 558, 260, 59), only_rec=True)
        if move is not None:
            return ActionDecision(
                scene="quest_map", action="wait", wait_sec=1.2, confidence=0.99,
                thought="任务自动移动中，等待寻路", source="fast_path", fast_path_rule="auto_moving",
            )

        # 出现结算按钮时先核对胜利标题，再排查同帧的战败提示，最后才允许点击离开。
        victory = None
        if _pale_button_row(img, (1080, 1155), 610, 710) is not None:
            victory_words = ["^VICTORY$", "^战斗胜利$", "^戰鬥勝利$"]
            # 标准结算页的装饰竖线紧贴 V，宽框会读成 IVICTORY。只裁标题文字，
            # 对布局偏移或本地化标题仍保留原来的宽区域文字检测。
            victory = self._match_ocr(img, victory_words, (842, 26, 159, 62), only_rec=True, threshold=0.85)
            if victory is None:
                victory = self._match_ocr(img, victory_words, (815, 5, 280, 108))
        # 保留原战败规则的 0.35 阈值和中心 ROI，同时覆盖较高位置的英文结果标题。
        defeat = self._match_ocr(img, DEFEAT_WORDS, (300, 8, 780, 372), threshold=0.35)
        if defeat is not None:
            return _defeat_pause(defeat.text)
        if victory is not None:
            leave = self._match_ocr(img, ["^离开$", "^離開$"], (992, 594, 268, 115))
            if leave is not None:
                return self._click("battle_result", "victory_leave", "胜利结算，点击离开", leave.box)

        reward = self.reward_action(img)
        if reward is not None:
            return reward
        if explore_shortcuts:
            explore = self._quick_explore_map(img) or self._finished_story(img, previous_rule)
            if explore is not None:
                return explore

        # 自动按钮也出现在手动布阵，只把模板作为优先识别官方状态文字区域的线索。
        auto_words = ["自动战斗中", "自動戰鬥中"]
        auto = None
        if self._templates_ready and self._match_template(img, "UI_AutoBattle.png", (712, 2, 348, 81), 0.76):
            auto = self._match_ocr(img, auto_words, (1102, 639, 109, 31), only_rec=True)
        if auto is None:
            auto = self._match_ocr(img, auto_words, (1060, 620, 200, 80))
        if auto is None:
            auto = self._match_ocr(img, auto_words, (20, 565, 220, 120))
        if auto is not None:
            return _auto_wait()
        if allow_field_interaction and _field_alert_is_lit(img):
            # 主线任务名常与 NPC 姓名不同；以当前地图、唯一金标姓名条和已亮的 ! 三者确认。
            _, tracker = self.read_quest_tracker(img)
            if tracker is not None:
                rows = self._ocr_lines(img, (210, 140, 765, 380))
                names = [r.text for r in rows if _marked_name(img, r)]
                if len(names) == 1:
                    return ActionDecision(scene="quest_map", action="click", confidence=0.99,
                                          x=681.6, y=784.7, source="fast_path", fast_path_rule="quest_interact",
                                          thought=f"已到主线金标「{names[0]}」，点亮起的感叹号互动")
        return None

    def battle_button_turn(self, bgr_img: np.ndarray, decision: ActionDecision) -> Optional[int]:
        """只在将要点右下战斗按钮时读取按钮本身的 TURN.n BATTLE，计数不依赖模型描述。"""
        if (not self.enabled or not self._ready or decision.action != "click" or decision.fast_path_rule == "explore_battle"
                or decision.scene not in ("battle_prep", "battle_running")
                or decision.x is None or decision.y is None
                or not (797 <= decision.x <= 951 and 854 <= decision.y <= 944)):
            return None
        pattern = r"^TURN\s*[.．]?\s*([0-9]{1,3})\s*BATTLE$"
        hit = self._match_ocr(self._template_frame(bgr_img), [pattern], (1020, 615, 197, 61),
                              only_rec=True, threshold=0.90)
        match = re.fullmatch(pattern, hit.text.strip()) if hit else None
        return int(match[1]) if match else None

    def read_quest_tracker(self, bgr_img: np.ndarray) -> tuple[str, Optional[tuple[float, float]]]:
        """同一次 OCR 读取任务文字；只有标题下方对齐的明确目标行才提供中心坐标。"""
        h, w = bgr_img.shape[:2]
        sx, sy = w / 1280.0, h / 720.0
        roi = (int(930*sx), int(75*sy), int(305*sx), int(135*sy))
        return _quest_tracker_from_lines(self._ocr_lines(bgr_img, roi), w, h)

    def _ocr_lines(self, bgr_img, roi):
        """返回本帧指定区域所有 OCR 文字及其实际像素框。"""
        if not self._ready or self._tasker is None:
            return []
        try:
            from maa.pipeline import JOCR, JRecognitionType
            job = self._tasker.post_recognition(JRecognitionType.OCR, JOCR(expected=[], roi=roi, threshold=0.3), bgr_img).wait()
            if not job.succeeded:
                return []
            detail = job.get()
            reco = detail.nodes[0].recognition if getattr(detail, "nodes", None) else detail
            if not reco:
                return []
            items = (getattr(reco, "filtered_results", None) or getattr(reco, "all_results", None)
                     or [reco.best_result])
            return [item for item in items if item is not None]
        except Exception:
            return []

    def read_quest_title(self, bgr_img: np.ndarray) -> str:
        """兼容已有调用方；只需要文字时复用同一实现。"""
        return self.read_quest_tracker(bgr_img)[0]
