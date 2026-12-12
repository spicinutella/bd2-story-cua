"""用临时运行目录验证跨进程巡查，不连接或操作游戏。"""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from config import CUAConfig
from map_collection import GUIDE, MapCollector, Route
from map_progress import progress_metadata, restore_progress

PACKS = json.loads(GUIDE.read_text(encoding="utf-8"))["packs"]


def route(scope="all", chapter=None, *, survey=False, chests=True):
    return Route(scope, chests, PACKS, {}, chapter=chapter, survey=survey)


class ProgressTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.run = self.root / "20261212_110001"
        self.run.mkdir()
        self.cfg = CUAConfig(mfabd2_root=self.root)
        self.session = str(uuid4())
        env = patch.dict(os.environ, BD2_STORY_GUI="1", BD2_COLLECTION_SESSION=self.session,
                         _BD2_HOTFIX_FROM="")
        env.start()
        self.addCleanup(env.stop)

    def save(self, old, name="20261212_110000", **fields):
        # 只写接续相关字段，额外内容用于模拟旧进程未完成的操作。
        directory = self.root / name
        directory.mkdir(exist_ok=True)
        data = dict(scope=old.scope, survey=old.survey, chapter=old.chapter, field_chests=old.chests,
                    physical=old.physical, current_pack=old.pack, scanned_packs=sorted(old.scanned),
                    areas=list(old.records.values()), dry_run=False, **progress_metadata(old, self.cfg))
        data.update(fields)
        (directory / "collection.json").write_text(json.dumps(data), encoding="utf-8")
        return name

    def test_restore_evidence_and_skip_scanned_without_carrying_controls(self):
        old = route()
        old.pack = 3
        old.scanned.add(3)
        old.record("第一分区").update(visited=True, previewed=True, chests=[2, 3], count_increases=1,
                                     gate="lit_on_site", lit_icons=[[235, 320]], dim_gates=[[366, 270]])
        old.pack = 8
        old.physical = "贫民区"
        old.record(old.physical).update(visited=True, chests=[0, 5], checked=True, unconfirmed_interactions=1,
                                        walks=[[450, 330]], track=[[420, 240]], tried_icons=[[360, 310]],
                                        tried_exits=["第一分区"], inspected=[[422, 355]], last_plan={"near_gate": True},
                                        board_attempt=True, gate_inspected=True, ground_attempt=True)
        source = self.save(old, phase="navigate", requested_travel=True, gate_hand_sent=True,
                           destination="贫民区", target_icon=[360, 310])
        active = route()
        self.assertEqual(restore_progress(active, self.run, self.cfg), source)
        self.assertEqual((active.resume_pack, active.scanned), (8, {3}))
        first = active.records["3:第一分区"]
        self.assertTrue(first["visited"] and first["previewed"])
        self.assertEqual((first["chests"], first["count_increases"], first["gate"]), ([2, 3], 1, "lit_on_site"))
        self.assertTrue(first["pending_reason"])
        self.assertEqual(first["lit_icons"] + first["dim_gates"], [])
        row = active.records["8:贫民区"]
        self.assertEqual(row["unconfirmed_interactions"], 1)
        self.assertFalse(row["checked"])
        for key in ("walks", "track", "tried_icons", "tried_exits", "inspected", "last_plan",
                    "board_attempt", "gate_inspected", "ground_attempt"):
            self.assertFalse(row.get(key))
        self.assertTrue(active.needs_relocation())
        self.assertIsNone(active.pack)
        self.assertFalse(active.physical or active.destination or active.target_icon or active.gate_hand_sent)
        self.assertIsNone(active.verify_chest)
        # 上一个进程正在等待确认也不允许新进程直接按确定。
        self.assertEqual(active.next({"scene": "travel", "confirm": [560, 620]}).action, "pause_for_human")
        action = active.next({"scene": "packs", "story_selected": True, "targets": {3: [222, 820], 8: [330, 820]}})
        self.assertEqual((action.fast_path_rule, action.x, active.pack), ("collect_pack", 330, 8))

    def test_latest_matching_scope_and_same_second_suffix_win(self):
        old = route("chapter", 6)
        old.pack = 6
        old.record("第六分区").update(chests=[1, 2])
        self.save(old, "20261212_110000_99")
        old.record("第六分区").update(chests=[2, 2])
        source = self.save(old, "20261212_110000_100")
        self.save(route("chapter", 7), "20261212_110000_101", done=True)
        self.save(old, "20261212_110000_102", survey=True, done=True)
        self.save(old, "20261212_110000_103", field_chests=False, done=True)
        self.save(old, "20261212_110000_104", dry_run=True, done=True)
        target = route("chapter", 6)
        # 变更步数、间隔不改变巡查身份。
        self.assertEqual(restore_progress(target, self.run, replace(self.cfg, max_steps=100, step_interval_sec=2)), source)
        self.assertEqual(target.records["6:第六分区"]["chests"], [2, 2])
        self.assertIsNone(restore_progress(route(), self.run, self.cfg))

    def test_actual_collectors_relocate_across_two_interruptions_then_begin_a_new_sweep(self):
        # 只替换识别器，运行真实的决策、报告原子写入以及下一个进程的读取逻辑。
        def collector(suffix):
            directory = self.root / f"20261212_1150{suffix:02d}"
            directory.mkdir()
            return MapCollector(self.cfg, "chapter", directory, chapter=1, survey=True)

        def observe(instance, **frame):
            with patch("map_collection.inspect_frame", return_value=frame):
                return instance.decide(None, None, None, None).fast_path_rule

        first = collector(1)
        self.assertEqual(observe(first, scene="packs", story_selected=True, targets={1: [200, 824]}), "collect_pack")
        self.assertEqual(observe(first, scene="field", minimap=[155, 201]), "collect_minimap")
        self.assertEqual(observe(first, scene="map", area="卢戈森林", chest_count=[1, 3],
                                 right=[520, 486]), "collect_right")
        second = collector(2)
        self.assertEqual(second.resumed_from, first.path.parent.name)
        self.assertEqual(observe(second, scene="field", minimap=[155, 201]), "collect_minimap")
        self.assertFalse(second.route.pack or second.route.physical)
        third = collector(3)
        self.assertEqual(third.resumed_from, second.path.parent.name)
        self.assertEqual(observe(third, scene="field", minimap=[155, 201]), "collect_minimap")
        self.assertEqual(observe(third, scene="map", area="卢戈森林深处", chest_count=[2, 3]), "collect_end")
        final = json.loads(third.path.read_text(encoding="utf-8"))
        self.assertTrue(final["done"])
        self.assertEqual(final["scanned_packs"], [1])
        self.assertEqual([row["chests"] for row in final["areas"]], [[1, 3], [2, 3]])
        fresh = collector(4)
        self.assertIsNone(fresh.resumed_from)
        self.assertFalse(fresh.route.records or fresh.route.scanned)

    def test_hotfix_requeues_only_missed_trial_once(self):
        # 第 18 章接续后才补查试炼之路。没有修复的剧情锁仍然暂缓。
        old = Route("all", True, PACKS, {}, hunt_chests=True)
        old.pack = 17
        old.record("试炼之路").update(visited=True, chests=[0,4])
        old.pack = 18
        for revision, expected in [(7, {17}), (8, {17}), (9, {17}), (10, {17}), (11, {17}), (12, set())]:
            os.environ["_BD2_HOTFIX_FROM"] = self.save(old, deferred_packs=[3,4,5,10,17], exit_revision=revision)
            active = Route("all", True, PACKS, {}, hunt_chests=True)
            self.assertTrue(restore_progress(active, self.run, self.cfg))
            self.assertEqual(active.retry_exits, expected)
            self.assertEqual(active.resume_pack, 18)

    def test_relocation_hint_is_not_proof_of_the_actual_pack(self):
        old = route()
        old.pack = 1
        self.save(old)
        active = MapCollector(self.cfg, "all", self.run).route
        self.assertEqual(active.next(dict(scene="field", minimap=[154, 235])).fast_path_rule, "collect_minimap")
        decision = active.next(dict(scene="map", area="封锁矿山", back=[107, 56]))
        self.assertEqual(decision.fast_path_rule, "collect_back")
        self.assertIsNone(active.pack)
        self.assertFalse(active.physical or active.records or active.resume_pack)

    def test_hunt_restores_counts_but_not_gate_clicks_or_existing_white_rings(self):
        # 接续只恢复数量，既有白阵不算欠缺，也不沿用上一进程的走位坐标。
        old = Route("all", True, PACKS, {}, hunt_chests=True)
        old.pack = 1
        old.record("卢戈森林").update(visited=True, chests=[3,3], gate="lit_on_site",
                                    map_icons=[[220,535],[393,690]], activated_icons=[[393,690]])
        self.save(old)
        active = Route("all", True, PACKS, {}, hunt_chests=True)
        self.assertTrue(restore_progress(active, self.run, self.cfg))
        row = active.records["1:卢戈森林"]
        self.assertEqual(row["prior_activations"], 1)
        self.assertFalse(row.get("activated_icons") or row["pending_reason"])

    def test_finished_report_is_boundary_not_permission_to_reopen_an_older_run(self):
        for old, latest in [(route(), {"done": True}), (route(), {"scanned_packs": list(range(1, 21))}),
                            (route("chapter", 6), {"scanned_packs": [6]})]:
            with self.subTest(latest=latest):
                self.save(old, "20261212_110000")
                self.save(old, "20261212_110000_01", **latest)
                active = route(old.scope, old.chapter)
                self.assertIsNone(restore_progress(active, self.run, self.cfg))
                self.assertFalse(active.scanned or active.records)

    def test_no_resume_across_application_game_or_config_boundaries(self):
        old = route()
        source = self.save(old)
        metadata = (self.root / source / "collection.json").read_text(encoding="utf-8")
        self.assertNotIn(self.session, metadata)
        self.assertNotIn(self.cfg.playcover_address, metadata)
        for kwargs in [dict(dry_run=True), dict(playcover_bundle_id="other"), dict(playcover_address="other"),
                       dict(mfabd2_root=self.root / "alt"), dict(enable_knowledge_base=False)]:
            with self.subTest(fields=kwargs):
                self.assertIsNone(restore_progress(route(), self.run, replace(self.cfg, **kwargs)))
        for session in [str(uuid4()), "", "bad-id"]:
            with patch.dict(os.environ, BD2_COLLECTION_SESSION=session):
                self.assertIsNone(restore_progress(route(), self.run, self.cfg))
        with patch.dict(os.environ, BD2_STORY_GUI="0"):
            self.assertIsNone(restore_progress(route(), self.run, self.cfg))
        self.assertIsNone(restore_progress(route(survey=True), self.run, self.cfg))
        self.assertIsNone(restore_progress(route(chests=False), self.run, self.cfg))
        self.assertIsNone(restore_progress(route("chapter", 8), self.run, self.cfg))

    def test_current_only_accepts_exact_one_shot_hotfix_source_even_with_unlimited_steps(self):
        for gui in ["1", "0"]:
            with self.subTest(gui=gui), patch.dict(os.environ, BD2_STORY_GUI=gui):
                old = route("current")
                old.physical = "卢戈森林深处"
                old.record(old.physical).update(chests=[1, 3], visited=True)
                old.record("其他区域").update(chests=[0, 4])
                source = self.save(old)
                self.save(old, "20261212_110000_01", done=True)
                target = route("current")
                self.assertIsNone(restore_progress(target, self.run, self.cfg))
                os.environ["_BD2_HOTFIX_FROM"] = source
                self.assertEqual(restore_progress(target, self.run, replace(self.cfg, max_steps=0)), source)
                self.assertEqual(list(target.records), ["current:卢戈森林深处"])
                self.assertEqual(target.record(old.physical)["chests"], [1, 3])
                self.assertTrue(target.needs_relocation())
                self.assertIsNone(restore_progress(route("current"), self.run, self.cfg))

    def test_hotfix_cannot_switch_to_another_user_or_fall_back_to_unrelated_run(self):
        source = self.save(route())
        for name in ["../" + source, "20261212_105959", self.run.name]:
            os.environ["_BD2_HOTFIX_FROM"] = name
            self.assertIsNone(restore_progress(route(), self.run, self.cfg))
        with patch.dict(os.environ, BD2_COLLECTION_SESSION=str(uuid4()), _BD2_HOTFIX_FROM=source):
            self.assertIsNone(restore_progress(route(), self.run, self.cfg))

    def test_malformed_and_linked_records_do_not_control_a_fresh_run(self):
        old = route()
        source = self.save(old, scanned_packs=[True, 3])
        self.assertIsNone(restore_progress(route(), self.run, self.cfg))
        file = self.root / source / "collection.json"
        for data in [b"{", b"[]", b"\xff", b"x" * (4 * 1024 * 1024 + 1)]:
            file.write_bytes(data)
            self.assertIsNone(restore_progress(route(), self.run, self.cfg))
        hidden = self.save(old, "not-a-run")
        file.unlink()
        file.symlink_to(self.root / hidden / "collection.json")
        (self.root / "20261212_110000_01").symlink_to(self.root / hidden, target_is_directory=True)
        self.assertIsNone(restore_progress(route(), self.run, self.cfg))

    def test_chapter_records_do_not_assign_visits_or_counters_from_bad_data(self):
        source = self.save(route("chapter", 3), areas=[
            None, {"pack": 4, "area": "第四章"}, {"pack": True, "area": "异常章"},
            {"pack": 3, "area": "第三章", "previewed": True, "visited": 1, "gate": "lit_on_site",
             "chests": [True, 2], "count_increases": 9, "map_icons": [[211, 340]], "lit_icons": []},
        ])
        target = route("chapter", 3)
        self.assertEqual(restore_progress(target, self.run, self.cfg), source)
        self.assertEqual(list(target.records), ["3:第三章"])
        row = target.records["3:第三章"]
        self.assertTrue(row["previewed"] and row["pending_reason"])
        self.assertEqual((row["visited"], row["gate"], row["chests"], row["count_increases"]),
                         (False, "unverified", None, 0))
