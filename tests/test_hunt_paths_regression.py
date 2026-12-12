"""离线回放寻宝道路遮挡，不连接游戏，不派发点击。"""
import os
from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from map_landmarks import landmarks
from map_mine import castle_door, mine_door, mine_player, mine_step
from map_path import cell, floor_grid, plan_walk, reachable
from map_tour import departure_plan, itinerary, mine_approach


def pos(x, y):
    # 游戏大地图像素和归一化坐标使用不同的横纵比例。
    return [x / 1.28, y / .72]


class HuntRoadTests(unittest.TestCase):
    def test_studio_lock_interrupts_gate_then_warehouse_takes_priority(self):
        # 阵和箱共用按钮。实机帧覆盖锁孔出现、开箱后消失和同一分区复读。
        import json
        from map_collection import GUIDE, Route, inspect_frame
        from test_fast_path_optimization import SavedFrameTests
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern"
        route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
        route.pack = route.wanted = 20
        route.phase, route.physical = "survey_walk", "帕莱特的工作室"
        route.model = False
        route.walking_to_gate = route.atlas_mode = True
        route.pending_areas.add(route.physical)
        row = route.record(route.physical)
        row.update(chests=[0,2], last_player=[242.2,627.8],
                   guide_projection={"views": [[274.8,278.9],[245.6,654.4]]})
        SavedFrameTests.setUpClass()

        def observe(name):
            # 只从回放取画面，绝不连接控制器。
            path = root / f"studio20_{name}.png"
            if not path.is_file():
                self.skipTest("缺少第二十章工作室实机图")
            with Image.open(path) as frame:
                im = frame.convert("RGB")
            return inspect_frame(SavedFrameTests.fast, None, im, np.asarray(im)[:,:,::-1].copy(), route)

        self.assertNotIn("chest_lock", observe("check_circle"))
        obs = observe("gatebox")
        self.assertIn("chest_lock", obs)
        self.assertEqual(route.field(obs).fast_path_rule, "collect_hand")
        self.assertFalse(route.walking_to_gate)
        self.assertEqual(route.verify_chest, (route.physical, [0,2]))
        route.opened_map = True
        route.verify_chest = None
        row.update(chests=[1,2], prior_collected=[1],
                   track=[pos(x, y) for x, y in [(289,477),(292,476),(273,469),(289,480),(278,464)]])
        obs = observe("gateverified")
        self.assertTrue(obs["dim_gates"])
        self.assertNotIn("activated", obs)
        self.assertEqual([s["kind"] for s in obs["itinerary"]], ["chest"])
        self.assertLess(obs["itinerary"][0]["point"][1], 290)

    def test_inn_at_night_is_reachable_without_reopening_gallery_chest(self):
        # 已开箱的展厅侧路与旅馆不直接相通，须先从东南路口退出。月亮图标不能变成阵。
        import json
        from map_collection import GUIDE, Route, inspect_frame
        from test_fast_path_optimization import SavedFrameTests
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern/town20_galleryverified.png"
        if not path.is_file():
            self.skipTest("缺少塔洛斯深夜之境 1/2 实机图")
        route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
        route.wanted = route.pack = 20
        route.phase, route.atlas_mode, route.opened_map = "verify", True, True
        route.physical = "塔洛斯深夜之境"
        route.pending_areas.add(route.physical)
        route.record(route.physical).update(chests=[1,2], prior_collected=[0])
        SavedFrameTests.setUpClass()
        with Image.open(path) as frame:
            im = frame.convert("RGB")
        obs = inspect_frame(SavedFrameTests.fast, None, im, np.asarray(im)[:, :, ::-1].copy(), route)
        self.assertEqual(obs["chest_count"], [1,2])
        self.assertEqual(len(obs["gates"]), 1)
        self.assertFalse(obs["dim_gates"])
        self.assertEqual([s["kind"] for s in obs["itinerary"]], ["chest"])
        self.assertLess(obs["itinerary"][0]["point"][1], 240)
        self.assertTrue(all(d > 0 for d in obs["plan"]["segment"]))

    def test_temple_bridge_reaches_blue_trees_without_crossing_the_red_door(self):
        # 同一支队伍在入口、路口、西北转角及开箱前后的实机地图。
        import json
        from map_collection import GUIDE, Route, inspect_frame
        from test_fast_path_optimization import SavedFrameTests
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern"
        names = ["door_before", "cross", "nw_spot", "north_before", "northverified"]
        frames = [root / f"temple19_{name}.png" for name in names]
        if not all(path.is_file() for path in frames):
            self.skipTest("缺少第十九章北侧石桥截图")
        route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
        route.wanted = route.pack = 19
        route.phase, route.atlas_mode, route.opened_map = "verify", True, True
        route.physical = "被遗忘的神殿"
        route.pending_areas.add(route.physical)
        SavedFrameTests.setUpClass()
        for i, path in enumerate(frames):
            with Image.open(path) as source:
                im = source.convert("RGB")
            obs = inspect_frame(SavedFrameTests.fast, None, im, np.asarray(im)[:, :, ::-1].copy(), route)
            if i == 4:
                self.assertEqual(obs["chest_count"], [1, 1])
                self.assertFalse(obs.get("plan"))
                continue
            self.assertEqual(obs["itinerary"][0]["kind"], "chest")
            dx, dy = obs["plan"]["segment"]
            if i == 0:
                self.assertLess(dx, 0)
                self.assertGreater(dy, 0)
            elif i == 3:
                self.assertGreater(dx, 0)
                self.assertLess(dy, 0)

    def test_gold_rim_in_memory_space_ignores_lamp_after_collection(self):
        # 灯光压低锁扣分数。复查全图的边框与锁扣，开箱后不能再点阵或灯柱。
        from map_chests import field_targets
        from test_fast_path_optimization import SavedFrameTests
        folder = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern"
        if not (folder / "mem18_endloot.png").exists():
            self.skipTest("缺少第一记忆空间开箱前后图")
        SavedFrameTests.setUpClass()
        def read(suffix):
            with Image.open(folder / ("mem18_end" + suffix + ".png")) as im:
                return np.asarray(im.convert("RGB"))[:, :, ::-1].copy()
        frame = read("box")
        fast = SavedFrameTests.fast
        np.testing.assert_allclose(field_targets(fast, frame)["chest"], pos(892,217), atol=3)
        self.assertNotIn("chest", field_targets(fast, read("loot")))
        frame[247:288,830:961] = 0
        self.assertNotIn("chest", field_targets(fast, frame))

    def test_altar_spawn_hides_trial_label_but_not_ring_and_bridge(self):
        # 角色压在出口上，不能靠固定位置或单独一个红色像素猜测入口。
        import json
        from map_collection import GUIDE, Route, inspect_frame
        from map_exits import covered_trial_exit
        from test_fast_path_optimization import SavedFrameTests
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/205925/step_013.jpg"
        if not path.is_file():
            self.skipTest("缺少被遮挡的祭坛西南出口")
        with Image.open(path) as frame:
            im = frame.convert("RGB")
            img = np.asarray(im)[:, :, ::-1].copy()
        SavedFrameTests.setUpClass()
        route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
        route.wanted = route.pack = 17
        route.phase, route.atlas_mode, route.opened_map = "audit", True, True
        route.pending_areas.add("试炼之路")
        route.record("试炼之路").update(chests=[0,4])
        obs = inspect_frame(SavedFrameTests.fast, None, im, img, route)
        self.assertIn("试炼之路", obs.get("exits", {}))
        self.assertIsNone(covered_trial_exit(img, dict(obs, area="试炼之路")))
        self.assertIsNone(covered_trial_exit(img, dict(obs, player=[300,520])))
        for y,x in [(524,232), (510,222), (468,274)]:
            broken = img.copy()
            broken[y:y+31,x:x+31] = 0
            self.assertIsNone(covered_trial_exit(broken, obs))
        # 代替直接点击总览头像，只用新鲜的场景帧核准桥头红剑。
        self.assertEqual(route.next(obs).fast_path_rule, "collect_back")
        root = path.parent.parent / "tavern"
        if not (root / "trial17_spawn_sword.png").is_file():
            self.skipTest("缺少桥头红剑实机帧")
        with Image.open(root / "trial17_spawn_sword.png") as frame:
            im = frame.convert("RGB")
        opened = inspect_frame(SavedFrameTests.fast, None, im, np.asarray(im)[:, :, ::-1].copy(), route)
        self.assertEqual(route.next(opened).fast_path_rule, "collect_trial_door")
        self.assertEqual(route.destination, "试炼之路")
        route.phase, route.walk_origin = "verify", ("封印祭坛", [4,4])
        route.record("封印祭坛")["tried_exits"].clear()
        # 退开后看得见整把红剑，但仍缺最后一个字，重新从实机帧判断入口。
        other = path.parent.parent / "211844/step_115.jpg"
        if not other.is_file():
            self.skipTest("缺少退回桥上的截图")
        with Image.open(other) as frame:
            im = frame.convert("RGB")
        img = np.asarray(im)[:, :, ::-1].copy()
        moved = inspect_frame(SavedFrameTests.fast, None, im, img, route)
        self.assertFalse(moved.get("covered_trial"))
        self.assertIn("试炼之路", moved["exits"])
        self.assertIsNone(covered_trial_exit(img, dict(moved, player=[206,728])))
        self.assertEqual(route.next(moved).fast_path_rule, "collect_back")
        self.assertTrue(moved["map_progress"])
        self.assertEqual(route.next(dict(scene="field", minimap=[165,250])).action, "pause_for_human")

    def test_trial_stairs_require_both_sword_and_chest(self):
        # 只在红剑与箱体同时出现时绕开台阶，不在战利品或其他地图上重复走位。
        from map_exits import trial_door, trial_skirt
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern"
        for suffix, expected in (("skirt_south",[634,653]), ("safe_east",[652,492]),
                                 ("templebox",None), ("templeloot",None), ("altar_sword",None)):
            path = root / f"trial17_{suffix}.png"
            if not path.is_file():
                self.skipTest("缺少试炼之路台阶实机帧")
            with Image.open(path) as frame:
                img = np.asarray(frame.convert("RGB"))[:, :, ::-1].copy()
            self.assertEqual(trial_skirt(img), expected)
            self.assertEqual(bool(trial_door(img)), suffix == "altar_sword")
            img[:, 900:] = 0
            self.assertIsNone(trial_skirt(img))

    def test_covered_black_market_gate_does_not_block_last_chest(self):
        # 真实黑市深处阵心截图。只剩北侧魔法装置一箱，不能误判无路或再次点亮。
        import json
        from map_collection import GUIDE, Route, inspect_frame
        from test_fast_path_optimization import SavedFrameTests
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern/deep16_north_before.png"
        if not path.is_file():
            self.skipTest("缺少第 16 章亮阵实机回放")
        with Image.open(path) as frame:
            im = frame.convert("RGB")
            img = np.asarray(im)[:, :, ::-1].copy()
        SavedFrameTests.setUpClass()
        route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
        route.pack = route.wanted = 16
        route.physical, route.phase, route.atlas_mode = "黑市深处", "verify", True
        row = route.record(route.physical)
        row.update(chests=[3,4], prior_collected=[1,3,0], activated_icons=[[296.1,601.4]])
        obs = inspect_frame(SavedFrameTests.fast, None, im, img, route)
        self.assertEqual([s["kind"] for s in obs["itinerary"]], ["chest"])
        self.assertLess(obs["plan"]["heading"][1], 500)
        self.assertNotIn("activated", obs)

    def test_corridor_chest_west_of_seal_door(self):
        # 角色出生在出口保护圈里，只有面向实机宝箱的连续路面能允许向西一步。
        from guide_alignment import project_guide
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern/court14_middle_before.png"
        if not path.is_file():
            self.skipTest("缺少中央回廊实机地图")
        with Image.open(path) as frame:
            img = np.asarray(frame.convert("RGB"))[:,:,::-1].copy()
        obs = dict(area="剑之神殿中央回廊", player=[470.3,226.4], exits={"封印指定室":[476.6,206.9]})
        views, gates = project_guide(img, obs["area"])
        plan = departure_plan(img, obs, {}, views, gates)
        self.assertLess(plan["heading"][0], 400)
        self.assertIsNone(departure_plan(img, dict(obs, exits={}), {}, views, gates))
        self.assertIsNone(departure_plan(img, obs, {"track":[obs["player"]]}, views, gates))
        img[:,578:583] = 0
        self.assertIsNone(departure_plan(img, obs, {}, views, gates))

    def test_snowy_fence_requires_uncollected_western_lock(self):
        # 真实遮挡画面只有锁和两侧白边。采集后或站错岔路时不得复点。
        import json
        from map_chests import snow_lock
        from map_collection import GUIDE, Route, inspect_frame
        from test_fast_path_optimization import SavedFrameTests
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern"
        def read(key):
            path = root / ("snow13_west" + key + ".png")
            if not path.is_file():
                self.skipTest("缺少雪山西侧实机回放")
            with Image.open(path) as frame:
                im = frame.convert("RGB")
                return im, np.asarray(im)[:, :, ::-1].copy()
        im, img = read("box")
        self.assertIsNone(snow_lock(read("loot")[1]))
        self.assertIsNone(snow_lock(read("verified")[1]))
        SavedFrameTests.setUpClass()
        route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
        route.pack = route.wanted = 13
        route.physical, route.phase, route.atlas_mode = "雪山", "search", True
        row = route.record(route.physical)
        views = [[324.9,528.2],[434.1,425.0],[230.,541.2],[345.,324.5]]
        row.update(chests=[3,4], last_player=views[0], guide_projection=dict(views=views))
        self.assertNotIn("chest", inspect_frame(SavedFrameTests.fast, None, im, img, route))
        row["last_player"] = [232.,530.6]
        obs = inspect_frame(SavedFrameTests.fast, None, im, img, route)
        np.testing.assert_allclose(obs["chest"], pos(475,552), atol=4)
        self.assertEqual(route.next(obs).fast_path_rule, "collect_chest")
        self.assertEqual(row["chests"], [3,4])

    def test_whitefall_rift_from_live_north_spawn(self):
        # 真实标题对应同一张道路，四只宝箱均应在可通行路上，不能误用前一页雪山的路线。
        from guide_alignment import project_guide
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/191125/step_062.jpg"
        if not path.is_file():
            self.skipTest("缺少第 13 章盘点地图")
        with Image.open(path) as frame:
            img = np.asarray(frame.convert("RGB"))[:, :, ::-1].copy()
        views, gates = project_guide(img, "记忆裂缝")
        self.assertEqual((len(views),len(gates)), (4,2))
        self.assertEqual(project_guide(img, "雪山"), ([], []))
        stops = itinerary(img, dict(player=[325.,229.2]), {}, views, gates, road_cache={})
        self.assertEqual(sum(s["kind"] == "chest" for s in stops), 4)

    def test_market_lane_under_the_label_reaches_the_northwest_stairs(self):
        # 阵心到楼梯顶已实地走通。标题遮住的几格应接上同一巷道，不跨过出口。
        from guide_alignment import project_guide
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern/town11_severified.png"
        if not path.is_file():
            self.skipTest("缺少城下镇实机地图")
        with Image.open(path) as frame:
            img = np.asarray(frame.convert("RGB"))[:, :, ::-1]
        views, gates = project_guide(img, "城下镇")
        self.assertEqual(len(views), 3)
        obs = dict(player=[385.9, 579.2])
        stops = itinerary(img, obs, {}, views[1:2], gates, road_cache={"market_lane": True})
        self.assertEqual([s["kind"] for s in stops], ["gate", "chest"])
        np.testing.assert_allclose(np.array(stops[-1]["point"])*[1.28, .72], [295, 362], atol=4)

    def test_occluded_market_chest_needs_real_lock_and_counter(self):
        # 实测同一位置开箱前后，传送阵手掌不可冒充宝箱按钮。
        import json
        from map_chests import lock_action, market_rim
        from map_collection import GUIDE, Route, inspect_frame
        from test_fast_path_optimization import SavedFrameTests
        base = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern"
        def read(key):
            path = base / ("town11_" + key + ".png")
            if not path.is_file():
                self.skipTest("缺少城下镇实机箱体")
            with Image.open(path) as frame:
                im = frame.convert("RGB")
                return im, np.asarray(im)[:, :, ::-1].copy()
        self.assertIsNone(lock_action(read("gate_on")[1]))
        self.assertIsNone(market_rim(read("leave_se")[1]))
        SavedFrameTests.setUpClass()
        route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
        route.pack = route.wanted = 11
        route.physical, route.phase, route.atlas_mode = "城下镇", "search", True
        row = route.record(route.physical)
        row.update(chests=[1,3], last_player=[382.8,576.4],
                   guide_projection=dict(views=[[383.4,583.3],[230.1,504.1],[313.1,401.7]]))
        for key, rule in (("sebox", "collect_chest"), ("senear", "collect_hand"), ("leave_se", "collect_minimap")):
            im, img = read(key)
            obs = inspect_frame(SavedFrameTests.fast, None, im, img, route)
            self.assertEqual(route.next(obs).fast_path_rule, rule)
            self.assertEqual(row["chests"], [1,3])
        self.assertEqual(route.verify_chest, ("城下镇", [1,3]))

    def test_teleport_intercept_uses_another_connected_direction(self):
        # 南向走位实际打开了亮阵面板。重读地图后沿另一条可见道路绕行。
        self.img[209:450, 297:506] = [181, 193, 202]
        player, target = pos(402, 315), pos(438, 433)
        cache = {"panel_hits": [(player, [542.8, 720.8])]}
        plan = plan_walk(self.img, player, [], [], [player], "", True, guided=True, road_cache=cache,
                         stop={"kind":"chest", "point":target}, chest_views=[target])
        self.assertTrue(plan["chest_view"])
        # 侧绕可从两边走，以避开实际被截获的扇区为准。投影中竖向距离缩半。
        dx, dy = plan["segment"]
        old = np.array([542.8*1.28 - 640, (720.8*.72 - 382)*2])
        cosine = np.dot(old, (dx,dy)) / (np.linalg.norm(old) * np.hypot(dx,dy))
        self.assertLess(cosine, .59)
        self.assertGreater(dy, 0)

    def test_locked_mansion_still_reaches_western_room(self):
        # 门外只剩一条从西南角绕行的可用路线。没有目标任务时应允许正常规划。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        path = root / "hunt_replay/tavern/ch10_basement_map.png"
        if not path.is_file():
            self.skipTest("无可选的官邸回放")
        with Image.open(path) as frame:
            img = np.asarray(frame.convert("RGB"))[:, :, ::-1]
        player = [360.9, 463.9]
        views = [[263.6, 460.9], [447.6, 470.4], [362.4, 322.4]]
        obs = dict(player=player, gates=[[335.2, 487.5]])
        self.assertEqual(len(itinerary(img, obs, {}, views, [], road_cache={})), 3)
        cache = {"mansion_doors": True}
        stops = itinerary(img, obs, {}, views, [], road_cache=cache)
        self.assertEqual(len(stops), 1)
        self.assertLess(stops[0]["point"][0], 270)
        plan = plan_walk(img, player, [], [], [], "", True, guided=True, lit_gates=obs["gates"],
                         stop=stops[0], chest_views=views, road_cache=cache)
        self.assertLess(plan["heading"][0], 500)
        self.assertGreater(plan["heading"][1], 530)

    def test_castle_requires_stairs_and_live_door(self):
        # 同章两扇白门，只授权在楼梯顶核对入口。地图坐标不能直接用于场景走位。
        from pathlib import Path
        from PIL import Image
        from map_tour import castle_approach
        base = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern"
        def read(key):
            path = base / ("castle11_" + key + ".png")
            if not path.exists():
                self.skipTest("缺少城门回放")
            with Image.open(path) as source:
                return np.asarray(source.convert("RGB"))[:,:,::-1].copy()
        o = {"area":"城门", "player":[334.4,541.7]}
        self.assertTrue(castle_approach(read("lit_map"), o, {}, road_cache={})["castle_approach"])
        at = dict(o, player=[321.1,626.4])
        self.assertTrue(castle_approach(read("onstairs"), at, {})["at_castle_door"])
        self.assertIsNone(castle_approach(read("room_before"), at, {}))
        self.assertTrue(castle_door(read("stairsdown")))
        self.assertIsNone(castle_door(read("lit_map")))
        self.assertIsNone(castle_door(read("roominside")))

    def test_north_mine_requires_a_visible_arch(self):
        # 从后段南口起步必须有通往攻略点的路，北侧白门前的吊桥已实测通行。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        path = root / "hunt_replay/174602/garthen_rear.jpg"
        if not path.is_file():
            self.skipTest("无可选的加尔顿山回放")
        with Image.open(path) as frame:
            img = np.asarray(frame.convert("RGB"))[:, :, ::-1].copy()
        obs = dict(area="加尔顿山后段", player=[342.1, 269.0])
        plan = mine_approach(img, obs, {}, road_cache={})
        self.assertTrue(plan["mine_approach"])
        self.assertLess(plan["heading"][1], 500)
        self.assertNotIn("chest_view", plan)
        cross = mine_approach(img, dict(obs, player=[345.3, 250]), {})
        self.assertGreater(cross["heading"][0], 500)
        self.assertLess(cross["heading"][1], 500)
        img[139:156, 463:476] = 0
        self.assertIsNone(mine_approach(img, obs, {}))
        start = dict(obs, player=pos(390, 509), exits={"加尔顿山前段": pos(387, 513)})
        views = [[214.2, 483.9], [441.3, 517.2]]
        gates = [[378.1, 351.4], [296.1, 522.2]]
        self.assertTrue(departure_plan(img, start, {}, views, gates))
        self.assertIsNone(departure_plan(img, start, {"track": [start["player"]]}, views, gates))
        img[470:494, 397:412] = 0
        self.assertIsNone(departure_plan(img, start, {}, views, gates))

    def test_mine_fog_and_field_door(self):
        # 入口与实地开箱各取一帧。缺少门洞、角色不在走廊或位置停滞时不得下发靠近动作。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        def read(name):
            path = root / "hunt_replay/tavern" / (name + ".png")
            if not path.is_file():
                self.skipTest("缺少矿山实测图")
            with Image.open(path) as frame:
                return np.asarray(frame.convert("RGB"))[:,:,::-1].copy()
        scene = read("garthen_to_mine")
        self.assertTrue(mine_door(scene))
        scene[120:156, 900:950] = 0
        self.assertIsNone(mine_door(scene))
        entry = mine_player(read("garthen_mine_start_map"))
        box = mine_player(read("mine_chest_verified"))
        self.assertIsNone(mine_player(read("garthen_west_verified")))
        self.assertLess(mine_step(entry, [])["heading"][1], 500)
        self.assertIsNone(mine_step(entry, [entry,entry]))
        self.assertIsNone(mine_step(box, []))
        self.assertIsNone(mine_step(pos(350,250), []))

    def setUp(self):
        self.img = np.zeros((720, 1280, 3), np.uint8)
        self.img[318:336, 249:561] = [181, 193, 202]

    def test_quest_star_needs_road_on_both_sides_and_never_overrides_exit(self):
        # 用真实标记的白星与菱形尺寸模拟一条被遮挡的窄路。
        y, x = np.ogrid[:720, :1280]
        radius = abs(x-405) + abs(y-327)
        self.img[radius <= 11] = [20, 165, 224]
        self.img[radius <= 3] = [245, 250, 255]
        player, star, chest = pos(325, 326), pos(405, 327), pos(480, 326)
        self.assertTrue(itinerary(self.img, dict(player=player), {}, [chest], []))
        self.assertFalse(itinerary(self.img, dict(player=player, exits={"出口": star}), {}, [chest], []))
        self.img[:, 416:437] = 0
        self.assertFalse(floor_grid(self.img, player, [], [])[cell(star)[1], cell(star)[0]])

    def test_kaylo_mountain_quest_marker_allows_route_to_western_chest(self):
        # 角色脚下是地图出生点，金色任务菱形挡住了去西侧宝箱的唯一通道。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        path = root / "hunt_replay/160831/step_136.jpg"
        if not path.is_file():
            self.skipTest("无可选的凯洛山回放")
        with Image.open(path) as frame:
            img = np.asarray(frame.convert("RGB"))[:, :, ::-1]
        player = [412.5, 711.1]
        views = [[217.1, 624.2], [337.1, 276.4], [454.2, 299.5], [237.9, 353.1]]
        gates = landmarks(img)["dim_gates"]
        cache = {}
        stops = itinerary(img, dict(player=player), {}, views, gates, road_cache=cache)
        self.assertEqual(sum(s["kind"] == "chest" for s in stops), 4)
        self.assertEqual(stops[0]["kind"], "chest")
        self.assertLess(stops[0]["point"][0], 225)
        plan = plan_walk(img, player, gates, [], [], "", True, chest_views=views,
                         guided=True, stop=stops[0], road_cache=cache)
        self.assertTrue(plan["chest_view"])
        self.assertLess(max(plan["heading"]), 500)

    def test_white_gate_across_single_lane_is_not_a_wall(self):
        # 亮阵遮住主路时，应穿过它去另一个箱子，不能转成点亮已亮阵的任务。
        self.img[318:336, 390:420] = 30
        player, gate, chest = pos(325, 326), pos(405, 326), pos(491, 326)
        route = itinerary(self.img, dict(player=player, gates=[gate]), {}, [chest], [])
        self.assertEqual([s["kind"] for s in route], ["chest"])
        plan = plan_walk(self.img, player, [], [], [], "", True, guided=True,
                         lit_gates=[gate], stop=route[0], chest_views=[chest])
        self.assertTrue(plan["chest_view"])
        self.assertGreater(plan["heading"][0], 500)
        self.assertFalse(plan["toward_gate"])

    def test_grazing_target_needs_another_visit_but_snapped_arrival_counts(self):
        # 路过箱子 12 像素处仍需走近。攻略圈心在路边时，贴近吸附后的路面就能转向下一箱。
        chest = pos(370, 312)
        self.assertTrue(itinerary(self.img, dict(player=pos(358, 320)), {}, [chest], []))
        self.assertFalse(itinerary(self.img, dict(player=pos(370, 320)), {}, [chest], []))

    def test_new_area_spawn_can_only_move_away_from_an_overlapping_exit(self):
        # 出生点附近只允许一次离开出口的短步。不能在普通路径上穿越禁行出口。
        p, door = pos(276, 326), pos(266, 326)
        plan = plan_walk(self.img, p, [], [door], [], "", True, guided=True)
        self.assertGreater(plan["heading"][0], 500)
        self.assertNotIn("segment", plan)
        self.assertIsNone(plan_walk(self.img, p, [], [door], [p], "", True, guided=True))
        self.img.fill(0)
        self.assertIsNone(plan_walk(self.img, p, [], [door], [], "", True, guided=True))

    def test_cave_departure_requires_spawn_gate_road_and_reachable_chest(self):
        # 回城地名和角色帽子在实机重叠，只读地图预览图无法复现入口断路。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        path = root / "hunt_replay/tavern/cave_raw_spawn.png"
        if not path.is_file():
            self.skipTest("无可选的洞穴神殿出生点回放")
        with Image.open(path) as frame:
            img = np.asarray(frame.convert("RGB"))[:, :, ::-1].copy()
        obs = dict(area="洞穴神殿", **landmarks(img))
        gates = obs["dim_gates"]
        views = [[297., 730.], [462.4, 412.1], [380.8, 266.7]]
        self.assertFalse(itinerary(img, obs, {}, views, gates, road_cache={}))
        plan = departure_plan(img, obs, {}, views, gates)
        self.assertLess(max(plan["heading"]), 500)
        self.assertNotIn("segment", plan)
        self.assertIsNone(departure_plan(img, obs, {"track": [obs["player"]]}, views, gates))
        self.assertIsNone(departure_plan(img, dict(obs, area="隐藏神殿"), {}, views, gates))
        self.assertIsNone(departure_plan(img, obs, {}, [], gates))
        self.assertIsNone(departure_plan(img, obs, {}, [pos(350, 500)], gates))
        img[440:455, 293:315] = 0
        self.assertIsNone(departure_plan(img, obs, {}, views, gates))

    def test_avatar_cache_preserves_walls_and_rejects_a_different_area(self):
        # 头像覆盖原来清晰的墙，不能打通；地图整体更换后也不能拿旧墙挡住新道路。
        cache = {}
        self.img[:, 390:396] = 0
        floor_grid(self.img, pos(325, 326), [], [], road_cache=cache)
        p, target = pos(398, 326), pos(320, 326)
        self.img[314:340, 386:410] = 0
        grid = floor_grid(self.img, p, [], [], road_cache=cache)
        self.assertNotIn(cell(target), reachable(grid, cell(p))[1])
        self.img[275:375, 250:550] = [181, 193, 202]
        grid = floor_grid(self.img, p, [], [], road_cache=cache)
        self.assertIn(cell(target), reachable(grid, cell(p))[1])

    def test_mine_dead_end_returns_down_the_southeast_road(self):
        # 先看清路面，再让头像遮住斜坡。旧计划会反复点击西侧仅三像素的墙角。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        cache = {}
        gate = [344.5, 383.3]
        for step, p in [(2, [228.1, 388.9]), (6, [225., 363.9]), (6, [225., 362.5])]:
            path = root / f"hunt_replay/135432/step_{step:03d}.jpg"
            if not path.exists():
                self.skipTest("无可选的封锁矿山回放")
            with Image.open(path) as frame:
                img = np.asarray(frame.convert("RGB"))[:, :, ::-1]
            plan = plan_walk(img, p, [gate], [], [], "", True, guided=True,
                             lit_gates=[[269.5, 459.7]], road_cache=cache,
                             stop={"kind": "gate", "point": gate})
            if step == 6:
                self.assertGreater(plan["heading"][0], 510)
                self.assertGreater(plan["heading"][1], 580)

    def test_mansion_first_room_takes_open_corridor_instead_of_west_wall(self):
        # 同一地图上两幅真实帧。824 可看清完整隔墙，818 的角色头像挡住了墙角。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        cache = {}
        chest, gate = [263.7, 460.4], [335.2, 487.5]
        for step in (824, 818):
            path = root / f"hunt_replay/124706/step_{step}.jpg"
            if not path.is_file():
                self.skipTest("无可选的官邸地下回放")
            with Image.open(path) as frame:
                img = np.asarray(frame.convert("RGB"))[:, :, ::-1]
            p = landmarks(img)["player"]
            stops = itinerary(img, dict(player=p, gates=[gate]), {}, [chest], [], road_cache=cache)
            plan = plan_walk(img, p, [], [], [], "", True, guided=True, stop=stops[0],
                             lit_gates=[gate], road_cache=cache)
            self.assertTrue(plan["chest_view"])
            self.assertGreater(plan["heading"][0], 500)

    def test_short_forward_step_through_bend_is_not_a_reversal(self):
        # 前次只向右走了三像素，但方向正确，不能被当成原地停滞并折返。
        player, start, chest = pos(330, 326), pos(327, 326), pos(493, 326)
        plan = plan_walk(self.img, player, [], [], [start], "", True, guided=True,
                         last_heading=pos(728, 382), stop={"kind": "chest", "point": chest})
        self.assertGreater(plan["heading"][0], 600)
        self.assertAlmostEqual(plan["heading"][1]*.72, 382, delta=.1)

    def test_north_mine_bend_uses_visible_road_beside_shortest_path(self):
        # 西北矿道出口在东南，旧轨迹在弯道口反复退回已经开过的宝箱。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        cache = {}
        for step in (152, 168, 198, 211, 224, 252, 255):
            path = root / f"hunt_replay/135955/step_{step:03d}.jpg"
            if not path.is_file():
                self.skipTest("无可选的矿山弯道回放")
            with Image.open(path) as frame:
                img = np.asarray(frame.convert("RGB"))[:, :, ::-1]
            p = landmarks(img)["player"]
            plan = plan_walk(img, p, [], [], [], "", True, guided=True,
                             stop={"kind":"chest", "point":[439.5, 256.2]},
                             lit_gates=[[269.5,459.7], [344.5,383.3]], road_cache=cache)
            if step >= 252:
                self.assertGreater(plan["heading"][0], 520)
                self.assertGreater(plan["heading"][1], 610)
