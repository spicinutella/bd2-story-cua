"""用简化几何图形离线校验导航地图定位，不依赖游戏、模型或截图文件。"""

import unittest

import numpy as np
from PIL import Image, ImageDraw

from map_landmarks import activated_near_player, landmarks, locate_player


def _avatar(img, x, y):
    # 用四块色块分别模拟帽子、帽沿、白花和脸颊，输入通道顺序为 BGR。
    img[y-10:y-3, x-8:x+4] = [50, 65, 215]
    img[y+2:y+9, x-11:x-5] = [50, 65, 215]
    img[y-5:y, x-12:x-7] = [245, 222, 222]
    img[y+6:y+11, x:x+7] = [176, 205, 222]


def _marker(img, x, y, orientation=1):
    # 灰底和圆环也可能出现在其他图标上，倒三角是额外证据。
    patch = Image.new("L", (21, 21), 190)
    draw = ImageDraw.Draw(patch)
    draw.ellipse((1, 1, 19, 19), fill=134)
    draw.ellipse((4, 4, 16, 16), fill=66)
    if orientation:
        top, tip = 10 - 3 * orientation, 10 + 6 * orientation
        draw.line([(5, top), (15, top), (10, tip), (5, top)], fill=154, width=2)
    img[y-10:y+11, x-10:x+11] = np.asarray(patch)[:, :, None]


class LandmarkTests(unittest.TestCase):
    def setUp(self):
        self.img = np.full((720, 1280, 3), 190, dtype=np.uint8)

    def test_multiple_gates_and_player(self):
        _avatar(self.img, 535, 358)
        _marker(self.img, 318, 337)
        _marker(self.img, 453, 425)
        original = self.img.copy()
        result = landmarks(self.img)
        self.assertCountEqual(result["dim_gates"], [[248.4, 468.1], [353.9, 590.3]])
        self.assertAlmostEqual(result["player"][0] * 1.28, 535, delta=2)
        self.assertAlmostEqual(result["player"][1] * .72, 358, delta=2)
        self.assertTrue(np.array_equal(original, self.img))

    def test_ambiguous_or_partial_avatar(self):
        _avatar(self.img, 348, 236)
        self.assertIn("player", landmarks(self.img))
        _avatar(self.img, 535, 358)
        self.assertNotIn("player", landmarks(self.img))
        # 只有红色，没有白花与脸颊，不能充当玩家位置。
        self.img[:] = 190
        self.img[305:322, 311:329] = [50, 65, 215]
        self.assertEqual(landmarks(self.img), {})

    def test_reject_other_markers_and_controls(self):
        _marker(self.img, 318, 337, orientation=0)
        _marker(self.img, 453, 425, orientation=-1)
        _marker(self.img, 217, 637)
        _avatar(self.img, 999, 590)
        self.assertEqual(landmarks(self.img), {})

    def test_wrong_format_is_not_a_map(self):
        for bad in (None, self.img[:, :, 0], self.img[:640], self.img.astype(float)):
            self.assertEqual(landmarks(bad), {})

    def test_activated_ring_must_match_the_known_gate_and_avatar(self):
        # 仅有角色头像、白色圆环或旁边另一处已亮的阵，都不能证明目标已亮。
        x, y = 544, 290
        target = [425.0, 402.8]
        player = [422.7, 408.3]
        patch = self.img[y-22:y+23, x-22:x+23]
        patch[:] = 40
        dy, dx = np.ogrid[-22:23, -22:23]
        radius = np.hypot(dx, dy)
        ring = (radius > 15.5) & (radius < 18.5)
        patch[ring] = 230
        self.assertFalse(activated_near_player(self.img, player, target))
        _avatar(self.img, x-2, y+2)
        # 补足浅色面部轮廓，模拟白环内被人物遮住的中心。
        patch[21:29, 22:29] = [194, 205, 220]
        self.assertTrue(activated_near_player(self.img, player, target))
        self.assertFalse(activated_near_player(self.img, [370, 300], target))
        self.assertFalse(activated_near_player(self.img, player, None))
        self.assertFalse(activated_near_player(self.img, None, target))
        self.assertFalse(activated_near_player(self.img, player, [279.7, 455.6]))
        # 在入口文字和绿色屋顶上叠加头像时，也必须排除。
        original = self.img.copy()
        patch[:8, :8] = 244
        self.assertFalse(activated_near_player(self.img, player, target))
        self.img[:] = original
        patch[19:24, 24:30] = [91, 185, 63]
        self.assertFalse(activated_near_player(self.img, player, target))
        self.img[:] = original
        patch[ring] = 40
        self.assertFalse(activated_near_player(self.img, player, target))

    def test_minimap_template_requires_one_distinct_match(self):
        # 用彩色几何图形模拟另一种头像。测试大地图同一位置只出现一次时可定位。
        field = self.img.copy()
        chip = field[173:191, 202:220]
        chip[:] = [53, 35, 106]
        chip[3:13, 5:10] = [211, 167, 90]
        chip[5:8, 3:6] = [80, 93, 245]
        chip[9:15, 11:15] = [250, 220, 170]
        center = [164.8, 252.8]
        icon = np.asarray(Image.fromarray(chip).resize((28, 28), Image.Resampling.BILINEAR))
        self.assertIsNone(locate_player(self.img, field, center))
        self.img[474:502, 250:278] = icon
        pos = locate_player(self.img, field, center)
        self.assertAlmostEqual(pos[0] * 1.28, 264, delta=1)
        self.assertAlmostEqual(pos[1] * .72, 488, delta=1)
        # 两处相同头像、无有效小地图以及纯灰模板都要拒绝。
        self.img[210:238, 430:458] = icon
        self.assertIsNone(locate_player(self.img, field, center))
        for invalid in (None, [1], [500, 500], ["164.8", 252.8]):
            self.assertIsNone(locate_player(self.img, field, invalid))
        self.assertIsNone(locate_player(self.img, None, center))
        chip[:] = 77
        self.assertIsNone(locate_player(self.img, field, center))
