"""检查过区时的自动移动和加载页。所有识别均在内存中进行。"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from fast_path import LocalOCRFastPath
from map_collection import Route
from map_vision import observe


class MapLoadingTests(unittest.TestCase):
    def test_cross_mine_uses_elapsed_time_not_the_frame_rate(self):
        # 第 365–405 步一共 41 帧。途中先穿过村镇，第 41 帧已经显示禁地矿山。
        route = Route("all", True, [], {}, hunt_chests=True)
        route.phase, route.physical, route.destination = "cross", "封锁矿山", "禁地矿山"
        with patch("map_collection.time.monotonic") as clock:
            for i in range(41):
                clock.return_value = i * .85
                scene = {"scene":"field", "moving":True} if i < 37 else {"scene":"loading"}
                self.assertEqual(route.next(scene).fast_path_rule, "auto_moving")
            self.assertEqual(route.physical, "封锁矿山")
            # 识别不明的短帧不能无限延长等待，长时间不恢复仍需停止。
            route.next({"scene":"unknown"})
            clock.return_value = 181
            self.assertEqual(route.next({"scene":"loading"}).action, "pause_for_human")
            route.next({"scene":"field","minimap":[165,250]})
            self.assertIsNone(route.travel_started)
            self.assertEqual(route.next({"scene":"loading"}).action, "wait")

    def setUp(self):
        # 只模拟原生节点的识别结果，不初始化游戏控制器。
        self.image = np.full((720, 1280, 3), 55, dtype=np.uint8)
        self.fast = LocalOCRFastPath(Path("."))
        self.fast._ready = self.fast._templates_ready = True
        self.fast._match_template = Mock(return_value=None)
        self.fast._match_ocr = Mock(return_value=None)
        self.fast._ocr_lines = Mock(return_value=[])

    def test_now_loading_requires_both_lines_in_dark_footer(self):
        # 保留模拟字形间的黑缝。单行、低置信度及空白页均不作为证据。
        image = self.image
        image[610:699, 1048:1210] = 0
        image[625:646, 1056:1102] = 215
        image[659:677, 1056:1139] = 215
        now = SimpleNamespace(box=[1056, 625, 46, 21], text="NOW", score=.98)
        loading = SimpleNamespace(box=[1056, 659, 83, 18], text="LOADING", score=.99)
        lines = {606: [loading, now]}
        self.fast._ocr_lines.side_effect = lambda _image, roi: lines.get(roi[1], [])
        self.assertEqual(observe(self.fast, image), {"scene": "loading"})
        now.score = .41
        self.assertEqual(observe(self.fast, image)["scene"], "unknown")
        lines[606] = [loading]
        self.assertEqual(observe(self.fast, image)["scene"], "unknown")
        now.score = .98
        lines[606] = [loading, now]
        image[648:655, 1054:1147] = 255
        self.assertEqual(observe(self.fast, image)["scene"], "unknown")

    def test_dim_auto_move_needs_both_indicators_and_respects_risk(self):
        # 自动移动中亮起的叉号也可能是普通关闭按钮，不接受单独的叉号或文字。
        with patch("map_vision.match_node") as node:
            for hits in ({"moving"}, {"moving_text"}, {"moving", "moving_text"}):
                node.side_effect = lambda _fast, _img, key, _confidence: key in hits
                result = observe(self.fast, self.image)
                self.assertEqual(result, {"scene": "loading" if len(hits) == 2 else "unknown"})
            self.fast._match_ocr.return_value = SimpleNamespace(text="复活")
            self.assertEqual(observe(self.fast, self.image)["scene"], "blocked")

    def test_castle_to_forest_replay_waits_without_clicking(self):
        # 这 11 帧之前耗尽了普通未知画面的等待次数，在 NOW LOADING 错误暂停。
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay/124706"
        if not root.is_dir():
            self.skipTest("缺少跨区加载实图")
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        reader = SavedFrameTests()
        route = Route("all", True, [], {}, hunt_chests=True)
        route.phase, route.physical, route.destination = "cross", "埃克夏城", "埃克夏森林"
        for step in range(857, 868):
            frame = reader.image(root / f"step_{step}.jpg")
            result = observe(reader.fast, frame)
            self.assertEqual(result, {"scene": "loading"}, step)
            self.assertEqual(route.next(result).action, "wait", step)
        self.assertEqual((route.physical, route.phase), ("埃克夏城", "cross"))
        # 正常场景重新可辨认后应退出等待，不能将静止地图永久当作转场。
        self.assertEqual(observe(reader.fast, reader.image(root / "step_854.jpg"))["scene"], "field")
