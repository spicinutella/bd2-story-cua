"""
controller.py — 基于 MaaFramework PlayCoverController 的游戏窗口操控封装。

核心职责：
1. 连接 PlayCover (iOS) 的 MaaTools 服务（默认 127.0.0.1:1717）；
2. 截取游戏画面并同步提供 RGB PIL.Image（给视觉模型）与 BGR numpy.ndarray（给 MaaFramework OCR）；
3. 将模型输出的 [0, 1000] 归一化坐标安全映射到真实画面像素坐标，执行点击、长按（走路）与滑动。
"""

from __future__ import annotations

import time
from typing import Optional, Tuple

import numpy as np
from PIL import Image


def norm_to_pixel(
    x_norm: float,
    y_norm: float,
    width: int,
    height: int,
) -> Tuple[int, int]:
    """
    将 [0, 1000] 归一化坐标转换为游戏画面像素坐标 (px, py)。

    参数：
        x_norm: 归一化水平坐标，0 为最左，1000 为最右
        y_norm: 归一化垂直坐标，0 为最顶，1000 为最底
        width: 画面像素宽度（例如 1280 或 1920）
        height: 画面像素高度（例如 720 或 1080）

    返回：
        (px, py) 整数像素坐标，保证严格落在 [0, width-1] × [0, height-1] 范围内。
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"无效分辨率: width={width}, height={height}")

    # 将输入坐标钳位到 [0, 1000]，防止模型输出越界导致控制器异常
    clamped_x = max(0.0, min(1000.0, float(x_norm)))
    clamped_y = max(0.0, min(1000.0, float(y_norm)))

    px = int(round((clamped_x / 1000.0) * (width - 1)))
    py = int(round((clamped_y / 1000.0) * (height - 1)))
    return px, py


class PlayCoverGameController:
    """
    PlayCover (iOS) 控制器薄封装。
    依赖 MFABD2 内置 Python 中的 `maa.controller.PlayCoverController`。
    """

    def __init__(self, address: str, bundle_id: str) -> None:
        self.address = address
        self.bundle_id = bundle_id
        self._ctrl = None
        # 记录最近一次截屏的宽高，确保 click_norm 使用与截屏一致的坐标系
        self.last_size: Tuple[int, int] = (1280, 720)

    @property
    def raw_controller(self):
        """暴露底层 MaaFramework 控制器对象，供 OCR/Tasker 绑定使用。"""
        return self._ctrl

    def connect(self) -> Tuple[bool, str]:
        """
        建立到 PlayCover MaaTools 的连接。

        返回：
            (是否成功, 人类可读的状态消息)
        """
        try:
            # 延迟导入 maa，确保单元测试在无 maa 环境下也能导入本模块的纯函数
            from maa.controller import PlayCoverController
        except ImportError as exc:
            return (
                False,
                f"无法导入 maa.controller（请确认使用 MFABD2 内置 Python 运行）：{exc}",
            )

        self._ctrl = PlayCoverController(self.address, self.bundle_id)
        job = self._ctrl.post_connection().wait()
        if not job.succeeded:
            return (
                False,
                (
                    f"连接 PlayCover ({self.address}) 失败。\n"
                    "请检查：\n"
                    "1. 是否已在 PlayCover 开启「MaaTools」并重启了《棕色尘埃2》；\n"
                    "2. 游戏窗口标题栏末尾是否显示 [127.0.0.1:1717]；\n"
                    "3. MFABD2 当前是否未在运行任务（避免抢占端口）。"
                ),
            )
        return True, f"已成功连接 PlayCover ({self.address}, {self.bundle_id})"

    def capture(
        self,
        retries: int = 3,
        retry_delay_sec: float = 0.8,
    ) -> Tuple[Image.Image, np.ndarray, Tuple[int, int]]:
        """
        截取当前游戏窗口画面，内置瞬时失败自动重试与自动重连保护。
        PlayCover 在游戏切场景加载、窗口短暂失焦或最小化时偶发 `invalid image size`，
        通过短重试 + 重连可平滑度过，避免脚本直接崩溃退出。

        返回：
            (pil_rgb_image, bgr_ndarray, (width, height))
        """
        if self._ctrl is None:
            raise RuntimeError("控制器尚未连接，请先调用 connect()")

        last_err = "PlayCover 截屏失败"
        total_attempts = max(1, int(retries))

        # 先做常规短重试；若全部失败再尝试重连 MaaTools 一次并补截 1 帧
        for attempt in range(total_attempts + 1):
            if attempt == total_attempts:
                ok_reconn, _ = self.connect()
                if not ok_reconn:
                    break

            job = self._ctrl.post_screencap().wait()
            if job.succeeded:
                # MaaFramework 返回 OpenCV 标准的 BGR 排列三维数组 (H, W, 3)
                bgr_img: Optional[np.ndarray] = job.get()
                if bgr_img is None:
                    bgr_img = self._ctrl.cached_image
                if (
                    bgr_img is not None
                    and bgr_img.ndim == 3
                    and bgr_img.shape[0] > 0
                    and bgr_img.shape[1] > 0
                ):
                    height, width = int(bgr_img.shape[0]), int(bgr_img.shape[1])
                    self.last_size = (width, height)
                    # BGR 转 RGB，转换为 Pillow Image 供压缩编码和准星绘制使用
                    rgb_img = bgr_img[:, :, ::-1]
                    pil_img = Image.fromarray(rgb_img, mode="RGB")
                    return pil_img, bgr_img, (width, height)
                last_err = "截屏返回了空图像或无效尺寸 (0x0)"
            else:
                last_err = "PlayCover 截屏失败 (invalid image size)，请检查游戏窗口是否未最小化/隐藏"

            if attempt < total_attempts:
                time.sleep(retry_delay_sec)

        raise RuntimeError(last_err)

    def click_norm(self, x_norm: float, y_norm: float) -> Tuple[int, int]:
        """按 [0, 1000] 归一化坐标执行单击，并返回实际点击的像素坐标。"""
        if self._ctrl is None:
            raise RuntimeError("控制器尚未连接")
        width, height = self.last_size
        px, py = norm_to_pixel(x_norm, y_norm, width, height)
        # Maa 的作业完成后仍可能失败；只有成功才向上层报告此次点击。
        if not self._ctrl.post_click(px, py).wait().succeeded:
            raise RuntimeError(f"PlayCover 点击未成功 ({px}, {py})")
        return px, py

    def long_press_norm(
        self,
        x_norm: float,
        y_norm: float,
        duration_ms: int = 800,
    ) -> Tuple[int, int]:
        """
        按 [0, 1000] 归一化坐标执行长按（用于 BD2 触摸移动模式下的持续走路）。
        """
        if self._ctrl is None:
            raise RuntimeError("控制器尚未连接")
        width, height = self.last_size
        px, py = norm_to_pixel(x_norm, y_norm, width, height)
        # 限制单次长按在 150ms ~ 3000ms 之间，避免卡死触摸状态
        clamped_ms = max(150, min(3000, int(duration_ms or 800)))

        try:
            # 即便按下过程异常，也要通过 finally 尝试释放触控。
            if not self._ctrl.post_touch_down(px, py).wait().succeeded:
                raise RuntimeError(f"PlayCover 长按未成功 ({px}, {py})")
            time.sleep(clamped_ms / 1000.0)
        finally:
            # 无论期间是否被中断，都尽量释放按压，防止游戏人物一直朝某个方向跑
            if not self._ctrl.post_touch_up().wait().succeeded:
                raise RuntimeError("PlayCover 释放触控未成功")
        return px, py

    def swipe_norm(
        self,
        x1_norm: float,
        y1_norm: float,
        x2_norm: float,
        y2_norm: float,
        duration_ms: int = 400,
    ) -> Tuple[Tuple[int, int], Tuple[int, int]]:
        """按 [0, 1000] 归一化坐标执行滑动（用于地图拖动、列表翻页等）。"""
        if self._ctrl is None:
            raise RuntimeError("控制器尚未连接")
        width, height = self.last_size
        p1 = norm_to_pixel(x1_norm, y1_norm, width, height)
        p2 = norm_to_pixel(x2_norm, y2_norm, width, height)
        clamped_ms = max(150, min(2000, int(duration_ms or 400)))

        if not self._ctrl.post_swipe(p1[0], p1[1], p2[0], p2[1], clamped_ms).wait().succeeded:
            raise RuntimeError(f"PlayCover 滑动未成功 {p1} → {p2}")
        return p1, p2
