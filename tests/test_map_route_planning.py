"""收集任务的离线路线回放。图像为合成道路，输入不会传给实际游戏。"""
import json
import unittest
from contextlib import redirect_stderr
from io import StringIO

import numpy as np

import main
from map_collection import GUIDE, Route, point, pending_gates
from map_path import plan_walk, reachable

PACKS = json.loads(GUIDE.read_text(encoding="utf-8"))["packs"]
FIELD = {"scene": "field", "minimap": [165, 250], "pack_button": [433, 909]}
BACK = [107, 55]


def chapter_route(pack=6, survey=False):
    # 以真实卡带选择顺序初始化，避免测试绕过换卡状态。
    route = Route("chapter", True, PACKS, {}, pack, survey=survey)
    route.next(FIELD)
    route.next(dict(scene="packs", story_selected=True, targets={pack: [230, 833]}))
    route.next(FIELD)
    return route


class RoutePlanningTests(unittest.TestCase):
    def test_auto_encounter_wait_and_free_leave_only(self):
        # 不能将战斗结算当作到达。胜利后先重新读本区地图。
        battle = dict(scene="auto_battle")
        victory = dict(scene="victory", leave=[879, 922])
        r = chapter_route()
        r.next(dict(scene="map", area="施塔因之塔第6层", back=BACK, chest_count=[0, 1]))
        self.assertEqual(r.next(battle).action, "wait")
        self.assertEqual(r.next(dict(scene="unknown")).action, "wait")
        self.assertEqual(r.next(victory).fast_path_rule, "collect_leave")
        self.assertEqual(r.next(FIELD).fast_path_rule, "collect_minimap")
        self.assertEqual(r.next(dict(victory, leave=[689, 800])).action, "pause_for_human")
        self.assertEqual(chapter_route(survey=True).next(victory).action, "pause_for_human")
        self.assertEqual(r.next(dict(scene="blocked", reason="复活")).action, "pause_for_human")

    def test_only_occluded_nearby_gates_are_retained(self):
        # 一个地图两座灰阵。只在本区头像遮住图标时续用它，不把亮阵当作新灰阵。
        a, b = [425, 403], [279, 456]
        row = {"dim_gates": [a, b]}
        screen = {"player": [416, 413]}
        self.assertEqual(pending_gates(screen, row), [a])
        self.assertEqual(pending_gates(screen, row, lit=True), [])
        self.assertEqual(pending_gates(dict(screen, gates=[a]), row), [])
        self.assertEqual(pending_gates(dict(screen, dim_gates=[b]), row), [b, a])

    def test_repeated_direction_does_not_force_an_early_map_or_pause(self):
        # 时间和小地图位移在护栏中独立测试，路线层不能在第二步提前覆盖决定。
        r = chapter_route()
        r.next(dict(scene="map", area="施塔因之塔第6层", back=BACK, chest_count=[0, 1]))
        for _ in range(4):
            self.assertEqual(r.next(dict(FIELD, model=True, walk=[450, 450])).fast_path_rule, "collect_walk")
        self.assertEqual(r.relocate(FIELD["minimap"]).fast_path_rule, "collect_minimap")
        self.assertFalse(r.record(r.area)["checked"])

    def test_new_chest_seen_immediately_after_walking(self):
        # 移动后箱子刚进视野，不可先开图错过它。
        r = chapter_route()
        r.next(dict(scene="map", area="施塔因之塔第6层", back=BACK, chest_count=[0, 1],
                    player=[300, 451], plan={"heading": [633, 366]}))
        self.assertEqual(r.next(FIELD).fast_path_rule, "collect_walk")
        self.assertEqual(r.next(dict(FIELD, chest=[680, 389])).fast_path_rule, "collect_chest")

    def test_real_paths_need_contiguous_roads_and_no_stuck_repeat(self):
        img = np.zeros((720, 1280, 3), np.uint8)
        img[288:374, 302:571] = [184, 194, 201]
        start, target = [300, 452], [421, 452]
        direction = plan_walk(img, start, [target], [], [], "西侧", True)
        self.assertTrue(direction["toward_gate"])
        self.assertGreater(direction["heading"][0], 500)
        self.assertIsNotNone(point(direction["heading"], "walk"))
        self.assertIsNone(plan_walk(img, start, [target], [], [start, start], "", True))
        img[:, 422:460] = 0
        self.assertIsNone(plan_walk(img, start, [target], [], [], "", False))
        self.assertIsNone(plan_walk(img, None, [target], [], [], "", True))
        self.assertNotIn((1, 1), reachable(np.eye(2, dtype=bool), (0, 0))[0])

    def test_all_guided_areas_support_reposition_activate_and_confirm(self):
        # 各攻略名称均需可用。这里提供理想的识别结果，不代表游戏实测。
        for pack in PACKS:
            for area in pack["areas"]:
                with self.subTest(chapter=pack["id"], area=area["name"]):
                    r = chapter_route(pack["id"])
                    page = dict(scene="map", area=area["name"], back=BACK, player=[300, 451],
                                dim_gates=[[320, 400]], chest_count=[0, area["chests"]])
                    self.assertEqual(r.next(dict(page, plan={"heading": [630, 365]})).fast_path_rule, "collect_back")
                    self.assertEqual(r.next(FIELD).fast_path_rule, "collect_walk")
                    self.assertEqual(r.next(FIELD).fast_path_rule, "collect_minimap")
                    self.assertEqual(r.next(dict(page, plan={"near_gate": True})).fast_path_rule, "collect_back")
                    self.assertEqual(r.next(dict(FIELD, dark_gate=True, hand=[682, 780])).fast_path_rule, "collect_hand")
                    self.assertEqual(r.next(dict(FIELD, lit_gate=True)).fast_path_rule, "collect_minimap")
                    self.assertEqual(r.next(dict(page, dim_gates=[])).fast_path_rule, "collect_back")
                    self.assertEqual(r.next(dict(FIELD, chest=[548, 452])).fast_path_rule, "collect_chest")
                    self.assertEqual(r.next(dict(FIELD, model=True)).fast_path_rule, "collect_minimap")
                    r.next(dict(page, dim_gates=[], chest_count=[1, area["chests"]]))
                    row = r.record(area["name"])
                    self.assertEqual(row["count_increases"], 1)
                    self.assertEqual(row["gate"], "lit_on_site")

    def test_map_preview_is_never_a_visit_even_with_chests_and_gates(self):
        route = chapter_route(survey=True)
        # 盘点可读数字和图标，绝不发起寻路或开箱。
        first = dict(scene="map", area="施塔因之塔第6层", right=[515, 488], back=BACK)
        self.assertEqual(route.next(first).fast_path_rule, "collect_right")
        page = dict(scene="map", area="施塔因之塔第7层", back=BACK, gate=[350, 456],
                    chest_count=[0, 1], dim_gates=[[310, 420]])
        self.assertEqual(route.next(page).fast_path_rule, "collect_end")
        row = route.record(page["area"])
        self.assertTrue(row["previewed"])
        self.assertFalse(row["visited"])
        self.assertEqual(row["gate"], "unverified")
        self.assertEqual(row["chests"], [0, 1])
        self.assertTrue(main.parse_args(["--collect-map", "all", "--survey-only"]).survey_only)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main.parse_args(["--survey-only"])

    def test_cross_area_allows_only_one_immediate_free_move(self):
        r = chapter_route()
        first = dict(scene="map", area="施塔因之塔第6层", back=BACK, chest_count=[1, 1],
                     exits={"施塔因之塔第7层": [311, 427]})
        prompt = dict(scene="travel", confirm=[575, 626])
        self.assertEqual(r.next(first).fast_path_rule, "collect_gate")
        self.assertEqual(r.next(prompt).fast_path_rule, "collect_travel")
        self.assertEqual(r.next(prompt).action, "pause_for_human")
        r = chapter_route()
        r.next(first)
        r.next({"scene": "loading"})
        self.assertEqual(r.next(prompt).action, "pause_for_human")

    def test_only_template_can_click_cropped_chest_and_must_verify(self):
        r = chapter_route()
        page = dict(scene="map", area="施塔因之塔第6层", back=BACK, chest_count=[0, 1])
        r.next(page)
        self.assertIsNone(point([11.7, 530.6], "chest"))
        self.assertEqual(r.next(dict(FIELD, edge_chest=[11.7, 530.6])).fast_path_rule, "collect_edge_chest")
        self.assertEqual(r.next(dict(FIELD, model=True)).fast_path_rule, "collect_minimap")
        r.next(dict(page, chest_count=[1, 1]))
        self.assertEqual(r.record(r.area)["count_increases"], 1)
