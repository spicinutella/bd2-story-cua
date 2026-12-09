"""
fast_path.py — 复用 MFABD2 本地 PaddleOCR 模型的毫秒级状态快路径。

核心思想：
不需要每帧都调用大模型。对于极高频、结果完全确定的画面状态：
1. 「跳过对话 → 确认」弹窗（当 story_mode="skip" 时）：
   无论普通剧情跳过框（y≈765）还是战斗对话跳过框（y≈602），
   直接读取 OCR 识别到的「确认」文字真实像素中心点击——100% 像素精准、耗时 ~0.2s，
   彻底消除模型照抄历史旧 Y 坐标点偏的问题；且必须先命中「跳过对话」标题才触发，绝不误点消费弹窗。
2. 「自动战斗中」：直接等待 3 秒，零模型消耗、省电且不误打断自动战斗；
3. 「战斗失败 / 挑战失败」：立刻暂停交由人工接管，防止反复送死。

如果 OCR 初始化失败或用户通过 `--no-fast-path` 关闭，本模块会平滑返回 None，
完全不影响后续 Qwen4 / DeepSeek Flash 的正常决策。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

import numpy as np

from config import ActionDecision


class LocalOCRFastPath:
    """使用 MaaFramework 原生 C++ PaddleOCR 进行毫秒级状态拦截与精确坐标点击。"""

    def __init__(self, mfabd2_root: Path, enabled: bool = True) -> None:
        self.enabled = enabled
        self.ocr_dir = mfabd2_root / "resource" / "base" / "model" / "ocr"
        self._resource = None
        self._tasker = None
        self._ready = False
        self.init_error: str = ""

    def setup(self, raw_controller=None) -> bool:
        """
        加载 MFABD2 自带的 PaddleOCR 模型。
        返回 True 表示快路径可用，False 表示静默降级为纯视觉模型模式。
        """
        if not self.enabled:
            return False
        if not self.ocr_dir.exists():
            self.init_error = f"未找到 OCR 模型目录: {self.ocr_dir}"
            return False

        try:
            from maa.resource import Resource
            from maa.tasker import Tasker

            res = Resource()
            # 加载 MFABD2 目录里现成的 det.onnx / rec.onnx / keys.txt
            job = res.post_ocr_model(self.ocr_dir).wait()
            if not job.succeeded:
                self.init_error = "MaaFramework 加载 OCR 模型失败"
                return False

            tasker = Tasker()
            if not tasker.bind(res, raw_controller):
                self.init_error = "Tasker 绑定 Resource/Controller 失败"
                return False

            self._resource = res
            self._tasker = tasker
            self._ready = True
            return True
        except Exception as exc:  # noqa: BLE001 - 任何初始化异常均平滑降级
            self.init_error = f"OCR 快路径初始化跳过: {exc}"
            self._ready = False
            return False

    def _match_ocr(
        self,
        bgr_img: np.ndarray,
        expected: list[str],
        roi: tuple[int, int, int, int] = (0, 0, 0, 0),
    ) -> Optional[Tuple[str, Tuple[float, float]]]:
        """
        对单帧 BGR 图像执行一次 OCR 匹配。

        返回：
            命中时返回 `(识别文本, (center_x_norm, center_y_norm))`（归一化到 [0, 1000]）；
            未命中返回 None。
        """
        if not self._ready or self._tasker is None:
            return None

        try:
            from maa.pipeline import JOCR, JRecognitionType

            # 将基于 1280x720 定义的 ROI 按当前截图分辨率等比缩放
            h, w = bgr_img.shape[:2]
            scaled_roi = roi
            if roi != (0, 0, 0, 0) and (w != 1280 or h != 720):
                sx = w / 1280.0
                sy = h / 720.0
                scaled_roi = (
                    int(roi[0] * sx),
                    int(roi[1] * sy),
                    int(roi[2] * sx),
                    int(roi[3] * sy),
                )

            param = JOCR(expected=expected, roi=scaled_roi, threshold=0.35)
            job = self._tasker.post_recognition(
                JRecognitionType.OCR, param, bgr_img
            ).wait()
            if not job.succeeded:
                return None

            detail = job.get()
            # MaaFramework post_recognition 返回 TaskDetail，真实识别结果在 nodes[0].recognition 中
            reco = (
                detail.nodes[0].recognition
                if (detail is not None and getattr(detail, "nodes", None))
                else detail
            )
            if reco and getattr(reco, "hit", False):
                best = getattr(reco, "best_result", None)
                text = getattr(best, "text", "") if best is not None else ""
                box = getattr(best, "box", None) if best is not None else None
                if box and len(box) == 4:
                    bx, by, bw, bh = box
                    cx_norm = round(((bx + bw / 2.0) / float(w)) * 1000.0, 1)
                    cy_norm = round(((by + bh / 2.0) / float(h)) * 1000.0, 1)
                    return (text or expected[0]), (cx_norm, cy_norm)
                return (text or expected[0]), (500.0, 500.0)
            return None
        except Exception:  # noqa: BLE001
            return None

    def check(
        self,
        bgr_img: np.ndarray,
        story_mode: str = "skip",
    ) -> Optional[ActionDecision]:
        """
        对当前画面进行快路径检测。

        返回：
            - 命中高频确定状态时返回 `ActionDecision`（source="fast_path"）；
            - 未命中时返回 None，交由本地 Qwen4 VLM 处理。
        """
        if not self._ready:
            return None

        # 1. 精准处理「跳过对话」确认弹窗（同时覆盖普通剧情高框 y≈765 与战斗对话矮框 y≈602）
        if story_mode == "skip":
            skip_title = self._match_ocr(
                bgr_img,
                expected=["跳过对话", "跳過對話"],
                roi=(340, 100, 600, 360),
            )
            if skip_title is not None:
                confirm_hit = self._match_ocr(
                    bgr_img,
                    expected=["确认", "確認"],
                    roi=(560, 280, 400, 360),
                )
                if confirm_hit is not None:
                    text, (cx_norm, cy_norm) = confirm_hit
                    return ActionDecision(
                        scene="popup",
                        thought=(
                            f"本地 OCR 快路径命中「跳过对话」弹窗，精准定位「{text}」按钮中心 "
                            f"({cx_norm:.0f}, {cy_norm:.0f})"
                        ),
                        confidence=0.99,
                        action="click",
                        x=cx_norm,
                        y=cy_norm,
                        source="fast_path",
                    )

        # 2. 检测是否处于「自动战斗中」（ROI 参考 MFABD2 AutoBattle.json）
        auto_hit = self._match_ocr(
            bgr_img,
            expected=["自动战斗中", "自動戰鬥中", "自动战斗结束"],
            roi=(1060, 620, 200, 80),
        ) or self._match_ocr(
            bgr_img,
            expected=["自动战斗中", "自動戰鬥中"],
            roi=(20, 565, 220, 120),
        )
        if auto_hit is not None:
            return ActionDecision(
                scene="battle_running",
                thought=f"本地 OCR 快路径命中「{auto_hit[0]}」，自动战斗进行中，等待 2.5 秒",
                confidence=0.99,
                action="wait",
                wait_sec=2.5,
                source="fast_path",
            )

        # 3. 检测战斗失败画面（全屏中部检测，发现败北立即暂停防止死循环）
        defeat_hit = self._match_ocr(
            bgr_img,
            expected=["战斗失败", "戰鬥失敗", "DEFEAT", "挑战失败"],
            roi=(320, 120, 640, 260),
        )
        if defeat_hit is not None:
            return ActionDecision(
                scene="battle_result",
                thought=f"本地 OCR 快路径检测到战败界面「{defeat_hit[0]}」",
                confidence=0.99,
                action="pause_for_human",
                pause_reason=f"检测到战斗失败（{defeat_hit[0]}），请手动调整九宫格站位或角色后继续",
                source="fast_path",
            )

        return None
