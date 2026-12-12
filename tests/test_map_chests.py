"""地图目标定位只使用内存中的截图与模拟结果，测试不连接游戏。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from map_chests import field_targets


class GateTests(unittest.TestCase):
    def setUp(self):
        # 模拟两侧石刻的识别框，单独测试几何位置和发光排除规则。
        self.fast = Mock(enabled=True, enable_field_chests=False, _ready=True, _templates_ready=True)
        self.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.frame[::2] = 70
        self.set_stones(640, 385)

    def set_stones(self, x, y, gap=127):
        self.fast._match_template.side_effect = [
            SimpleNamespace(box=[x-82, y+12, 44, 37]), SimpleNamespace(box=[x-82+gap, y+22, 42, 34])]

    def test_dark_gate_needs_both_stones_and_close_center(self):
        self.assertEqual(field_targets(self.fast, self.frame), {"gate_ground": [500, 534.7], "dark_gate": True})
        self.set_stones(424, 233)
        self.assertEqual(field_targets(self.fast, self.frame), {"gate_ground": [331.2, 323.6]})
        self.set_stones(640, 385, gap=145)
        self.assertEqual(field_targets(self.fast, self.frame), {})
        self.fast._match_template.side_effect = [SimpleNamespace(box=[558, 397, 44, 37]), None]
        self.assertEqual(field_targets(self.fast, self.frame), {})

    def test_luminous_stones_noisy_center_and_blank_screen(self):
        # 模拟灯柱遮住阵心但边缘仍有绿光，以及过曝、全黑等无从确认的场景。
        self.frame[420:425, 560:565] = [99, 132, 89]
        self.assertEqual(field_targets(self.fast, self.frame), {})
        for fill in (0, 235):
            self.set_stones(640, 385)
            self.frame[:] = fill
            self.assertEqual(field_targets(self.fast, self.frame), {})

    def test_no_input_when_resolution_or_templates_unusable(self):
        self.assertEqual(field_targets(self.fast, self.frame[:, :640]), {})
        self.fast._templates_ready = False
        self.assertEqual(field_targets(self.fast, self.frame), {})
        self.fast._match_template.assert_not_called()


class ChestReplayTests(unittest.TestCase):
    def test_ghost_field_next_to_gate_only_steps_on_ground(self):
        # 阵旁的明亮箱子在技能区。只有在已核实的缺箱点才可短移，不按手掌或技能。
        import json
        from PIL import Image
        from map_collection import GUIDE, Route, inspect_frame
        folder = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern"
        if not all((folder / f"dead19_{key}.png").exists() for key in ("gate", "box", "loot")):
            self.skipTest("缺少亡灵游地阵旁箱体回放")
        for key in ("gate", "box", "loot"):
            with Image.open(folder / f"dead19_{key}.png") as source:
                im = source.convert("RGB")
            frame = np.asarray(im)[:, :, ::-1].copy()
            targets = field_targets(self.fast, frame)
            self.assertNotIn("chest", targets)
            if key == "loot":
                self.assertNotIn("chest_direction", targets)
                continue
            self.assertIn("chest_direction", targets)
            route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
            route.wanted = route.pack = 19
            route.phase, route.physical, route.atlas_mode = "search", "亡灵游地", True
            route.pending_areas.add(route.physical)
            route.record(route.physical).update(chests=[0,1], last_player=[475,441.7],
                                                guide_projection={"views":[[474.2,437.3]]})
            result = route.next(inspect_frame(self.fast, None, im, frame, route))
            self.assertEqual(result.fast_path_rule, "collect_walk")
            self.assertTrue(500 < result.x < 626 and result.y < 650)

    @classmethod
    def setUpClass(cls):
        # 复用封禁所有设备输入的控制器，以及仓库已有的矿井、金箱、挂灯回放。
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        cls.reader = SavedFrameTests()
        cls.fast = cls.reader.fast
        cls.strip = cls.reader.image(Path(__file__).parent / "fixtures/field_chest_replay.jpg")

    def picture(self, tile, x=436, y=183):
        # 只取落在屏幕内的部分，分别模拟左、右边缘的箱体。
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        left, right = max(x, 0), min(x+200, 1280)
        frame[y:y+142, left:right] = self.strip[tile*142:(tile+1)*142, left-x:right-x]
        return frame

    def test_mine_gold_and_partially_occluded_nearby_chest(self):
        for tile in (0, 1):
            result = field_targets(self.fast, self.picture(tile))
            self.assertNotIn("near_chest", result)
            x, y = result["chest"]
            self.assertLess(abs(x*1.28 - 526), 15)
            self.assertLess(abs(y*.72 - 256), 16)
        near = field_targets(self.fast, self.picture(2, 538, 280))
        self.assertTrue(near["near_chest"])
        self.assertLess(abs(near["chest"][0] - 500), 10)

    def test_lab_tank_only_clicks_exposed_lock_clear_of_skills(self):
        # 靠近前锁扣被技能栏遮住，靠近后箱体右侧被培养罐遮住。只点左锁。
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay/200621"
        if not all((root / f"step_{i}.jpg").is_file() for i in (144, 145, 147)):
            self.skipTest("缺少量产设施入口回放")
        for i in (144, 145):
            frame = self.reader.image(root / f"step_{i}.jpg")
            self.assertIn("chest_direction", field_targets(self.fast, frame))
            self.assertNotIn("chest", field_targets(self.fast, frame))
        frame = self.reader.image(root / "step_147.jpg")
        x, y = field_targets(self.fast, frame)["chest"]
        self.assertAlmostEqual(x*1.28, 780, delta=3)
        self.assertAlmostEqual(y*.72, 403, delta=3)
        frame[320:449, 730:812] = 0
        self.assertNotIn("chest", field_targets(self.fast, frame))

    def test_left_edge_lock_requires_visible_outline(self):
        frame = self.picture(1, -104, 341)
        x, y = field_targets(self.fast, frame)["chest"]
        self.assertTrue(9 <= x <= 15 and 530 <= y <= 590)
        # 保留锁扣但遮住箱底，不能将孤立的纹理当作可开箱目标。
        frame[434:490, :120] = 0
        self.assertEqual(field_targets(self.fast, frame), {})

    def test_reject_lamp_and_hud_even_when_template_visible(self):
        for frame in (self.picture(3), self.picture(3, -104, 341),
                      self.picture(1, 46, 120), self.picture(1, 910, 406)):
            self.assertEqual(field_targets(self.fast, frame), {})

    def test_blue_chest_at_screen_edges_is_direction_only(self):
        # 右侧任务栏、顶部、小地图和技能区都只能提示移动方向。
        for x, y in ((1142, 171), (450, 0), (38, 147), (996, 440)):
            with self.subTest(x=x, y=y):
                result = field_targets(self.fast, self.picture(0, x, y))
                self.assertEqual(set(result), {"chest_direction"})
                cx, cy = result["chest_direction"]
                self.assertLess(abs(cx*1.28 - x - 90), 5)
                self.assertLess(abs(cy*.72 - y - 80), 5)
        # 即使仍有模板中的箱盖，缺失右边缘或底部的蓝光也要拒绝。
        frame = self.picture(0, 1142, 171)
        frame[:, 1260:] = 0
        self.assertEqual(field_targets(self.fast, frame), {})
        frame = self.picture(0, 1142, 171)
        frame[290:] = 0
        self.assertEqual(field_targets(self.fast, frame), {})

    def test_lugo_forest_blue_outline_replay(self):
        # 本地实机帧仅作离线回放，不作为识别模板或仓库素材。
        folder = Path(__file__).resolve().parents[1] / "runs/hunt_replay"
        paths = [folder / f"step_{i:03d}.jpg" for i in (70, 72, 75)]
        if not all(path.is_file() for path in paths):
            self.skipTest("缺少可选的卢戈森林回放截图")
        background = self.reader.image(paths[-1])
        self.assertEqual(field_targets(self.fast, background), {})
        for path in paths[:2]:
            frame = self.reader.image(path)
            result = field_targets(self.fast, frame)
            self.assertEqual(set(result), {"chest_direction"})
            self.assertGreater(result["chest_direction"][0], 950)
            # 将实际箱体移入安全区域及队长附近，验证两阶段结果互斥。
            for x, y in ((300, 140), (578, 303)):
                moved = background.copy()
                moved[y:y+115, x:x+110] = frame[197:312, 1170:]
                target = field_targets(self.fast, moved)
                self.assertNotIn("chest_direction", target)
                self.assertLess(abs(target["chest"][0]*1.28 - x - 62), 5)
                self.assertEqual(bool(target.get("near_chest")), x == 578)

    def dim_chest(self, x, y):
        # 对已有金箱图块施加暗处色调及箱盖阴影，保留锁孔和箱体双侧的反光边。
        frame = self.picture(1, x, y)
        tile = frame[y:y+142, x:x+200]
        tile[:] = np.clip((tile.astype(np.float32)/255)**4*204 + [0, 10, 30], 0, 255)
        tile[:44, 91:136] //= 4
        return frame

    def test_dim_chest_with_shadowed_chain(self):
        # 半尺寸模板要能适应奇偶像素对齐，只有在角色旁边才标为近距离。
        for x, y in ((436, 182), (437, 182), (436, 183), (437, 183), (558, 298)):
            with self.subTest(x=x, y=y):
                result = field_targets(self.fast, self.dim_chest(x, y))
                self.assertEqual(bool(result.get("near_chest")), x == 558)
                cx, cy = result["chest"]
                self.assertLess(abs(cx*1.28 - x - 82), 4)
                self.assertLess(abs(cy*.72 - y - 68), 4)

    def test_dim_lock_needs_body_gold_and_clear_play_area(self):
        # 顶部残片、按钮区、只有右半边的锁扣和灰色杂物都不能触发开箱。
        for x, y in ((440, 0), (32, 109), (995, 152), (920, 418)):
            self.assertEqual(field_targets(self.fast, self.dim_chest(x, y)), {})
        frame = self.dim_chest(436, 183)
        frame[:, :522] = 0
        self.assertEqual(field_targets(self.fast, frame), {})
        frame = self.dim_chest(436, 183)
        frame[:] = frame[:, :, 1:2]
        self.assertEqual(field_targets(self.fast, frame), {})
