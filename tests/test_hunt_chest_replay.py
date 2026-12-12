"""复查寻宝中短暂出现的箱子。只使用内存画面，不连接游戏或调用模型。"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from map_chests import _chest, field_targets, model_chest_supported, tavern_paving
from map_collection import point


class WhiteRimTests(unittest.TestCase):
    def test_model_rejects_invalid_frame_or_target(self):
        # 错误尺寸、非数值和控件坐标都不能用于定位模型给出的箱体。
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for xy in (None, [True, 500], [400, float("nan")], [890, 744], [200, 160]):
            self.assertFalse(model_chest_supported(frame, xy))
        self.assertFalse(model_chest_supported(frame[:360], [345, 650]))

    def test_weak_lock_must_have_all_four_edges(self):
        # 与半尺寸矿井模板的偏移对应，箱心换算后是 (526,400)。
        fake = Mock()
        fake._recognize.return_value = SimpleNamespace(box=(244, 195, 23, 21), score=.75)
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        edges = [(360, 442, 473, 476), (360, 442, 580, 583),
                 (360, 363, 473, 583), (439, 442, 473, 583)]
        for top, bottom, left, right in edges:
            frame[top:bottom, left:right] = 220
        self.assertEqual(_chest(fake, frame), {"chest": [410.9, 555.6]})
        # 缺少任意一面、中央整块发亮或只有锁扣都不能用作开箱证据。
        for top, bottom, left, right in edges:
            broken = frame.copy()
            broken[top:bottom, left:right] = 0
            self.assertEqual(_chest(fake, broken), {})
        frame[361:440, 474:581] = 230
        self.assertEqual(_chest(fake, frame), {})

    def test_cool_gold_lock_needs_tint_and_safe_touch_target(self):
        # 不依赖本机回放。以箱心 (118,587) 合成蓝色外圈和偏绿的金锁。
        fake = Mock()
        fake._recognize.return_value = SimpleNamespace(box=(67, 277, 18, 25), score=.805)
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for top, bottom, left, right in ((540, 635, 65, 68), (540, 635, 173, 176),
                                         (540, 543, 65, 176), (632, 635, 65, 176)):
            frame[top:bottom, left:right] = [186, 155, 102]
        self.assertEqual(_chest(fake, frame), {})
        frame[594:613, 148:171] = [88, 104, 80]
        self.assertEqual(_chest(fake, frame), {"chest": [125.0, 834.7]})
        # 箱体仍在允许区内，但下移后锁眼已进入底部遮罩。
        fake._recognize.return_value = SimpleNamespace(box=(67, 280, 18, 25), score=.805)
        self.assertEqual(_chest(fake, np.roll(frame, 6, axis=0)), {})


class HuntChestReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 实机帧由本地回放提供。Maa 测试控制器拒绝设备截图和点击。
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        cls.reader = SavedFrameTests()

    def frame(self, run, step):
        path = self.reader.runs / "hunt_replay" / run / f"step_{step:03d}.jpg"
        if not path.is_file():
            path = self.reader.runs / f"20261212_{run}" / path.name
        if not path.is_file():
            self.skipTest(f"缺少可选的实机回放 {run}/{path.name}")
        return self.reader.image(path)

    def targets(self, run, step):
        return field_targets(self.reader.fast, self.frame(run, step))

    def test_forest_sw_corner_gives_ground_direction_only(self):
        # 只露出右半箱，按钮区外的安全地面由路线层决定。抹去白边后不能继续跟随。
        frame = self.frame("182017", 322).copy()
        self.assertEqual(_chest(self.reader.fast, frame), {"chest_direction": [25.0, 861.1]})
        frame[570:672, 53:77] = 0
        self.assertEqual(_chest(self.reader.fast, frame), {})

    def test_terrace_moves_off_the_task_bar_then_uses_lock(self):
        # 首帧的任务按钮盖住金锁。移动后只允许点击露出来的锁扣，开箱后不再匹配。
        folder = self.reader.runs / "hunt_replay" / "tavern"
        if not (folder / "road.png").exists():
            self.skipTest("缺少布伦城露台回放")
        road, chest, opened = [self.reader.image(folder / f"{name}.png") for name in ("road","chest","opened")]
        self.assertEqual(tavern_paving(road), [604.7, 341.7])
        self.assertIsNone(tavern_paving(opened))
        self.assertNotIn("chest", field_targets(self.reader.fast, road))
        x, y = point(field_targets(self.reader.fast, chest)["chest"], "chest")
        self.assertAlmostEqual(x*1.28, 910, delta=5)
        self.assertAlmostEqual(y*.72, 313, delta=5)
        self.assertNotIn("chest", field_targets(self.reader.fast, opened))

    def test_model_rejects_mine_crate(self):
        # 两次模型都将矿井尽头同一只无描边的装饰木箱当成了可开宝箱。
        for run, step, xy in [("135141", 29, [280,480]), ("135432", 75, [345,650])]:
            with self.subTest(run=run, step=step):
                self.assertFalse(model_chest_supported(self.frame(run, step), xy))

    def test_sewer_blue_rim_targets_the_gold_latch(self):
        # 入口处的锁扣在箱体右下侧。冷光和水面不能单独触发开箱。
        folder = self.reader.runs / "hunt_replay" / "tavern"
        for name in ("sewer1", "sewer_head"):
            with self.subTest(frame=name):
                frame = self.reader.image(folder / f"{name}.png")
                result = field_targets(self.reader.fast, frame)
                self.assertEqual(set(result), {"chest"})
                x, y = point(result["chest"], "chest")
                self.assertAlmostEqual(x*1.28, 160, delta=4)
                self.assertAlmostEqual(y*.72, 602, delta=4)
                # 去掉左边框但保留右边锁扣，或保留边框但去掉锁扣，均不允许点击。
                for top, bottom, left, right in ((568, 623, 44, 83), (560, 617, 133, 174)):
                    broken = frame.copy()
                    broken[top:bottom, left:right] = 0
                    self.assertNotIn("chest", field_targets(self.reader.fast, broken))

    def test_left_facing_lock_and_verified_loot(self):
        # 103 帧箱体仍与技能区重叠，只能向附近走。随后看清朝左的锁扣，优先点箱体。
        self.assertEqual(set(self.targets("135955", 103)), {"chest_direction"})
        for step, cx, cy in ((104, 810, 380), (106, 800, 378), (107, 755, 350), (109, 753, 350)):
            with self.subTest(step=step):
                x, y = point(self.targets("135955", step)["chest"], "chest")
                self.assertAlmostEqual(x*1.28, cx, delta=5)
                self.assertAlmostEqual(y*.72, cy, delta=5)
        # 最后一帧钻石奖励与光效不应触发再次开箱。
        self.assertNotIn("chest", self.targets("135955", 110))

    def test_model_supports_highlighted_chests(self):
        # 已确认的箱体中心和略偏移的中心均应通过复核。
        for run, step, x, y in [("115915", 34, 662.5, 436.1), ("115915", 68, 729.7, 297.2),
                                 ("115915", 71, 410.9, 562.5), ("121829", 19, 428.1, 331.9),
                                 ("121829", 66, 290.6, 593.1), ("121829", 72, 678.1, 286.1)]:
            with self.subTest(run=run, step=step):
                frame = self.frame(run, step)
                self.assertTrue(model_chest_supported(frame, [x, y]))
                self.assertTrue(model_chest_supported(frame, [x-8, y+10]))

    def test_motion_or_particle_over_lock(self):
        # 画面移动与绿色光点都会降低锁扣分数，此时仍应能识别白边完整的箱体。
        for run, step, cx, cy in [("115915", 69, 526, 400),
                                  ("121829", 63, 142, 561), ("121829", 65, 172, 535)]:
            with self.subTest(run=run, step=step):
                target = self.targets(run, step)
                self.assertEqual(set(target), {"chest"})
                x, y = point(target["chest"], "chest")
                self.assertAlmostEqual(x*1.28, cx, delta=6)
                self.assertAlmostEqual(y*.72, cy, delta=6)

    def test_controls_only_allow_direction(self):
        # 16、18 帧的小地图缩小按钮和 115 帧的技能区都不可直接点击。
        for step in (16, 18, 115):
            target = self.targets("121829", step)
            self.assertEqual(set(target), {"chest_direction"})
            self.assertIsNone(point(target["chest_direction"], "chest"))

    def test_reward_flare_and_mansion_lanterns_are_not_chests(self):
        # 开箱奖励动画、官邸地下的罐子、火把和已亮传送阵都不能触发新的开箱。
        self.assertEqual(self.targets("115915", 72), {})
        for step in (819, 820, 822, 823, 825, 826, 827):
            self.assertEqual(self.targets("124706", step), {})
