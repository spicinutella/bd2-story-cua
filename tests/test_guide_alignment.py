"""验证攻略数据与道路对齐。全部以几何数据构图，不保存、下载或提交游戏画面。"""

import json
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

import guide_alignment as guides
from tools.build_map_guides import extract, prepare, project, read_map


class GuideAlignmentTests(unittest.TestCase):
    def test_areas_and_provenance(self):
        # 使用游戏中文区域名关联，不把标题相似的区域合并。
        packs = Path(__file__).resolve().parents[1] / "knowledge/map_collection.json"
        areas = {a["name"]: (p["url"], a["chests"])
                 for p in json.loads(packs.read_text())["packs"] for a in p["areas"]}
        self.assertEqual(set(guides._guides()), set(areas))
        for area, record in guides._guides().items():
            with self.subTest(area=area):
                url, count = areas[area]
                self.assertEqual(record["source"], url)
                for key in ("markers", "views", "fields"):
                    self.assertEqual(len(record[key]), count)
                for link in [record["map"], *record["fields"]]:
                    self.assertRegex(link, r"^https://img\.gamewith\.jp/img/[a-f0-9]{32}\.(png|PNG)$")
                width, height = record["size"]
                self.assertTrue(all(0 < x < width and 0 < y < height for x, y in record["views"]))
                centers = record["gates"]
                self.assertTrue(all(0 < x < width and 0 < y < height for x, y in centers))
                self.assertEqual(len(centers), len(set(map(tuple, centers))))

    def test_scale_translation_and_mismatch(self):
        # 攻略截线缩放后移到游戏地图附近，检查双轴各自的千分制换算。
        record = guides._guides()["卢戈森林"]
        src = guides._reference(record)
        for scale, left, top in ((.91, 84, 146), (1.07, 40, 107)):
            panel = Image.new("L", (1280, 720))
            panel.paste(src.resize(tuple(round(v*scale) for v in src.size)), (left, top))
            scene = np.repeat(np.asarray(panel)[:, :, None], 3, axis=2)
            found = guides.guide_views(scene, "卢戈森林")
            expect = np.array(record["views"]) * scale + [left, top]
            np.testing.assert_allclose(np.asarray(found) * [1.28, .72], expect, atol=6)
            self.assertEqual(guides.guide_views(scene, "贫民区"), [])
            _, gates = guides.project_guide(scene, "卢戈森林")
            expected_gates = np.array([[254, 261], [476, 362]]) * scale + [left, top]
            np.testing.assert_allclose(np.asarray(gates) * [1.28, .72], expected_gates, atol=5)
            # 匹配错区时不应返回该区的参考阵心。
            self.assertEqual(guides.project_guide(scene, "贫民区"), ([], []))

    def test_known_gates_do_not_include_exits(self):
        # 两张实机图都能看到两个阵。西北狩猎场、绿色小屋等出口不能变成路线目标。
        db = guides._guides()
        self.assertEqual(db["贫民区"]["gates"], [[311, 204], [505, 165]])
        self.assertEqual(db["卢戈森林"]["gates"], [[254, 261], [476, 362]])
        self.assertEqual(db["施塔因之塔第13层"]["gates"], [[242, 223]])

    def test_sewer_east_turn_is_beyond_the_first_grate(self):
        # 保留同一组攻略编号。第 3 点在东路转角，站在第一块铁栅上只能看见箱顶。
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern/sewer_map.png"
        if not path.exists():
            self.skipTest("缺少布伦下水道实机地图")
        with Image.open(path) as im:
            views = guides.guide_views(np.asarray(im.convert("RGB"))[:,:,::-1], "布伦下水道")
        self.assertEqual(len(views), 5)
        np.testing.assert_allclose(np.array(views[2])*[1.28,.72], [490,451], atol=3)

    def test_kaylo_hidden_chest_west_of_southern_gate(self):
        # 老落点只能拿到食材；沿树冠下方再走到南侧阵心正西才出现 1/4 → 2/4。
        record = guides._guides()["凯洛山"]
        offset = np.subtract(record["views"][0], record["gates"][0])
        np.testing.assert_allclose(offset, [-17, -3], atol=3)
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern/west_counter_confirmed.png"
        if path.is_file():
            with Image.open(path) as im:
                views = guides.guide_views(np.asarray(im.convert("RGB"))[:, :, ::-1], "凯洛山")
            self.assertEqual(len(views), 4)
            np.testing.assert_allclose(np.array(views[0])*[1.28, .72], [286, 462], atol=3)

    def test_forest_approaches_keep_their_marker_indices(self):
        # 旧观察点在地刺前，东侧只能看到画面下沿的箱盖。保留已验证的顺序。
        outer = guides._guides()["森林"]
        deep = guides._guides()["森林深处"]
        for area in (outer, deep):
            self.assertEqual(area["method"], "reviewed")
        np.testing.assert_allclose(outer["views"][1:], [[385,368], [245,346], [221,168], [467,320]], atol=5)
        np.testing.assert_allclose(deep["views"][1], [470,224], atol=3)
        # 沿西侧两条不同岔路接近，从入口经过不能算作检查过西北支路。
        self.assertLess(deep["views"][2][1], 211)
        self.assertGreater(deep["views"][3][1], 282)

    def test_lab_and_market_landmarks(self):
        # 标题文字不能参与对齐。黑市东北要走到巷尾，魔法阵旁的箱子在阵心东北。
        db = guides._guides()
        for name in ("血刻印量产设施", "重要保管区", "迪尔索特黑市", "黑市深处"):
            self.assertGreater(min(line[0] for line in db[name]["lines"]), 30)
        market = db["迪尔索特黑市"]
        self.assertLess(market["views"][2][1], 80)
        self.assertLess(market["views"][3][1], market["gates"][0][1] - 10)
        # 深处四个箱子都在侧路尽头或路沿，原始自动落点会在锁扣仍位于画面外时转身。
        deep = db["黑市深处"]
        self.assertEqual(deep["method"], "reviewed")
        self.assertLess(np.linalg.norm(np.subtract(deep["views"], np.array(deep["markers"])[:,:2]), axis=1).max(), 16)

    def test_snow_mountain_goes_beyond_the_gate_and_firs(self):
        # 传送阵和箱子分属两个位置。旧落点在松树前，走过这里时仍为 0/4。
        record = guides._guides()["雪山"]
        self.assertEqual(record["method"], "reviewed")
        self.assertGreater(record["views"][1][1] - record["gates"][0][1], 23)
        offsets = np.array(record["views"]) - np.array(record["markers"])[:, :2]
        self.assertLess(np.linalg.norm(offsets, axis=1).max(), 15)

    def test_snow_mountain_route_from_first_confirmed_chest(self):
        # 实机开箱 1/4 后，验证余下三条岔路都可达，已点亮的东阵不安排回访。
        from map_tour import itinerary
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern/snow13_eastverified.png"
        if not path.is_file():
            self.skipTest("缺少雪山实机地图")
        with Image.open(path) as im:
            scene = np.asarray(im.convert("RGB"))[:, :, ::-1].copy()
        views, gates = guides.project_guide(scene, "雪山")
        np.testing.assert_allclose(np.array(views)*[1.28,.72], [[416,380],[556,306],[294,390],[442,234]], atol=4)
        obs = dict(player=[437.5,430.6], gates=[[431.2,377.8]])
        route = itinerary(scene, obs, {}, views[:1]+views[2:], gates[1:], road_cache={})
        self.assertEqual([s["kind"] for s in route], ["chest", "chest", "chest", "gate"])
        np.testing.assert_allclose(route[-1]["point"], gates[1], atol=3)

    def test_deep_forest_replay_after_the_east_trap(self):
        # 用实机 2/4 的地图复算可达性，验证剩余路线不返回已经收集的两处。
        from map_tour import itinerary
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/tavern/deep12_gate2verified.png"
        if not path.is_file():
            self.skipTest("缺少森林深处实机地图")
        with Image.open(path) as im:
            scene = np.asarray(im.convert("RGB"))[:, :, ::-1].copy()
        views, gates = guides.project_guide(scene, "森林深处")
        np.testing.assert_allclose(np.array(views)*[1.28,.72], [[422,470],[572,354],[317,333],[316,431]], atol=4)
        obs = dict(player=[355.5,609.7], gates=gates)
        route = itinerary(scene, obs, {}, views[2:], [], road_cache={})
        self.assertEqual([s["kind"] for s in route], ["chest", "chest"])
        np.testing.assert_allclose(np.array([s["point"] for s in route])*[1.28,.72], [[316,431],[317,333]], atol=4)

    def test_altar_short_branch_is_above_the_gate_and_trial_avoids_exit(self):
        # 阵西北的罐子与阵东北的宝箱分隔在两段平台上。复核攻略点和实机开箱站位。
        from map_tour import itinerary
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay"
        for name, path, points in [
            ("封印祭坛", "tavern/altar17_midverified.png", [[533,443],[584,168],[333,388],[360,267]]),
            ("试炼之路", "203455/step_057.jpg", [[518,298],[346,516],[445,383],[534,162]]),
        ]:
            if not (root / path).is_file():
                self.skipTest("缺少第 17 章实机截图")
            with Image.open(root / path) as frame:
                scene = np.asarray(frame.convert("RGB"))[:, :, ::-1].copy()
            views, gates = guides.project_guide(scene, name)
            np.testing.assert_allclose(np.array(views)*[1.28,.72], points, atol=4)
            if name == "封印祭坛":
                obs = dict(player=[260.2,538.9], gates=gates)
                stops = itinerary(scene, obs, {}, views, [], road_cache={})
                self.assertEqual([s["kind"] for s in stops], ["chest"]*3)
            else:
                obs = dict(player=[264,703], exits={"封印祭坛":[362.5,511.1]})
                stops = itinerary(scene, obs, {}, views, gates, road_cache={})
                self.assertEqual(sum(s["kind"] == "chest" for s in stops), 4)

    def test_memory_gate_is_on_northern_platform(self):
        # 桥上的两条长缝不是灰阵。阵心只能匹配实机最北侧平台的图标。
        record = guides._guides()["第一记忆空间"]
        self.assertEqual(record["gates"], [[504,36]])
        path = Path(__file__).resolve().parents[1] / "runs/hunt_replay/205110/step_334.jpg"
        if path.is_file():
            with Image.open(path) as frame:
                scene = np.asarray(frame.convert("RGB"))[:, :, ::-1].copy()
            views, gates = guides.project_guide(scene, "第一记忆空间")
            np.testing.assert_allclose(np.array(gates)*[1.28,.72], [[593,164]], atol=5)
            np.testing.assert_allclose(np.array(views)*[1.28,.72], [[601,170],[436,307]], atol=6)

    def test_no_target_without_reliable_geometry(self):
        blank = np.zeros((720, 1280, 3), np.uint8)
        for image in (None, blank, blank[:500], blank[:, :, 0], 255 - blank):
            self.assertEqual(guides.guide_views(image, "卢戈森林"), [])
        self.assertEqual(guides.guide_views(blank, "未知区域"), [])

    def test_circle_number_does_not_become_walk_target(self):
        # 编号绘制在路边，只有大圈右侧有路。不能把白色数字当成道路。
        y, x = np.ogrid[:350, :710]
        red = abs(np.hypot(x-337, y-188)-21) < 1.6
        red[180:186] = False  # 模拟较差画质造成红圈断裂。
        road = (abs(x-368) < 8) & (abs(y-188) < 50)
        road[181:196, 334:340] = True
        clean, marks = prepare(road, red, 1)
        self.assertFalse(clean[188, 337])
        px, py = project(clean, marks[0])
        self.assertTrue(361 <= px <= 375 and abs(py-188) < 10)
        with self.assertRaises(ValueError):
            prepare(road, red, 2)
        # 重建时保留已核对的阵心，不能从红色圈或宝箱位置推算阵心。
        source = dict(source="test", map="test", fields=[], size=[710, 350])
        self.assertEqual(extract(road, red, source, 1)["gates"], [])
        source["gates"] = [[368, 164]]
        self.assertEqual(extract(road, red, source, 1)["gates"], [[368, 164]])
        with self.assertRaises(ValueError):
            extract(road, red, dict(source, size=[711, 350]), 1)
        with self.assertRaises(ValueError):
            read_map("https://example.org/unknown.png")
