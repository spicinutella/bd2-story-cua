"""从历史图鉴、选择卡带到实地计数复查。使用临时玩家和模拟观察，绝不操作游戏。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from config import CUAConfig
from map_collection import MapCollector, area_name, inspect_frame
from map_survey import ChapterScan
from treasure_atlas import TreasureAtlas

FIELD = dict(scene="field", minimap=[165, 253], pack_button=[430, 905])
BACK = [107, 55]
LEFT, RIGHT = [145, 488], [515, 488]


def page(name, number, count=None, status="none", **kw):
    # 用相同箭头落点覆盖从首张到末张的情况。
    return dict(scene="map", area=name, page=number, pages=5, chest_count=count,
                counter_status="count" if count else status, safe_zone=number == 1, back=BACK,
                left=LEFT if number > 1 else None, right=RIGHT if number < 5 else None, **kw)


class AtlasRouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.img = Image.new("RGB", (50, 20))
        self.n = 0

    def start(self, profile="a", chapter=None, survey=False, dry=False):
        self.n += 1
        run = self.root / f"20261212_1400{self.n:02d}"
        run.mkdir()
        self.c = MapCollector(CUAConfig(mfabd2_root=self.root, dry_run=dry), "chapter" if chapter else "all",
                              run, chapter, survey=survey, hunt_chests=not survey, atlas_profile=profile)
        self.r = self.c.route
        return self.r

    def step(self, frame):
        with patch("map_collection.inspect_frame", return_value=dict(frame)):
            return self.c.decide(None, None, self.img, None).fast_path_rule

    def seed(self):
        a = TreasureAtlas(self.root, "a")
        for n in (1, 2):
            names = []
            for item in a.packs[n-1]["areas"]:
                a.observe(n, item["name"], [item["chests"]]*2)
                names.append(item["name"])
            a.finish_scan(n, names, complete=True)
        return a

    def test_history_priority_across_restarts_and_profiles(self):
        # 不同档案独立，指定章节的重新盘点可覆盖既有满箱判定。
        self.seed()
        self.assertEqual(self.start().wanted, 3)
        self.assertEqual(self.start("b").wanted, 1)
        self.assertEqual(self.start(chapter=2, survey=True).wanted, 2)
        self.start(chapter=1)
        self.assertEqual(self.step(FIELD), "collect_end")
        self.start("dry", dry=True)
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.assertFalse(self.c.atlas.path.exists())

    def test_pinned_cover_not_arithmetic_order(self):
        self.seed()
        self.start()
        shelf = dict(scene="packs", story_selected=True, targets={1:[100,834], 2:[200,834], 4:[300,834]})
        self.assertEqual(self.step(shelf), "collect_scroll")
        self.assertFalse(self.r.shelf.right)
        self.assertEqual(self.step(dict(shelf, targets={3:[100,834], 7:[200,834], 1:[300,834]})), "collect_pack")
        self.assertEqual(self.r.pack, 3)

    def test_shelf_inertia_never_clicks_pin_or_advances_scan(self):
        # 实机回放中第 14 章在识别期间左移了 74 像素。上一帧的准星已落在图钉附近。
        import numpy as np
        self.start(chapter=14)
        shelf = dict(scene="packs", story_selected=True, targets={14:[666.8,836.]})
        image = Image.new("RGB", (1280,720))
        frame = np.zeros((720,1280,3), np.uint8)
        frame[562:637,798:908] = 145
        final = np.roll(frame, -74, axis=1)
        fast = Mock()
        fast._template_frame.side_effect = lambda im: im
        with patch("map_collection.inspect_frame", return_value=shelf):
            for changed in (final, frame * 0, frame.copy() + 18):
                result = self.c.decide(fast, None, image, frame, recapture=lambda: (image,changed,image.size))
                self.assertEqual(result.fast_path_rule, "collect_settle")
                self.assertEqual(self.r.phase, "choose")
                self.assertFalse(self.r.shelf.seen)
            shelf["targets"][14] = [608.6,836.]
            action = self.c.decide(fast, None, image, final, recapture=lambda: (image,final,image.size))
        self.assertEqual((action.fast_path_rule, action.x, self.r.pack), ("collect_pack",608.6,14))
        self.assertTrue(610 < action.y*.72 < 630)

    def test_hotfix_uses_current_atlas_names_only(self):
        # 接续旧版调试报告时保留真实分区，丢弃已经纠正的误字。
        a = self.seed()
        a.observe(3, "布伦城", [1,1], page=1, pages=5)
        a.finish_scan(3, ["布伦城"], complete=True)
        route = self.start()
        route.pack = 3
        route.record("布伦城音")["chests"] = [0,1]
        self.c.session.start(route)
        self.assertNotIn("3:布伦城音", route.records)
        self.assertEqual(route.record("布伦城")["chests"], [1,1])

    def test_hotfix_stays_on_fourth_pack_after_blocked_crossing(self):
        # 第三章实机拒绝跨区。热更新要接续第四章，但重开任务仍应重试第三章。
        a = self.seed()
        a.observe(3, "布伦下水道深处", [0, 4], page=3, pages=5)
        route = self.start()
        route.deferred.add(3)
        self.c.session.prepare(route, locate=True)
        self.assertEqual(self.step(FIELD), "collect_minimap")
        previous = self.c.path.parent.name
        with patch.dict(os.environ, {"_BD2_HOTFIX_FROM": previous}):
            reloaded = self.start()
        self.assertEqual(self.c.resumed_from, previous)
        self.assertEqual((reloaded.wanted, reloaded.resume_pack, reloaded.deferred), (4, 4, {3}))
        self.assertEqual(self.c.atlas.counts(3)["布伦下水道深处"], [0, 4])
        self.assertEqual(self.start().wanted, 3)

    def test_quest_marker_is_not_mistaken_for_a_crossing(self):
        from brun_exit import BRUN_EXIT_POINTS
        # 重玩时点击金色标记只会选中任务。从已核准的城镇路标进入，最后仍须核对地图标题。
        r = self.start(chapter=3)
        r.pack, r.scan, r.physical, r.phase = 3, None, "布伦城", "verify"
        r.pending_areas = {"布伦下水道"}
        city = page("布伦城", 1, [1,1], exits={"布伦下水道":[461.7,425]}, player=[408,529])
        self.assertEqual(self.step(city), "collect_back")
        self.assertEqual(r.phase, "sewer_entry")
        for ground in BRUN_EXIT_POINTS:
            self.assertEqual(self.step(dict(FIELD, exit_step=ground)), "collect_sewer_entry")
        self.assertEqual(r.physical, "布伦城")
        self.assertEqual(r.phase, "cross")
        self.assertEqual(self.step(FIELD), "collection_wait")
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.step(page("布伦下水道", 2, [0,5]))
        self.assertEqual(r.physical, "布伦下水道")

    def test_sewer_entry_requires_fresh_ground_match(self):
        # 不能靠历史点击重放，也不能采用模型建议的任意坐标。
        r = self.start(chapter=3)
        r.pack, r.scan, r.physical, r.phase = 3, None, "布伦城", "sewer_entry"
        r.pending_areas = {"布伦下水道"}
        self.assertEqual(self.step(dict(FIELD, exit_step=[889,193])), "collect_minimap")
        self.assertEqual(r.phase, "verify")

    def test_unavailable_after_both_ends_only(self):
        self.seed()
        self.start()
        shelf = dict(scene="packs", story_selected=True, targets={1:[100,834], 2:[200,834], 4:[300,834]})
        self.assertEqual(self.step(shelf), "collect_scroll")
        self.assertEqual(self.step(shelf), "collect_scroll")
        self.assertTrue(self.r.shelf.right)
        self.assertEqual(self.step(shelf), "collect_pack")
        self.assertEqual(self.r.pack, 4)
        self.assertIn(3, self.c.session.unavailable)
        self.assertFalse(self.c.atlas.complete(3))

    def test_safe_town_inventory_resume_and_confirmed_gain(self):
        self.seed()
        self.start()
        town = page("布伦城", 1, [0,1], gates=[[260,300]], dim_gates=[[329,401]],
                    plan={"heading":[390,466]}, player=[330,410])
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.assertEqual(self.step(town), "collect_right")
        self.assertEqual(self.step(page("布伦下水道", 2, [5,5])), "collect_right")
        self.assertEqual(self.c.atlas.reload().counts(3)["布伦城"], [0,1])
        # 新进程从第三页继续，先前保存的前两页只作计数参考。
        self.start()
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.assertEqual(self.step(page("布伦下水道深处", 3, [4,4])), "collect_right")
        self.assertEqual(self.step(page("布伦旅馆", 4)), "collection_wait")
        self.assertEqual(self.step(page("布伦旅馆", 4)), "collect_right")
        self.assertEqual(self.step(page("废旧洞穴", 5)), "collection_wait")
        self.assertEqual(self.step(page("废旧洞穴", 5)), "collect_back")
        self.assertEqual(self.r.pending_areas, {"布伦城"})
        self.assertFalse(self.r.record("布伦城")["visited"])
        self.assertTrue(self.c.atlas.data["chapters"]["3"]["coverage"])
        self.assertFalse(self.c.atlas.complete(3))
        # 现场只在同区计数增长后确认，保留可复查的历史证据和攻略索引。
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.r.verify_chest = "布伦城", [0,1]
        self.r.phase = "verify"
        self.assertEqual(self.step(dict(town, chest_count=[1,1], guide_projection={"views":[[245,430]]},
                                        collected_views=[[245,430]])), "collect_back")
        self.assertEqual(self.r.record("布伦城")["count_increases"], 1)
        self.assertTrue(self.c.atlas.reload().complete(3))
        self.assertEqual(self.c.atlas.verified_views(3)["布伦城"], [0])
        self.assertEqual(self.start().wanted, 4)

    def test_unknown_count_is_retained_and_retried(self):
        self.start(chapter=3, survey=True)
        self.step(FIELD)
        bad = page("布伦城", 1, status="unknown")
        self.assertEqual([self.step(bad) for _ in range(3)], ["collection_wait"]*2 + ["collect_right"])
        self.assertFalse(self.c.atlas.complete(3))
        self.assertIn("待复查 布伦城", self.c.atlas.summary(3))
        self.assertNotIn("布伦城", self.c.atlas.counts(3))

    def test_delayed_reward_reopens_map_before_moving(self):
        # 游戏显示奖励后，第一次开图还可能停在旧计数。复读前不消耗本次开箱的证据。
        r = self.start(chapter=3)
        name = "布伦下水道"
        r.pack, r.physical, r.scan, r.phase = 3, name, None, "search"
        r.pending_areas = {name}
        r.record(name)["chests"] = [0,5]
        self.c.atlas.observe(3, name, [0,5])
        self.assertEqual(self.step(dict(FIELD, chest=[125,834])), "collect_chest")
        self.assertEqual(self.step(FIELD), "collect_minimap")
        frame = page(name, 2, [0,5], player=[210,605], plan={"heading":[534,620]})
        self.assertEqual(self.step(frame), "collect_back")
        self.assertEqual(r.verify_chest, (name,[0,5]))
        self.assertEqual(r.record(name)["track"], [])
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.step(dict(frame, chest_count=[1,5]))
        event = self.c.atlas.reload().data["chapters"]["3"]["areas"][name]["history"][-1]
        self.assertEqual(event["gain"], 1)
        self.assertTrue((self.c.atlas.path.parent / event["chest"]).exists())
        self.assertIsNone(r.verify_chest)

    def test_battle_immediately_after_chest_does_not_lose_evidence(self):
        # 盗贼据点实机路径。战斗中没有手掌，必须等战后开图核实。
        r = self.start(chapter=8)
        name = "盗贼据点"
        r.pack, r.physical, r.scan, r.phase = 8, name, None, "survey_walk"
        r.pending_areas = {name}
        r.record(name)["chests"] = [2,5]
        self.c.atlas.observe(8, name, [2,5])
        self.assertEqual(self.step(dict(FIELD, chest=[125,834])), "collect_chest")
        self.assertEqual(self.step(dict(scene="auto_battle")), "collect_battle_wait")
        self.assertEqual(self.step(dict(scene="victory", leave=[879,922])), "collect_leave")
        self.assertEqual(self.c.atlas.counts(8)[name], [2,5])
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.step(page(name, 3, [3,5], player=[268,365]))
        event = self.c.atlas.reload().data["chapters"]["8"]["areas"][name]["history"][-1]
        self.assertEqual(event["gain"], 1)
        self.assertTrue((self.c.atlas.path.parent / event["chest"]).exists())
        self.assertIsNone(r.verify_chest)

    def test_gates_alone_never_authorize_a_model_walk(self):
        # 东侧观察点曾只露出箱体边缘。余下的计划若只有灰阵，应保留缺口，禁止随意试走。
        r = self.start(chapter=3)
        r.pack, r.physical, r.scan, r.phase = 3, "布伦下水道", None, "search"
        row = r.record(r.physical)
        row.update(chests=[4,5], itinerary=[dict(kind="gate", point=[308,420])])
        self.assertFalse(r.has_chest_route())
        self.assertEqual(self.step(dict(FIELD, model=True, walk=[400,550])), "collect_minimap")
        self.assertEqual(row["walks"], [])

    def test_loop_and_stalled_arrow(self):
        self.assertEqual(area_name("施塔因之塔第8层层"), "施塔因之塔第8层")
        scan = ChapterScan()
        frame = {"right":RIGHT, "left":LEFT}
        self.assertEqual([scan.advance(n, frame, "count") for n in ("甲区","乙区","丙区","甲区")],
                         ["right","right","right","complete"])
        scan = ChapterScan()
        self.assertEqual(scan.advance("甲区", frame, "count"), "right")
        self.assertEqual([scan.advance("甲区", frame, "count") for _ in range(5)][-1], "incomplete")

    def test_unlisted_floors_require_a_real_crossing_and_count(self):
        # 第六章从 6 层到 7 层，分页会由 2/6 变成 3/7。
        six, seven = "施塔因之塔第6层", "施塔因之塔第7层"
        r = self.start(chapter=6)
        r.pack, r.phase, r.opened_map = 6, "audit", True
        pages = ["施塔因之塔第1层", six, "施塔因之塔第8层", "施塔因之塔宿舍",
                 "施塔因之塔第13层", "封印指定室"]
        for index, name in enumerate(pages, 1):
            count = [1, 1] if index in (2, 5) else None
            obs = dict(page(name, index, count), pages=6, right=RIGHT if index < 6 else None)
            if not count:
                self.assertEqual(self.step(obs), "collection_wait")
            self.assertEqual(self.step(obs), "collect_back" if index == 6 else "collect_right")
        self.assertIn(seven, r.pending_areas)
        self.assertNotIn(six, r.pending_areas)
        self.assertFalse(r.has_chest_route())
        self.assertEqual(self.step(FIELD), "collect_minimap")
        origin = dict(page(six, 2, [1,1], exits={seven:[311,426]}), pages=6)
        self.assertEqual(self.step(origin), "collect_gate")
        self.assertNotIn(seven, self.c.atlas.counts(6))
        self.assertEqual(self.step(FIELD), "collection_wait")
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.step(dict(page(seven, 3, [1,1]), pages=7))
        self.assertEqual(self.c.atlas.counts(6)[seven], [1,1])
        self.assertNotIn(seven, r.pending_areas)
        self.assertFalse(self.c.atlas.complete(6))
        self.assertNotIn(seven, self.c.atlas.data["chapters"]["6"]["scanned"])
        r = self.start(chapter=6)
        self.assertEqual(r.records["6:"+seven]["chests"], [1,1])
        self.assertNotIn(seven, r.scan.saved)

    def test_castle_uses_audited_exit_names_and_retains_control_room(self):
        # 酒馆起步，红剑上的全名须与盘点时的简称对应。控制室只有实地核实才算。
        r = self.start(chapter=11)
        r.pack, r.phase, r.opened_map = 11, "audit", True
        names = ["罗坦王城", "罗坦城门", "城下小镇", "城内旅馆", "城内酒馆"]
        for i, name in reversed(list(enumerate(names, 1))):
            count = {2: [0, 2], 3: [0, 3]}.get(i)
            frame = page(name, i, count)
            if not count:
                self.assertEqual(self.step(frame), "collection_wait")
            self.assertEqual(self.step(frame), "collect_back" if i == 1 else "collect_left")
        self.assertEqual(r.pending_areas, {"城门", "城下镇", "第二城门控制室"})
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.assertEqual(self.step(page("城内酒馆", 5)), "collect_left")
        self.assertEqual(self.step(page("罗坦王城", 1, exits={"罗坦城门":[242,627]})), "collect_gate")
        self.assertEqual(r.destination, "城门")
        self.assertNotIn("11:罗坦城门", r.records)
        r.phase = "verify"
        self.assertEqual(self.step(page("罗坦城门", 2, [2,2], exits={"城下小镇":[291,224]})), "collect_gate")
        self.assertEqual(r.destination, "城下镇")
        self.assertNotIn("第二城门控制室", self.c.atlas.counts(11))
        r.phase = "verify"
        self.step(dict(page("城门开关室2", 5, [1, 1]), pages=6, right=RIGHT))
        self.assertTrue(self.c.atlas.data["chapters"]["11"]["areas"]["第二城门控制室"]["outside_pages"])
        self.assertFalse(self.c.atlas.complete(11))

    def test_whitefall_live_and_guide_titles_share_one_page(self):
        # 旧攻略和本地 OCR 的标题不同，不能重复排队或丢失页码和开箱证据。
        from map_collection import stable_title
        r = self.start(chapter=13)
        r.pack = 13
        self.assertEqual(stable_title(r, page("华特波尔旅馆官", 4)), "华特波尔旅馆")
        for name in ("记忆裂缝", "記憶裂縫", "记忆岔路口", "记忆缝隙"):
            self.assertEqual(stable_title(r, page(name, 3, [0,4])), "记忆裂缝")
        a = self.c.atlas
        a.observe(13, "记忆岔路口", [1,4], page=3, pages=4, status="count")
        a.observe(13, "华特波尔镇真", None, page=1, pages=4, status="none")
        a.reload()
        self.assertEqual(a.counts(13)["记忆裂缝"], [1,4])
        rows = a.data["chapters"]["13"]["areas"]
        self.assertEqual(set(rows), {"华特波尔镇", "记忆裂缝"})
        self.assertEqual(rows["记忆裂缝"]["page"], 3)

    def test_castle_room_and_tavern_are_temporary_pages(self):
        # 离开酒馆后只剩四页。总览缩短不能丢失酒馆或开关室的实测记录。
        r = self.start(chapter=11)
        r.phase, r.pack, r.scan, r.physical = "verify", 11, None, "城门"
        r.pending_areas = {"第二城门控制室"}
        gate = page("城门", 2, [2, 2], player=[321,626], castle_check=True,
                    plan={"at_castle_door":True})
        self.assertEqual(self.step(gate), "collect_back")
        self.assertEqual(self.step(dict(FIELD, castle_door=[323,338])), "collect_castle_door")
        self.assertEqual(r.destination, "第二城门控制室")
        a = self.c.atlas
        a.observe(11, "城内酒馆", None, status="none", page=5, pages=5)
        a.observe(11, "城下镇", [3, 3])
        a.observe(11, "罗坦王城", None, status="none")
        a.observe(11, "城内旅馆", None, status="none")
        a.finish_scan(11, ["罗坦王城","城门","城下镇","城内旅馆"], complete=True)
        self.assertFalse(a.complete(11))
        a.observe(11, "第二城门控制室", [1, 1], outside_pages=True)
        self.assertTrue(a.reload().complete(11))
        self.assertTrue(a.data["chapters"]["11"]["areas"]["城内酒馆"]["outside_pages"])

    def test_takeover_merges_verified_indices_into_cached_projection(self):
        # 旧路线已有一个确认点，接管后即使不重算投影，也要排除第二个。
        r = self.start(chapter=12)
        r.pack, r.phase, r.scan, r.physical = 12, "verify", None, "森林"
        row = r.record("森林")
        views = [[200+i*52,450] for i in range(5)]
        row.update(chests=[2,5], guide_projection={"views":views}, collected_views=views[:1],
                   prior_collected=[0,1])
        frame = page("埃克夏森林", 2, [2,5], player=[303,490], gates=[], dim_gates=[])
        fast = Mock()
        with patch("map_collection.observe", return_value=frame), patch("map_collection.extra_exits", return_value={}), \
                patch("map_collection.itinerary", return_value=[]) as plan, patch("map_collection.departure_plan", return_value=None):
            obs = inspect_frame(fast, None, self.img, None, r)
        self.assertEqual(obs["collected_views"], views[:2])
        self.assertEqual(plan.call_args.args[3], views[2:])

    def test_temple_halls_transit_via_central_before_right(self):
        # 即使中央回廊已经满箱，也不能从左廊预览里点右廊并让游戏循环寻路。
        left, center, right = ("剑之神殿左侧回廊", "剑之神殿中央回廊", "剑之神殿右侧回廊")
        r = self.start(chapter=14)
        r.pack, r.phase, r.scan, r.physical = 14, "verify", None, left
        r.pending_areas = {right}
        r.record(center).update(chests=[1,1], checked=True, visited=True)
        r.record(right).update(chests=[1,3])
        self.assertEqual(self.step(page(left,3,[2,2],exits={center:[380,719]})), "collect_gate")
        self.assertEqual(r.destination, center)
        self.assertEqual(r.pending_areas, {right})
        r.phase = "browse"
        self.assertNotEqual(self.step(page(center,2,[1,1],exits={right:[437,451]})), "collect_gate")
        self.assertEqual(r.physical, left)
        r.phase, r.physical = "verify", center
        self.assertEqual(self.step(page(center,2,[1,1],exits={right:[437,451]})), "collect_gate")
        self.assertEqual(r.destination, right)

    def test_lab_hub_requires_real_departure_and_remaining_area(self):
        # 第 15 章的绿屋是中转入口。仅允许在角色所在地图借道，不能算到访或拿箱。
        town, hub, factory, store = "科库托斯研究设施", "血刻印房间", "血刻印量产设施", "重要保管区"
        r = self.start(chapter=15)
        r.pack, r.phase, r.scan, r.physical = 15, "verify", None, town
        r.pending_areas = {factory, store}
        r.record(factory).update(chests=[0,2])
        r.record(store).update(chests=[1,3])
        self.assertEqual(self.step(page(town,1,exits={hub:[439,525]})), "collect_gate")
        self.assertEqual((r.physical,r.destination), (town,hub))
        self.assertFalse(r.record(hub)["visited"])
        r.phase = "verify"
        room = page("皿刻印房间",1,player=[252,488],exits={factory:[365,410]})
        self.assertEqual(self.step(room), "collection_wait")
        self.assertEqual(self.step(room), "collect_gate")
        self.assertTrue(self.c.atlas.data["chapters"]["15"]["areas"][hub]["outside_pages"])
        self.assertEqual(r.destination, factory)
        r.phase = "verify"
        self.assertEqual(self.step(page(factory,2,[2,2],exits={hub:[182,665]})), "collect_gate")
        self.assertEqual(r.destination, hub)
        self.assertEqual(r.pending_areas, {store})
        r.phase = "verify"
        self.assertNotEqual(self.step(page(store,3,[3,3],exits={hub:[200,731]})), "collect_gate")

    def test_hidden_mine_requires_field_count_and_does_not_replace_a_page(self):
        # 第九章总览五页都已满，仍须实地补查矿山。只经过后段时不能重搜其箱子。
        r = self.start(chapter=9)
        r.pack, r.phase, r.opened_map = 9, "audit", True
        names = ["雷瓦汀基地", "加尔顿山前段", "加尔顿山后段", "雷瓦汀基地救护站", "守山人休息处"]
        for i, name in enumerate(names, 1):
            count = {2: [4, 4], 3: [3, 3]}.get(i)
            frame = page(name, i, count)
            if not count:
                self.assertEqual(self.step(frame), "collection_wait")
            self.assertEqual(self.step(frame), "collect_back" if i == 5 else "collect_right")
        self.assertEqual(r.pending_areas, {"坍塌的矿山"})
        self.assertFalse(self.c.atlas.complete(9))
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.assertEqual(self.step(page(names[1], 2, [4, 4], exits={names[2]: [423, 319]})), "collect_gate")
        self.assertNotIn("坍塌的矿山", self.c.atlas.counts(9))
        r.phase = "verify"
        self.assertEqual(self.step(page(names[2], 3, [3,3], mine_check=True, at_mine_door=True)), "collect_back")
        self.assertEqual(self.step(dict(FIELD, mine_door=[708,250])), "collect_mine_door")
        self.assertEqual(self.step(FIELD), "collection_wait")
        self.assertEqual(self.step(FIELD), "collect_minimap")
        self.step(dict(page("坍塌矿山", 5, [0, 1]), pages=6, right=RIGHT))
        self.assertFalse(self.c.atlas.complete(9))
        r.phase, r.verify_chest = "verify", ("坍塌的矿山", [0, 1])
        self.step(dict(page("坍塌矿山", 5, [1, 1]), pages=6, right=RIGHT))
        a = self.c.atlas.reload()
        self.assertTrue(a.complete(9))
        self.assertEqual(a.data["chapters"]["9"]["scanned"], names)
        self.assertTrue(a.data["chapters"]["9"]["areas"]["坍塌的矿山"]["outside_pages"])
        self.assertEqual(a.data["chapters"]["9"]["areas"]["坍塌的矿山"]["history"][-1]["gain"], 1)
        a.finish_scan(9, names, complete=True)
        self.assertTrue(a.reload().complete(9))

    def test_page_title_suffix_never_creates_a_sixth_map(self):
        self.start(chapter=3)
        self.step(FIELD)
        self.assertEqual(self.step(page("布伦城音", 1, [0,1])), "collect_right")
        self.assertEqual(self.c.atlas.counts(3), {"布伦城":[0,1]})
        self.assertEqual(self.step(page("布伦下水道深处", 3, [0,4])), "collect_right")
        self.assertIn("布伦下水道深处", self.c.atlas.counts(3))

    def test_prompt_carries_only_current_profile_and_no_planning_in_scan(self):
        self.seed()
        self.start()
        fast, client, expert = Mock(), Mock(), Mock()
        with patch("map_collection.observe", return_value=FIELD), patch("map_collection.field_targets") as targets:
            inspect_frame(fast, client, self.img, None, self.r)
            targets.assert_not_called()
            client.inspect_map.assert_not_called()
        self.r.scan = None
        self.r.phase = "search"
        self.r.pack, self.r.physical = 3, "布伦城"
        client.inspect_map.return_value = {}
        fast.field_chest_action.return_value = None
        expert.expert_calls = 0
        expert.inspect_map.return_value = {"scene":"field","confidence":.96}
        with patch("map_collection.observe", return_value=dict(FIELD)), patch("map_collection.field_targets",return_value={}):
            inspect_frame(fast, client, self.img, None, self.r, expert=expert)
        for m in (client, expert):
            self.assertIn("第3章", m.inspect_map.call_args[0][1])
            self.assertNotIn("卢戈森林", m.inspect_map.call_args[0][1])
