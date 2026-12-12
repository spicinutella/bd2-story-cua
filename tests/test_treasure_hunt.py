"""攻略寻宝回归。只使用小型模拟画面和已保存的识别结果。"""
import contextlib
import io
import json
import unittest

import numpy as np

from main import parse_args
from map_collection import GUIDE, Route
from map_path import continue_segment, guide_views, plan_walk
from map_tour import map_targets, itinerary

PACKS = json.loads(GUIDE.read_text(encoding="utf-8"))["packs"]
FIELD = dict(scene="field", minimap=[165, 250])
FOREST = dict(scene="map", area="卢戈森林", chest_count=[1, 3], player=[241, 514],
              back=[107, 55], dim_gates=[[393, 690]], gates=[[218, 549]])


def start():
    """从主角当前地图开始，打开的第一张地图用来记录基准计数。"""
    route = Route("current", True, PACKS, {}, hunt_chests=True)
    route.next(FIELD)
    return route


class TreasureTests(unittest.TestCase):
    def test_hunt_rejects_conflicting_cli_options(self):
        args = ["--collect-map", "chapter", "--chapter", "1", "--hunt-chests"]
        self.assertTrue(parse_args(args).hunt_chests)
        for bad in (["--hunt-chests"], args+["--no-field-chests"], args+["--survey-only"],
                    args+["--no-knowledge-base"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                parse_args(bad)

    def test_full_counter_retains_an_unreachable_grey_gate(self):
        # 没有安全道路时保留缺口，不去点击灰色图标。
        route = start()
        self.assertEqual(route.next(dict(FOREST, chest_count=[3, 3])).fast_path_rule, "collect_end")
        self.assertTrue(route.done)
        self.assertIn("灰色阵点", route.record(route.area)["pending_reason"])

    def test_take_gates_on_the_path_then_return_for_detours(self):
        # 同一路段顺路点亮，在反方向的阵等到收齐宝箱后才规划。
        bgr = np.zeros((720, 1280, 3), np.uint8)
        bgr[300:400, 256:599] = (181, 193, 202)
        for gate, collecting, expect_gate in (([340,487],True,True), ([300,487],True,False),
                                              ([300,487],False,True)):
            plan = plan_walk(bgr, [320,487], [gate], [], [], "", collecting,
                             guided=True, chest_views=[[411,487]])
            self.assertEqual(plan["toward_gate"], expect_gate)

    def test_one_itinerary_reuses_stops_and_skips_white_rings(self):
        # 按入口一次排出站点，途中即使改变朝向也须保留后续路线。
        img = np.zeros((720,1280,3), np.uint8)
        img[300:400,256:599] = [181,193,202]
        points = [[284,485], [401,485]]
        row = {"guide_projection": {"views": points, "gates": [[234,485],[347,485]]}}
        obs = dict(player=[251,485], gates=[[235,485]])
        views = map_targets(img, {}, obs, row)
        self.assertEqual(obs["dim_gates"], [[347,485]])
        row["itinerary"] = itinerary(img, obs, row, views, obs["dim_gates"])
        self.assertEqual([stop["kind"] for stop in row["itinerary"]], ["chest", "gate", "chest"])
        obs["player"] = points[0]
        self.assertEqual(itinerary(img, obs, row, views, obs["dim_gates"]), row["itinerary"][1:])
        # 完成箱数后只走余下的灰阵，地图已亮时清空计划。
        self.assertEqual(itinerary(img, obs, row, [], obs["dim_gates"]), row["itinerary"][1:2])
        self.assertEqual(itinerary(img, obs, row, [], []), [])

    def test_full_counter_walks_to_grey_gate_and_checks_on_site(self):
        # 一个区域内可以同时有白环与灰阵，不能把看到的白环归到目标头上。
        r = start()
        gate = FOREST["dim_gates"][0]
        full = dict(FOREST, chest_count=[3,3])
        self.assertIn("灰色", r.next(dict(full, seen_dim=[gate], plan={"heading":[695,435], "toward_gate":True,
                                                       "target_gate":gate})).thought)
        self.assertEqual(r.next(FIELD).fast_path_rule, "collect_walk")
        self.assertEqual(r.next(dict(FIELD, dark_gate=True, hand=[682,785])).fast_path_rule, "collect_hand")
        self.assertEqual(r.next(dict(FIELD, gate_glow=True, hand=[682,785])).fast_path_rule, "collect_minimap")
        self.assertEqual(r.record(r.area)["gate"], "unverified")
        r.lit_on_arrival = True  # 同一阵心白环匹配由实机回放单独验证。
        result = r.next(dict(full, player=gate, dim_gates=[], activated=gate))
        self.assertEqual(result.fast_path_rule, "collect_end")
        self.assertEqual(r.record(r.area)["activated_icons"], [gate])

    def test_real_chest_beats_nearby_gate_then_rereads_counter(self):
        route = start()
        plan = {"chest_view": True, "heading": [695, 434]}
        self.assertIn("南段路边", route.next(dict(FOREST, plan=plan)).thought)
        self.assertEqual(route.next(FIELD).fast_path_rule, "collect_walk")
        self.assertEqual(route.next(dict(FIELD, chest=[465, 390], gate_ground=[303, 375])).fast_path_rule,
                         "collect_chest")
        self.assertEqual(route.next(dict(FIELD, chest=[498, 510], near_chest=True,
                                         hand=[682, 785])).fast_path_rule, "collect_hand")
        self.assertEqual(route.next(FIELD).fast_path_rule, "collect_minimap")
        self.assertEqual(route.record(route.area)["count_increases"], 0)
        route.next(dict(FOREST, chest_count=[2, 3], plan=plan))
        self.assertEqual(route.record(route.area)["count_increases"], 1)

    def test_multiple_guide_directions_and_exact_points(self):
        # 地图上的方向对应可行走的观察点。真实坐标比文字方向优先，不能用作场景点击。
        grid = np.ones((45, 65), bool)
        dist = {(x,y): x+y for x in range(3,60) for y in range(3,40)}
        self.assertEqual(guide_views(grid, dist, "西北尽头、中部、南端"), [(3, 3), (31, 21), (31, 39)])
        bgr = np.zeros((720, 1280, 3), np.uint8)
        bgr[300:400, 256:599] = (181, 193, 202)
        opts = bgr, [320, 487], [], [], [], "西北尽头", True
        self.assertLess(plan_walk(*opts, guided=True)["heading"][0], 500)
        self.assertGreater(plan_walk(*opts, guided=True, chest_views=[[410, 487]])["heading"][0], 500)

    def test_short_intervals_follow_actual_motion_only(self):
        # 模拟一段直路，允许连续点，但在偏航、接近拐角或丢失定位时重读地图。
        for motion in (None, (0,0), (-12,0), (2,12), (32,0)):
            self.assertIsNone(continue_segment([40,0], motion))
        r = start()
        r.next(dict(FOREST, plan={"heading": [707,490], "segment": [48,0]}))
        self.assertEqual(r.next(FIELD).fast_path_rule, "collect_walk")
        self.assertEqual(r.next(dict(FIELD, motion=(12,0))).fast_path_rule, "collect_walk")
        self.assertEqual(r.next(dict(FIELD, motion=(11,0), chest=[440,510])).fast_path_rule, "collect_chest")

    def test_crossing_does_not_consume_the_next_encounter_waits(self):
        # 第 1 章跨区动画结束，刚走两步即遇敌。战斗开场没有 HUD，先等候再判断。
        r = start()
        r.phase = "cross"
        for _ in range(5):
            self.assertEqual(r.next({"scene":"unknown"}).action, "wait")
        r.next(FIELD)
        r.next(FIELD)
        r.next(dict(FOREST, plan={"heading":[405,480]}))
        self.assertEqual(r.next(FIELD).fast_path_rule, "collect_walk")
        self.assertEqual(r.next({"scene":"unknown"}).action, "wait")
        self.assertEqual(r.next({"scene":"auto_battle"}).fast_path_rule, "collect_battle_wait")
        self.assertEqual(r.next({"scene":"blocked","reason":"战败"}).action, "pause_for_human")

    def test_walking_can_pick_up_a_chest_without_a_distinct_chest_action(self):
        # 第 1 章深处实测，最后一箱在沿路补点时自动领取。
        r = start()
        r.next(dict(FOREST, chest_count=[2,3], plan={"heading":[570,585]}))
        self.assertEqual(r.next(FIELD).fast_path_rule, "collect_walk")
        self.assertEqual(r.next(FIELD).fast_path_rule, "collect_minimap")
        self.assertEqual(r.record(r.area)["count_increases"], 0)
        r.next(dict(FOREST, chest_count=[3,3], dim_gates=[]))
        self.assertEqual(r.record(r.area)["count_increases"], 1)
        self.assertIsNone(r.walk_origin)

    def test_real_gain_clears_old_warning_and_allows_a_long_return_trip(self):
        # 第一只宝箱前经过旧木箱，开箱成功后应能继续返程，不能继承旧的误报。
        r = start()
        plan = {"heading": [570, 585]}
        r.next(dict(FOREST, plan=plan))
        row = r.record(r.area)
        row["track"] = [FOREST["player"]] * 95
        row.update(ignore_chest_at=FOREST["player"], unconfirmed_interactions=2,
                   pending_reason="箱体未确认拾取，先复查其他位置")
        r.next(FIELD)
        r.next(FIELD)
        r.next(dict(FOREST, chest_count=[2, 3], plan=plan))
        self.assertEqual(row["last_gain_track"], 95)
        self.assertFalse(row["pending_reason"])
        self.assertNotIn("ignore_chest_at", row)
        r.next(FIELD)
        r.next(FIELD)
        r.next(dict(FOREST, chest_count=[2, 3], plan=plan))
        self.assertEqual(len(row["track"]), 97)
        self.assertEqual(row["last_gain_track"], 95)

    def test_approach_edge_box_without_clicking_hud(self):
        # 卢戈森林实测箱子与右边任务区域重叠，先走地面，近处重新确认再点击。
        r = start()
        r.next(dict(FOREST, plan={"heading": [300,490], "segment": [-48,0]}))
        step = r.next(dict(FIELD, chest_direction=[962.5,338.9]))
        self.assertEqual(step.fast_path_rule, "collect_walk")
        self.assertTrue(500 < step.x < 716 and 245 < step.y < 528)
        self.assertIsNone(r.segment)
        self.assertEqual(r.next(dict(FIELD, chest=[706,409])).fast_path_rule, "collect_chest")
        self.assertEqual(r.next(FIELD).fast_path_rule, "collect_minimap")
        self.assertEqual(r.record(r.area)["count_increases"], 0)

    def test_achievement_does_not_lose_confirmation_or_a_new_position(self):
        # 用实机最后一次开箱的事件顺序，验证延迟读取仍能给正确的区域加一。
        r = start()
        r.next(dict(FOREST, chest_count=[2,3], plan={"heading": [500,295]}))
        row = r.record(r.area)
        row.update(relocations=3, model_stalled=True, pending_reason="多次重新定位后没有前进")
        r.next(dict(FIELD, chest=[410,562]))
        r.next(FIELD)
        self.assertEqual(r.next({"scene":"loading"}).action, "wait")
        self.assertEqual(r.next(dict(FOREST, chest_count=[3,3], player=[298,435])).fast_path_rule,
                         "collect_end")
        self.assertEqual((row["count_increases"], row["relocations"]), (1, 0))
        self.assertNotIn("model_stalled", row)
