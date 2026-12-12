"""离线验证森林阵心定位。合成样本不需要游戏、模板文件或设备连接。"""

import unittest
from pathlib import Path

import numpy as np

from map_gate_prompt import forest_circle


HAND = (682.4, 784.7)
REPLAY = Path(__file__).resolve().parents[1] / "runs" / "20261212_120442"


def bubble(img, x, y, rx, ry):
    # 用同样的深色掌形和浅色椭圆分别模拟场景气泡与右下角缩放过的按钮。
    dy, dx = np.mgrid[-ry:ry+1, -rx:rx+1]
    u, v = dx/rx, dy/ry
    tile = img[y-ry:y+ry+1, x-rx:x+rx+1]
    tile[u**2 + v**2 <= 1] = 205
    tile[(u-.1*v)**2 / .09 + v**2 / .25 < 1] = 45
    tile[(abs(u+.16) < .12) & (v < -.2) & (v > -.60)] = 45


def disk(img, x, y):
    # 盘边更亮、背景更暗。气泡中心稍微偏离石盘以验证独立的中心定位。
    dy, dx = np.ogrid[-50:51, -100:101]
    radius = np.hypot(dy*2, dx)
    tile = img[y-50:y+51, x-100:x+101]
    tile[radius < 76] = [81, 126, 146]
    tile[(radius >= 59) & (radius <= 73)] = [111, 167, 182]
    bubble(img, x+4, y-90, 18, 12)


def scene(x=750, y=355):
    img = np.full((720, 1280, 3), 48, dtype=np.uint8)
    bubble(img, 873, 565, 21, 14)
    disk(img, x, y)
    return img


class GatePromptTests(unittest.TestCase):
    def assertCenter(self, target, x, y):
        self.assertIsNotNone(target)
        self.assertAlmostEqual(target[0]*1.28, x, delta=5)
        self.assertAlmostEqual(target[1]*.72, y, delta=4)

    def test_follows_plate_at_different_locations_without_mutating_the_frame(self):
        for x, y in [(750, 355), (495, 363), (611, 304), (706, 424)]:
            with self.subTest(x=x, y=y):
                img = scene(x, y)
                before = img.copy()
                self.assertCenter(forest_circle(img, HAND), x, y)
                self.assertTrue(np.array_equal(img, before))

    def test_requires_a_valid_hand_position_and_standard_bgr_frame(self):
        img = scene()
        for hand in (None, True, [], [0, 2], [873, 565], ["682.4", 785], [float("nan"), 785]):
            self.assertIsNone(forest_circle(img, hand))
        for invalid in (None, img[::2, ::2], img[:, :, 0], img.astype(np.float32)):
            self.assertIsNone(forest_circle(invalid, HAND))

    def test_neither_button_nor_prompt_nor_gold_disk_alone_is_enough(self):
        for x, y, w, h in [(873, 565, 24, 18), (754, 265, 21, 15), (750, 355, 105, 50)]:
            with self.subTest(occluded=(x, y)):
                img = scene()
                img[y-h:y+h, x-w:x+w] = 48
                self.assertIsNone(forest_circle(img, HAND))

    def test_rejects_blue_glow_flat_terrain_and_an_unrelated_prompt(self):
        # 已发蓝光的阵不再指引走近。只有大片金色但没有盘边也不能通过。
        img = scene()
        img[305:406, 650:851] = img[305:406, 650:851, ::-1].copy()
        self.assertIsNone(forest_circle(img, HAND))
        img[305:406, 650:851] = [90, 148, 170]
        self.assertIsNone(forest_circle(img, HAND))
        img = scene()
        img[249:282, 733:775] = 48
        bubble(img, 610, 265, 18, 12)
        self.assertIsNone(forest_circle(img, HAND))

    def test_ambiguous_circles_do_not_choose_an_arbitrary_target(self):
        img = scene()
        disk(img, 504, 361)
        self.assertIsNone(forest_circle(img, HAND))

    @unittest.skipUnless((REPLAY / "step_046.jpg").is_file(), "缺少森林石盘本地回放")
    def test_optional_local_replay(self):
        # PIL 仅用于读取本地日志中的 JPEG，识别器只使用 NumPy。
        from PIL import Image

        for step in (44, 45, 46, 47):
            path = REPLAY / f"step_{step:03}.jpg"
            if not path.is_file():
                continue
            with Image.open(path) as raw:
                img = np.asarray(raw.convert("RGB"))[:, :, ::-1]
            if step == 46:
                self.assertCenter(forest_circle(img, HAND), 750, 355)
            else:
                # 相邻帧即使误报手掌，仍缺少操作气泡与石盘两项共同证据。
                self.assertIsNone(forest_circle(img, HAND))
