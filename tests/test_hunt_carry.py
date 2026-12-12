"""矿山走位误举物件的现场回放，不连接游戏设备。"""
import unittest
from pathlib import Path

from map_collection import Route, interrupted_walk
from map_vision import observe


class CarryTests(unittest.TestCase):
    def test_cancel_only_our_own_walk_once(self):
        # 无前序走位的搬运状态归玩家处理，禁止直接放下或连续点击。
        carrying = dict(scene="carrying", put_down=[682.8,784.7])
        route = Route("all", True, [], {}, hunt_chests=True)
        self.assertEqual(route.next(carrying).action, "pause_for_human")
        route.physical, route.phase = "封锁矿山", "survey_walk"
        route.heading, route.segment = [500,280.6], [0,-16]
        action = route.next(dict(scene="field", hand=[682,785], minimap=[165,250]))
        self.assertEqual(action.fast_path_rule, "collect_walk")
        self.assertLess(action.x, 435)
        self.assertIsNone(route.segment)
        self.assertEqual(route.next(carrying).fast_path_rule, "collect_put_down")
        self.assertEqual(route.next(carrying).action, "pause_for_human")
        self.assertEqual(route.next(dict(scene="field",minimap=[165,250])).fast_path_rule, "collect_minimap")

    def test_mine_object_and_prior_walk(self):
        # 实图中 121 为手掌，122–128 为向下箭头。地图变化或蓝光消失都不能放下。
        d = Path(__file__).resolve().parents[1]/"runs"/"20261212_140709"
        if not (d/"step_121.jpg").is_file():
            self.skipTest("无可选矿山搬运回放")
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        reader = SavedFrameTests()
        fast = reader.fast
        for n in (121, 122, 128):
            img = reader.image(d / f"step_{n}.jpg")
            self.assertEqual(observe(fast,img)["scene"], "field" if n == 121 else "carrying")
        self.assertTrue(interrupted_walk(d,fast,img))
        # 另一段轨道的画面相似，但位置不同，不能沿用先前的走位证据。
        self.assertFalse(interrupted_walk(d,fast,reader.image(d/"step_118.jpg")))
        idle = d.parent / "20261212_141306" / "latest_help.png"
        if idle.exists():
            self.assertTrue(interrupted_walk(d,fast,reader.image(idle)))
        changed = img.copy()
        changed[96:265,125:296] = 0
        self.assertFalse(interrupted_walk(d,fast,changed))
        changed = img.copy()
        changed[160:380,575:700] = 0
        self.assertNotEqual(observe(fast,changed)["scene"],"carrying")
        route = Route("all",True,[],{},hunt_chests=True)
        result = route.next(dict(observe(fast,img),interrupted_walk=True))
        self.assertEqual(result.fast_path_rule, "collect_put_down")
        self.assertEqual(route.phase, "choose")
