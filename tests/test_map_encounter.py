"""被动遇敌只读识别的合成负例与原始截图回放。"""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from map_encounter import encounter


def line(text, score=.99, box=(1107, 652, 37, 23)):
    return SimpleNamespace(text=text, box=box, score=score)


class EncounterTests(unittest.TestCase):
    def setUp(self):
        self.img = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.fast = Mock(enabled=True, _ready=True)
        self.screen = [line("VICTORY"), line("离开")]
        self.button = [line("离开")]
        self.labels = {842: line("VICTORY")}
        self.fast._ocr_lines.side_effect = lambda img, roi: self.screen if roi[0] == 30 else self.button
        self.fast._match_ocr.side_effect = lambda img, labels, roi, **kw: self.labels.get(roi[0])
        # 仅构造结算按钮的浅色底与红色标记，文字由本地模拟识别器提供。
        self.img[646:683, 1032:1205] = 219
        self.img[653:675, 1040:1062] = 65
        self.img[658:668, 1045:1056] = (50, 60, 227)

    def automatic(self):
        # 左右状态栏都清晰时只可等待。「结束自动战斗」不是可点击目标。
        self.img[:] = 0
        self.img[638:674, 1064:1235] = 220
        self.screen = [line("自动战斗中"), line("结束自动战斗")]
        self.labels = {63: self.screen[0], 1102: self.screen[1]}

    def test_victory_requires_free_button_and_only_one_exact_label(self):
        self.assertEqual(encounter(self.fast, self.img), {"scene": "victory", "leave": [879.3, 921.5]})
        for labels in ([], [line("前往下一个战斗")], [line("离开", .75)], [line("离开"), line("100")],
                       [line("离开", box=(990, 642, 32, 28))]):
            self.button = labels
            self.assertIsNone(encounter(self.fast, self.img))
        self.button = [line("离开")]
        self.labels.clear()
        self.assertIsNone(encounter(self.fast, self.img))

    def test_reject_cost_icon_missing_power_mark_and_unreadable_frame(self):
        self.assertIsNone(encounter(self.fast, self.img[:680]))
        for x in (1042, 1170):
            # 隐藏离开标记或在离开文字旁另放金额，均禁止离开。
            altered = self.img.copy()
            altered[654:674, x:x+19] = 90
            self.assertIsNone(encounter(self.fast, altered))
        self.assertIsNone(encounter(self.fast, self.img // 2))
        self.screen.clear()
        self.assertIsNone(encounter(self.fast, self.img))

    def test_only_light_confetti_on_verified_victory_can_be_ignored(self):
        # 纸屑只能是右侧空白处的亮色小三角，未知金额、深色标记与高置信文字均须拒绝。
        box = (1146, 661, 10, 12)
        self.button = [line("离开"), line("▲", .39, box)]
        self.assertEqual(encounter(self.fast, self.img)["scene"], "victory")
        for token, score in (("2",.39), ("▲",.95), ("¥",.25)):
            self.button[-1] = line(token, score, box)
            self.assertIsNone(encounter(self.fast, self.img))
        self.button[-1] = line("▲", .39, box)
        self.img[665,1150] = 65
        self.assertIsNone(encounter(self.fast, self.img))

    def test_auto_requires_both_labels_and_returns_no_coordinates(self):
        self.automatic()
        self.assertEqual(encounter(self.fast, self.img), {"scene": "auto_battle"})
        for labels in ({63: line("自动战斗中")}, {1102: line("结束自动战斗")},
                       {63: line("自动战斗中"), 1102: line("开始战斗")}):
            self.labels = labels
            self.assertIsNone(encounter(self.fast, self.img))

    def test_both_scenes_reject_defeat_revival_charges_and_confirmation(self):
        for automatic in (False, True):
            if automatic:
                self.automatic()
            for warning in ("DEFEAT", "挑战失败", "戰鬥失敗", "复活", "購買", "费用", "消耗金币", "钻石×10",
                            "支付", "確 認", "取消", "RETRY", "前往下一个战斗"):
                with self.subTest(automatic=automatic, warning=warning):
                    self.screen.append(line(warning))
                    self.assertIsNone(encounter(self.fast, self.img))
                    self.screen.pop()


class EncounterReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 禁止设备连接与触控，仅用本机存档原图。goal_current.png 为可变截图，不能固化成回归样本。
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        cls.reader = SavedFrameTests()

    def test_auto_battle_and_field_replay(self):
        folder = self.reader.runs / "20261212_112428"
        for step in (47, 48):
            img = self.reader.image(folder / f"step_{step:03d}.jpg")
            self.assertEqual(encounter(self.reader.fast, img), {"scene": "auto_battle"})
        self.assertIsNone(encounter(self.reader.fast, self.reader.image(folder / "step_045.jpg")))

    def test_kaylo_dialogue_identified_without_skip_coordinates(self):
        # 保留游戏原始画面在本机，回放只检查场景，不接受任何可派发的落点。
        from map_collection import Route, inspect_frame
        img = self.reader.image(self.reader.runs / "regression_frames/kaylo_dialogue.png")
        route = Route("all", True, [], {}, hunt_chests=True)
        route.pack, route.physical, route.phase = 4, "凯洛山", "verify"
        self.assertEqual(inspect_frame(self.reader.fast, None, None, img, route),
                         {"scene": "story_interruption"})

    def test_victory_replay(self):
        # 如需复核新一场现场结算，可临时指定该场胜利页的路径。
        default = self.reader.runs / "regression_frames" / "victory_leave.png"
        img = self.reader.image(Path(os.environ.get("BD2_REPLAY_VICTORY_FRAME", default)))
        result = encounter(self.reader.fast, img)
        self.assertEqual(result["scene"], "victory")
        x, y = result["leave"]
        self.assertTrue(1104 <= x*1.28 <= 1148 and 650 <= y*.72 <= 675)
