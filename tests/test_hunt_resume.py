"""复现跨区加载、接管跳章和只翻页未到访。全部使用模拟输入，不操作游戏。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from config import CUAConfig
from map_collection import MapCollector, Route, GUIDE, leg_track
from map_progress import _records, progress_metadata, restore_progress

PACKS = json.loads(GUIDE.read_text(encoding="utf-8"))["packs"]
FIELD = {"scene": "field", "minimap": [165, 250], "pack_button": [432, 907]}
BACK = [107, 55]


class HuntResumeTests(unittest.TestCase):
    def test_takeover_keeps_current_chapter_before_requeued_exits(self):
        # 当前任务先完成接管的章节。普通新任务仍从最早的未完成章节开始。
        with TemporaryDirectory() as folder:
            path = Path(folder)
            collector = MapCollector(CUAConfig(mfabd2_root=path), "all", path / "run",
                                     hunt_chests=True, atlas_profile="player")
            collector.route.pack, collector.route.phase = 19, "verify"
            collector.reset_after_takeover()
            self.assertEqual(collector.route.resume_pack, 19)
            collector.session.prepare(collector.route, locate=True)
            self.assertEqual(collector.route.wanted, 1)

    def test_trial_door_preserves_inward_plan_and_retries_reverse_cross_once(self):
        # 第 283 步，向右侧的边缘箱子移动会回到祭坛，必须先朝西南离开门口。
        route = Route("all", True, PACKS, {}, hunt_chests=True)
        route.wanted = route.pack = 17
        route.atlas_mode, route.physical = True, "试炼之路"
        route.pending_areas.add(route.physical)
        trial = route.record(route.physical)
        trial.update(chests=[0,4], visited=True)
        obs = dict(player=[357.8,523.6], exits={"封印祭坛":[362.5,511.1]}, back=BACK,
                   plan=dict(heading=[293,604], segment=[-15,6], chest_view=True))
        route.phase = "verify"
        self.assertEqual(route.next(dict(obs, scene="map", area=route.physical, chest_count=[0,4])).fast_path_rule,
                         "collect_back")
        self.assertEqual(route.next(dict(FIELD, chest_direction=[910,461])).x, 293)
        altar = route.record("封印祭坛")
        altar.update(chests=[4,4], tried_exits=["试炼之路"])
        scene = dict(scene="map", area="封印祭坛", back=BACK, chest_count=[4,4],
                     player=[201,719], exits={"试炼之路":[191,727]}, left=[143,487])
        self.assertEqual(route.next(dict(scene)).fast_path_rule, "collect_gate")
        self.assertTrue(altar["retried_trial"])
        route.physical, route.phase = "试炼之路", "verify"
        self.assertNotEqual(route.next(dict(scene)).fast_path_rule, "collect_gate")

    def test_takeover_reopens_only_the_stalled_incomplete_area(self):
        # 人工已绕过阵点，接管前的停滞不能造成跳章，前一分区的满箱状态仍有效。
        with TemporaryDirectory() as folder:
            collector = MapCollector(CUAConfig(mfabd2_root=Path(folder)), "all", Path(folder), hunt_chests=True)
            old = collector.route
            old.pack, old.physical, old.phase = 16, "黑市深处", "browse"
            row = old.record(old.physical)
            row.update(chests=[3,4], checked=True, track=[[297,610]], search_rechecks=2, prior_collected=[1,3,0])
            done = old.record("迪尔索特黑市")
            done.update(chests=[4,4], checked=True)
            collector.reset_after_takeover()
            self.assertEqual((row["checked"], row["track"], row["search_rechecks"]), (False, [], 0))
            self.assertEqual(row["prior_collected"], [1,3,0])
            self.assertTrue(done["checked"])

    def test_dialogue_never_clicks_or_resumes_a_stale_segment(self):
        # 第四章走过桥会进入长对话。允许等待剧情，不能点跳过或沿旧路线盲走。
        route = Route("all", True, PACKS, {}, hunt_chests=True)
        route.phase, route.pack, route.physical = "survey_walk", 4, "凯洛山"
        route.heading, route.segment, route.after_walk = [423, 260], [-9, -36], True
        passage = {"scene": "story_interruption"}
        with patch("map_collection.time.monotonic", side_effect=[0, 70, 180]):
            self.assertEqual(route.next(passage).fast_path_rule, "collect_story_wait")
            self.assertEqual(route.next(passage).action, "wait")
            self.assertEqual(route.next(passage).action, "pause_for_human")
        self.assertIsNone(route.heading)
        self.assertIsNone(route.segment)
        self.assertEqual(route.next(FIELD).fast_path_rule, "collect_minimap")
        self.assertIsNone(route.dialogue_started)
        self.assertEqual(route.next({"scene":"blocked","reason":"购买"}).action, "pause_for_human")

    def test_walk_map_can_close_only_the_immediate_same_area_gate_panel(self):
        # 第 367–369 步：走近封锁矿山的亮阵，点击小地图后出现移动魔法阵面板。
        panel = dict(scene="teleport", area="封锁矿山", back=[84, 55])

        def open_map():
            route = Route("all", True, PACKS, {}, hunt_chests=True)
            route.pack, route.physical, route.phase = 2, "封锁矿山", "survey_walk"
            route.heading = [707, 661]
            self.assertEqual(route.next(FIELD).fast_path_rule, "collect_walk")
            self.assertEqual(route.next(FIELD).fast_path_rule, "collect_minimap")
            self.assertFalse(route.after_walk)
            return route

        route = open_map()
        result = route.next(panel)
        self.assertEqual((result.fast_path_rule, result.x, result.y), ("collect_back", 84, 55))
        self.assertEqual(route.next(panel).action, "pause_for_human")
        # 不能选择目的地、在异区或箭头不明时点击，也不能跨帧保留许可。
        for invalid in (dict(panel, area="禁地矿山"), dict(panel, back=None),
                        dict(scene="travel", confirm=[576, 626])):
            self.assertEqual(open_map().next(invalid).action, "pause_for_human")
        route = open_map()
        self.assertEqual(route.next(dict(scene="loading")).action, "wait")
        self.assertEqual(route.next(panel).action, "pause_for_human")

    def test_hotfix_only_carries_confirmed_indices_from_complete_guide(self):
        # 换进程只保留已经确认的序号，旧的屏幕位置不能作为新的点击坐标。
        route = Route("all", True, PACKS, {}, hunt_chests=True)
        views = [[439,258], [340,703], [320,252], [225,371], [375,530]]
        saved = dict(area="封锁矿山",pack=2,visited=True,chests=[4,5],initial_chests=[2,5],
                     count_increases=2,guide_projection={"views":views},collected_views=views[1:3],
                     pending_reason="箱体未确认拾取，先复查其他位置")
        report = {"areas":[saved,dict(saved, area="Ι封锁矿山", count_increases=0)]}
        records = _records(route, report)
        self.assertEqual(len(records), 1)
        row = records["2:封锁矿山"]
        self.assertEqual(row["prior_collected"], [1,2])
        self.assertNotIn("collected_views", row)
        self.assertFalse(row["pending_reason"])
        saved["guide_projection"] = {"views":views[1:]}
        self.assertNotIn("prior_collected", _records(route, report)["2:封锁矿山"])

    def test_return_from_dead_end_is_new_leg_and_fallback_only_walks_once(self):
        # 封锁矿山西北支路的来回两次走位实际指向不同宝箱，不能用入巷位置惩罚出巷。
        first = {"kind": "chest", "point": [226.2, 368.8]}
        second = {"kind": "chest", "point": [341, 702.1]}
        route = Route("all", True, PACKS, {}, hunt_chests=True)
        route.pack, route.physical, route.phase = 2, "封锁矿山", "search"
        row = route.record(route.physical)
        row.update(track=[[248.4,400], [235.2,386.1], [225,379.2]], leg_target=first, leg_start=0)
        obs = {"itinerary": [second]}
        self.assertEqual(leg_track(row, obs), [])
        row.update(obs)
        row["track"].append([225.8,373.6])
        self.assertEqual(leg_track(row, dict(itinerary=[second])), [[225.8,373.6]])
        self.assertEqual(route.next(dict(FIELD, walk=[440,620])).fast_path_rule, "collect_walk")
        self.assertEqual(route.next(dict(FIELD, walk=[440,620])).fast_path_rule, "collect_minimap")

    def test_cross_loading_then_a_new_encounter_has_its_own_waits(self):
        # 115 和 867 步之前出现长时间的自动移动、黑屏和加载圆圈。
        route = Route("all", True, PACKS, {}, hunt_chests=True)
        route.phase, route.pack, route.physical = "cross", 12, "埃克夏城"
        for event in ([{"scene": "unknown"}]*9 + [dict(FIELD, moving=True)]*8 +
                      [{"scene": "loading"}]*7 + [{"scene": "unknown"}]*5):
            self.assertEqual(route.next(event).action, "wait")
        self.assertEqual(route.next(FIELD).fast_path_rule, "collect_minimap")
        route.next(dict(scene="map", area="埃克夏森林", back=BACK, chest_count=[0, 5]))
        # 502 步前有四帧未知、一次成功走位。刚走完的首帧不能继承前一轮超时。
        route.phase = "verify"
        for _ in range(4):
            self.assertEqual(route.next({"scene":"unknown"}).action, "wait")
        self.assertEqual(route.next(FIELD).fast_path_rule, "collect_minimap")
        self.assertEqual(route.next({"scene":"unknown"}).action, "wait")
        self.assertEqual(route.next({"scene":"blocked", "reason":"战败"}).action, "pause_for_human")
        for _ in range(6):
            self.assertEqual(route.next({"scene":"unknown"}).action, "wait")
        self.assertEqual(route.next({"scene":"unknown"}).action, "pause_for_human")

    def test_after_takeover_reopens_current_pack_instead_of_next_cover(self):
        with TemporaryDirectory() as folder:
            collector = MapCollector(CUAConfig(mfabd2_root=Path(folder)), "all", Path(folder), hunt_chests=True)
            old = collector.route
            old.phase, old.pack, old.physical, old.destination = "cross", 6, "施塔因之塔第7层", "施塔因之塔第8层"
            old.requested_travel = True
            collector.reset_after_takeover()
            route = collector.route
            self.assertIsNone(route.pack)
            self.assertFalse(route.requested_travel or route.destination)
            self.assertEqual(route.next(FIELD).fast_path_rule, "collect_minimap")
            route.next(dict(scene="map", area="施塔因之塔第8层", back=BACK, right=[515,480]))
            self.assertEqual((route.pack, route.physical), (6, "施塔因之塔第8层"))

    def test_hub_preview_can_offer_checked_exit_but_never_confirms_arrival(self):
        # 第 11 章从酒馆进入。关卡地图预览中有通往另一战斗区的红剑，只有再读现场才能确认。
        route = Route("all", True, PACKS, {}, hunt_chests=True)
        route.pack, route.phase = 11, "enter"
        route.next(FIELD)
        self.assertEqual(route.next(dict(scene="map", area="城内酒馆", left=[145,485])).fast_path_rule, "collect_left")
        page = dict(scene="map", area="城下小镇", chest_count=[0,3], back=BACK, exits={"罗坦城门":[395,209]})
        self.assertEqual(route.next(page).fast_path_rule, "collect_gate")
        self.assertEqual(route.physical, "城内酒馆")
        self.assertFalse(route.record("罗坦城门")["visited"])
        self.assertEqual(route.next(dict(scene="travel", confirm=[575,626])).fast_path_rule, "collect_travel")
        self.assertEqual(route.next(dict(scene="travel", confirm=[575,626])).action, "pause_for_human")
        self.assertEqual(route.record("城下小镇")["guide_chests"], 3)

    def test_missing_chests_not_marked_scanned(self):
        route = Route("all", True, PACKS, {}, hunt_chests=True)
        route.pack, route.phase = 4, "enter"
        route.next(FIELD)
        route.next(dict(scene="map",area="凯洛镇", right=[515,485]))
        route.next(dict(scene="map",area="凯洛山", chest_count=[0,4]))
        self.assertFalse(route.scanned)
        self.assertEqual(route.deferred, {4})
        self.assertFalse(route.record("凯洛山")["visited"])
        route.next(FIELD)
        self.assertEqual(route.next(dict(scene="packs",story_selected=True,
                                         targets={4:[204,835],5:[323,835]})).x, 323)

    def test_legacy_incomplete_scans_requeued_while_current_chapter_resumes(self):
        # 旧版第 4、5 章只看了标题。优先接续第 12 章，结束后从卡带栏回找前面未收齐的章节。
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "20261212_124706"
            source.mkdir()
            old = Route("all", True, PACKS, {}, hunt_chests=True)
            old.pack = 4
            old.record("凯洛山").update(previewed=True, chests=[0,4])
            cfg = CUAConfig(mfabd2_root=root, dry_run=False)
            data = dict(current_pack=12, scanned_packs=[4,5], dry_run=False, survey=False,
                        field_chests=True, scope="all", areas=list(old.records.values()), **progress_metadata(old,cfg))
            (source/"collection.json").write_text(json.dumps(data))
            active = Route("all", True, PACKS, {}, hunt_chests=True)
            with patch.dict("os.environ", {"_BD2_HOTFIX_FROM":source.name}):
                self.assertEqual(restore_progress(active, root/"20261212_134759",cfg), source.name)
            self.assertEqual(active.revisit, {4,5})
            self.assertEqual(active.resume_pack, 12)
            self.assertFalse(active.scanned)
            self.assertEqual(active.next(FIELD).fast_path_rule, "collect_minimap")
            active.next(dict(scene="map", area="埃克夏森林", chest_count=[2,5], back=BACK))
            self.assertEqual(active.physical, "埃克夏森林")
            self.assertEqual(active.choose(dict(story_selected=True,targets={13:[212,835]})).action,"swipe")
            self.assertEqual(active.choose(dict(story_selected=True, targets={3:[211,834],4:[333,835]})).x,333)
