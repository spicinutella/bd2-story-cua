"""主线寻宝地图短地名和跨区红剑的离线回归。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from map_exits import extra_exits


class HuntExitTests(unittest.TestCase):
    def test_short_sword_label_needs_two_identical_complete_readings(self):
        # 用短剑柄模拟 JPEG 压缩后末端两像素褪色。图标缺一侧时仍拒绝。
        image = np.full((720, 1280, 3), 30, np.uint8)
        x, y = 400, 220
        image[y-20:y-11:2, x-19:x+20:2] = 237
        dy, dx = np.ogrid[-11:11, -11:11]
        patch = image[y-11:y+11, x-11:x+11]
        feature = (np.abs(np.abs(dx)-np.abs(dy)) <= 2) & (dy >= -8) & (dy <= 5) & (np.abs(dx) <= 8)
        patch[feature] = [36, 36, 210]
        fast = Mock()
        for names, expected in [(("城下小镇", "城下小镇"), {"城下小镇"}),
                                (("罗坦城间", "罗坦城间"), {"罗坦城门"}),
                                (("罗坦城间", "罗坦城门"), set()),
                                (("城间", "城间"), set()),
                                (("城下小镇", "罗坦城门"), set())]:
            fast._match_ocr.side_effect = [SimpleNamespace(text=name, score=.99) for name in names]
            self.assertEqual(set(extra_exits(fast, image)), expected)
        patch[14:, :9] = 30
        fast._match_ocr.side_effect = AssertionError("没有完整剑柄时不读地名")
        self.assertEqual(extra_exits(fast, image), {})

    def test_real_castle_routes_with_compression_and_light_wall(self):
        # 这三张地图的全图 OCR 都漏掉了地名。复核每一处的图标位置和目标。
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay/124706"
        if not root.is_dir():
            self.skipTest("缺少第 11 章实机回放")
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        reader = SavedFrameTests()
        for step, name, x, y in ((845, "罗坦城门", 505, 149),
                                 (846, "城下小镇", 373, 161),
                                 (847, "罗坦城门", 310, 451)):
            with self.subTest(step=step):
                result = extra_exits(reader.fast, reader.image(root / f"step_{step}.jpg"))
                self.assertEqual(set(result), {name})
                self.assertAlmostEqual(result[name][0] * 1.28, x, delta=2)
                self.assertAlmostEqual(result[name][1] * .72, y, delta=2)
