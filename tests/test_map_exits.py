"""小字地图出口的离线测试。所有模拟图标均由简单线段生成。"""

import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from map_exits import extra_exits


def _draw(img, x, y, *, house=False):
    # 细亮纹理代表白色地名，具体识别结果由测试注入。
    img[y-21:y-10:2, x-40:x+40:2] = 236
    patch = img[y-11:y+11, x-11:x+11]
    dy, dx = np.ogrid[-11:11, -11:11]
    if house:
        roof = (np.abs(dy + 8 - .6 * np.abs(dx)) < 2) & (np.abs(dx) <= 9)
        walls = (np.abs(dx) <= 7) & (dy > 0) & (dy <= 8) & ((np.abs(dx) >= 3) | (dy <= 2))
        patch[roof | walls] = [112, 185, 86]
    else:
        swords = (np.abs(np.abs(dx) - np.abs(dy)) <= 2) & (np.abs(dx) <= 8) & (np.abs(dy) <= 8)
        patch[swords] = [36, 36, 211]


def _hit(text, score=.99):
    return SimpleNamespace(text=text, score=score)


def _quest(img, x, y):
    # 简单的白色星心与金色菱形，模拟主线任务覆盖的出口。
    img[y-21:y-10:2, x-28:x+28:2] = 236
    patch = img[y-10:y+11, x-10:x+11]
    dy, dx = np.ogrid[-10:11, -10:11]
    patch[abs(dx) + abs(dy) <= 10] = [30, 185, 239]
    patch[abs(dx) + abs(dy) <= 3] = 245


class ExitTests(unittest.TestCase):
    def setUp(self):
        self.img = np.full((720, 1280, 3), 40, dtype=np.uint8)
        self.fast = Mock()
        self.fast._match_ocr.return_value = _hit("施塔因之塔第12层")

    def test_named_sword_and_safe_floor_at_different_locations(self):
        # 变动中心位置，确认坐标由图案决定。
        _draw(self.img, 315, 237)
        _draw(self.img, 518, 480, house=True)
        self.fast._match_ocr.side_effect = [_hit("卢戈森林")] * 2 + [_hit("施塔因之塔第8层")] * 2
        found = extra_exits(self.fast, self.img)
        self.assertEqual(set(found), {"卢戈森林", "施塔因之塔第8层"})
        for name, x, y in (("卢戈森林", 315, 237), ("施塔因之塔第8层", 518, 480)):
            self.assertAlmostEqual(found[name][0] * 1.28, x, delta=2)
            self.assertAlmostEqual(found[name][1] * .72, y, delta=2)

    def test_lab_transit_requires_a_visible_house_and_label(self):
        # 房间不在普通攻略地点列表内。只有文字而无绿屋不能授权转场。
        self.fast._match_ocr.return_value = _hit("血刻印房间")
        self.assertFalse(extra_exits(self.fast, self.img))
        _draw(self.img, 564, 378, house=True)
        self.assertIn("血刻印房间", extra_exits(self.fast, self.img))

    def test_two_readings_must_agree_on_a_known_complete_name(self):
        _draw(self.img, 426, 334, house=True)
        for text in ("旅馆", "狩猎场", "商店", "艾琳", "第6层", "施培塔第6层", "施塔因之塔第99层", "魔法阵"):
            self.fast._match_ocr.return_value = _hit(text)
            self.assertEqual(extra_exits(self.fast, self.img), {})
        for second in (None, _hit("施塔因之塔第2层"), _hit("施塔因之塔第12层", .91)):
            self.fast._match_ocr.side_effect = [_hit("施塔因之塔第12层"), second]
            self.assertEqual(extra_exits(self.fast, self.img), {})

    def test_duplicates_occlusion_and_non_icons(self):
        _draw(self.img, 426, 334)
        self.assertIn("施塔因之塔第12层", extra_exits(self.fast, self.img))
        _draw(self.img, 360, 281)
        self.assertEqual(extra_exits(self.fast, self.img), {})
        # 一个缺左上剑刃，一个看不到上方地名，均不能推断出口。
        self.img[270:279, 349:358] = 40
        self.img[313:324, 375:482] = 40
        self.assertEqual(extra_exits(self.fast, self.img), {})
        self.img[323:345, 415:437] = [50, 50, 205]
        self.assertEqual(extra_exits(self.fast, self.img), {})
        self.assertEqual(extra_exits(self.fast, self.img[:, :600]), {})

    def test_cave_requires_two_full_tight_readings(self):
        # 宽框“洞穴神股”必须复读，两次读到正确地名才可用于跨区。
        _draw(self.img, 302, 164)
        self.img[143:154, 262:282] = 40
        self.img[143:154, 322:342] = 40
        for text, expected in [("洞穴神殿", True), ("洞穴神股", False), ("隐藏神殿", False)]:
            self.fast._match_ocr.side_effect = [_hit("洞穴神股", .88), _hit("洞穴神殿"), _hit(text)]
            self.assertEqual("洞穴神殿" in extra_exits(self.fast, self.img), expected)

    def test_gold_exit_requires_two_matching_sewer_labels_and_star(self):
        _quest(self.img, 591, 306)
        self.assertEqual(extra_exits(self.fast, self.img), {})
        self.fast._match_ocr.side_effect = [_hit("布伦下水道"), _hit("布伦下水道深处")]
        self.assertEqual(extra_exits(self.fast, self.img), {})
        self.fast._match_ocr.side_effect = None
        self.fast._match_ocr.return_value = _hit("布伦下水道")
        self.assertEqual(extra_exits(self.fast, self.img), {"布伦下水道": [461.7, 425.0]})
        self.img[303:310, 588:595] = [30, 185, 239]
        self.assertEqual(extra_exits(self.fast, self.img), {})
        _quest(self.img, 591, 306)
        self.img[296:317, 581:602] = [30, 185, 239]
        self.img[304:309, 589:594] = 245
        self.assertEqual(extra_exits(self.fast, self.img), {})

    def test_quest_panel_and_duplicates_are_not_exit_targets(self):
        # 即使任务文字等于完整地名，右侧任务列表也不能成为可点击目标。
        self.fast._match_ocr.return_value = _hit("布伦下水道")
        _quest(self.img, 772, 95)
        self.assertEqual(extra_exits(self.fast, self.img), {})
        self.fast._match_ocr.assert_not_called()
        _quest(self.img, 391, 250)
        _quest(self.img, 590, 330)
        self.assertEqual(extra_exits(self.fast, self.img), {})


@unittest.skipUnless(os.environ.get("BD2_REPLAY_RAW_DIR"), "未提供本地原图回放")
class ExitReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 复用拒绝所有设备输入的测试控制器，原图只从本机读取。
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        cls.replay = SavedFrameTests()

    def test_tower_entrances(self):
        replay = self.replay
        for filename, names in (("111112091053.png", {"施塔因之塔第8层"}),
                                ("111147059052.png", {"施塔因之塔第12层"}),
                                ("110955162267.png", {"施塔因之塔第5层", "施塔因之塔第7层"}),
                                ("111145852193.png", set())):
            with self.subTest(filename=filename):
                img = replay.image(Path(os.environ["BD2_REPLAY_RAW_DIR"]) / filename)
                self.assertEqual(set(extra_exits(replay.fast, img)), names)

    def test_brun_town_quest_exit(self):
        # 原始截图和带调试准星的压缩图都应读到同一个图标中心。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        for filename in ("hunt_replay/tavern/full.png", "20261212_154505/step_015.jpg"):
            with self.subTest(filename=filename):
                img = self.replay.image(root / filename)
                self.assertEqual(extra_exits(self.replay.fast, img), {"布伦下水道": [461.7, 425.0]})
