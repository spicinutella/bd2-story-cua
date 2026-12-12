"""永久图鉴只操作隔离的临时目录，不使用玩家档案或游戏连接。"""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from treasure_atlas import TreasureAtlas


class AtlasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.packs = [{"id": 3, "name": "迷雾神射手",
                       "towns": [{"name": "布伦城", "chests": 1, "aliases": ["布倫城"]}],
                       "areas": [{"name": "布伦下水道", "chests": 5}]}]
        self.atlas = TreasureAtlas(self.root, "player-a", self.packs)

    def reopen(self, **kwargs):
        return TreasureAtlas(self.root, "player-a", self.packs, **kwargs)

    def test_chapter_19_reopens_with_real_names_and_preserves_observations(self):
        # 实机标题、攻略旧译和 OCR 错字对应同一张地图，不可因此重复搜箱。
        from guide_alignment import _guides
        atlas = TreasureAtlas(self.root, "player-19")
        names = ["通往暗夜世界入口之路各", "夜世界入口"]
        current = ["通往暗夜世界入口之路", "暗夜世界入口"]
        for index, name in enumerate(names):
            atlas.observe(19, name, [index, 1], status="count", page=index + 6, pages=7)
        atlas.finish_scan(19, names, complete=False)
        before = atlas.data["chapters"]["19"]["areas"]
        atlas.reload()
        chapter = atlas.data["chapters"]["19"]
        self.assertEqual(chapter["scanned"], current)
        self.assertEqual(atlas.counts(19), {current[0]: [0, 1], current[1]: [1, 1]})
        for old, new in zip(names, current):
            for key in ("checked", "history", "page", "pages"):
                self.assertEqual(chapter["areas"][new][key], before[old][key])
        for name in current + ["慰灵之所", "亡灵游地", "被遗忘的神殿", "通往神殿之路"]:
            self.assertIn(name, _guides())
            self.assertIn(name, chapter["guide"])

    def test_new_player_has_twenty_chapters_and_no_claimed_progress(self):
        # 图鉴目录含攻略，但新玩家默认没有任何实测数据。
        fresh = TreasureAtlas(self.root)
        self.assertEqual(list(fresh.data["chapters"]), list(map(str, range(1, 21))))
        self.assertFalse(any(fresh.complete(pack) for pack in range(1, 21)))
        self.assertEqual(fresh.counts(1), {})
        self.assertEqual(fresh.path, self.root / "atlas/default/index.html")

    def test_each_page_persists_and_profiles_are_independent(self):
        checked = datetime(2026, 12, 12, 8, 30).astimezone()
        self.atlas.observe(3, "布伦城", [0, 1], safe=True, page=1, pages=3, checked_at=checked)
        self.atlas.finish_scan(3, ["布伦城"], complete=False)
        resumed = self.reopen()
        self.assertEqual(resumed.counts(3), {"布伦城": [0, 1]})
        self.assertFalse(resumed.complete(3))
        self.assertTrue(resumed.data["chapters"]["3"]["areas"]["布伦城"]["safe"])
        self.assertEqual(resumed.data["chapters"]["3"]["areas"]["布伦城"]["checked"], checked.isoformat())
        self.assertEqual(TreasureAtlas(self.root, "player-b", self.packs).counts(3), {})
        for invalid in ("", "../a", "a/b", "A", "player\n", "a" * 49):
            with self.assertRaises(ValueError):
                TreasureAtlas(self.root, invalid, self.packs)

    def test_complete_requires_coverage_and_all_real_counts(self):
        # 计数已满、已翻完、攻略包含的有箱区域都读到，三项缺一不可。
        a = self.atlas
        a.observe(3, "布伦下水道", [5, 5])
        a.finish_scan(3, ["布伦下水道"], complete=True)
        self.assertFalse(a.complete(3))
        a.observe(3, "布伦城", None, status="none")
        a.observe(3, "狩猎场", None, status="none")
        names = ["布伦城", "布伦下水道", "狩猎场"]
        a.finish_scan(3, names, complete=True)
        self.assertFalse(a.complete(3))
        a.observe(3, "布伦城", [0, 1])
        self.assertFalse(a.complete(3))
        a.observe(3, "布伦城", [1, 1])
        self.assertTrue(self.reopen().complete(3))
        a.observe(3, "布倫城", [1, 1])
        self.assertTrue(self.reopen().complete(3))
        self.assertEqual(len(a.counts(3)), 2)
        a.finish_scan(3, names[:1], complete=False)
        self.assertFalse(a.complete(3))
        a.pending(3, "未解锁")
        self.assertEqual(self.reopen().data["chapters"]["3"]["reason"], "未解锁")

    def test_unreadable_or_bad_count_is_never_complete(self):
        a = self.atlas
        a.observe(3, "布伦城", [1, 1])
        a.observe(3, "布伦下水道", [5, 5])
        a.finish_scan(3, list(a.counts(3)), complete=True)
        for invalid in (None, [0, 0], [6, 5], [-1, 1], [True, 1], "5/5"):
            a.observe(3, "布伦下水道", invalid, status="count")
            self.assertFalse(a.complete(3))
            self.assertNotIn("布伦下水道", a.counts(3))
            self.assertIn("待复查 布伦下水道", a.summary(3))

    def test_full_rescan_archives_old_title_without_merging_evidence(self):
        # 第一轮的 OCR 错字占用了同一页。完整重扫后只能保留新标题作为调度依据。
        a = self.atlas
        a.observe(3, "布伦城音", [0, 1], page=1, pages=2, frame=Image.new("RGB", (40, 20)))
        a.observe(3, "布伦下水道", [5, 5], page=2, pages=2)
        a.finish_scan(3, ["布伦城音", "布伦下水道"], complete=True)
        a.observe(3, "布伦城", [1, 1], page=1, pages=2)
        names = ["布伦城", "布伦下水道"]
        a.finish_scan(3, names, complete=True)
        saved = self.reopen()
        chapter = saved.data["chapters"]["3"]
        self.assertTrue(saved.complete(3))
        self.assertEqual(set(saved.counts(3)), set(names))
        self.assertNotIn("布伦城音", saved.summary(3))
        self.assertEqual(len(chapter["areas"]["布伦城"]["history"]), 1)
        self.assertNotIn("photo", chapter["areas"]["布伦城"])
        archive, = chapter["archived"]
        self.assertEqual(archive["area"], "布伦城音")
        self.assertEqual(archive["record"]["history"][0]["count"], [0, 1])
        self.assertTrue((saved.path.parent / archive["record"]["photo"]).is_file())

    def test_rescan_preserves_rows_until_page_coverage_is_unambiguous(self):
        # 部分翻页、页码重复、旧页无页码或分页总数改变时都不归档。
        a = self.atlas
        a.observe(3, "旧页名称", [0, 1], page=1, pages=2)
        a.observe(3, "无页码分区", None, status="none")
        a.observe(3, "旧版分区", None, status="none", page=1, pages=3)
        a.observe(3, "布伦城", [1, 1], page=1, pages=2)
        a.observe(3, "布伦下水道", [5, 5], page=2, pages=2)
        names = ["布伦城", "布伦下水道"]
        a.finish_scan(3, names, complete=False)
        self.assertIn("旧页名称", self.reopen().counts(3))
        a.observe(3, "布伦下水道", [5, 5], page=1, pages=2)
        a.finish_scan(3, names, complete=True)
        self.assertIn("旧页名称", self.reopen().counts(3))
        a.observe(3, "布伦下水道", [5, 5], page=2, pages=2)
        a.finish_scan(3, names, complete=True)
        rows = self.reopen().data["chapters"]["3"]["areas"]
        self.assertEqual(set(rows), {*names, "无页码分区", "旧版分区"})
        self.assertFalse(a.complete(3))

    def test_proof_on_count_gain_and_verified_indices(self):
        # 同一读数重复出现，即使传入 gain，也不能声称有新开箱。
        a = self.atlas
        a.observe(3, "布伦下水道", [1, 5], frame=Image.new("RGB", (60, 40)))
        a.observe(3, "布伦下水道", [1, 5], gain=1)
        a.observe(3, "布伦下水道", [2, 5], gain=1, frame=Image.new("RGB", (60, 40), "red"),
                  guide={"views": [[123, 456]]}, gate={"dim_gates": [[222, 222]]})
        a.confirm_view(3, 0)
        a.confirm_view(3, 0, area="布伦下水道")
        saved = self.reopen()
        self.assertEqual(saved.verified_views(3), {"布伦下水道": [0]})
        self.assertIn("剩3箱", saved.summary(3))
        row = saved.data["chapters"]["3"]["areas"]["布伦下水道"]
        self.assertEqual([h["gain"] for h in row["history"]], [0, 1])
        self.assertEqual(row["gate"]["dim_gates"], [[222, 222]])
        for event in row["history"]:
            self.assertTrue((a.path.parent / event["photo"]).is_file())

    def test_empty_frame_between_counter_reads_and_reset(self):
        # 盘点中途无法读数时不跳过，恢复读数后可核对增量。计数回退会清除旧点位。
        a = self.atlas
        a.observe(3, "布伦下水道", [1, 5])
        a.observe(3, "布伦下水道", None)
        self.assertFalse(a.counts(3))
        a.observe(3, "布伦下水道", [2, 5], gain=1)
        a.confirm_view(3, 0)
        row = self.reopen().data["chapters"]["3"]["areas"]["布伦下水道"]
        self.assertEqual(row["history"][-1]["gain"], 1)
        a.observe(3, "布伦下水道", [0, 5])
        self.assertFalse(self.reopen().verified_views(3))

    def test_atomic_replace_failure_keeps_existing_ledger(self):
        # 模拟备份成功后主文件替换失败。
        a = self.atlas
        a.observe(3, "布伦城", [0, 1])
        replace = os.replace

        def fail_main(src, target):
            if target == a.path:
                raise OSError("模拟磁盘写入失败")
            replace(src, target)

        with patch("treasure_atlas.os.replace", side_effect=fail_main):
            with self.assertRaises(OSError):
                a.observe(3, "布伦城", [1, 1])
        self.assertEqual(self.reopen().counts(3), {"布伦城": [0, 1]})
        self.assertEqual(set(a.path.parent.iterdir()), {a.path, a.backup})

    def test_template_upgrade_keeps_counts_and_only_rewrites_once(self):
        # 旧模板误把箱数传给了第五个形参。升级页面不能丢掉计数、历史或原件。
        a = self.atlas
        a.observe(3, "布伦城", [0, 1], safe=True)
        current = a.path.read_text(encoding="utf-8")
        old = current.replace('"measure",r.count', '"measure",null,r.count')
        self.assertNotEqual(old, current)
        a.path.write_text(old, encoding="utf-8")
        self.assertEqual(self.reopen(read_only=True).counts(3), {"布伦城": [0, 1]})
        self.assertEqual(a.path.read_text(encoding="utf-8"), old)
        self.assertEqual(self.reopen().data["chapters"], a.data["chapters"])
        self.assertIn('"measure",r.count', a.path.read_text(encoding="utf-8"))
        with patch("treasure_atlas._atomic") as write:
            self.reopen()
            write.assert_not_called()
        self.assertEqual(a.backup.read_text(encoding="utf-8"), old)

    def test_corrupt_primary_recovers_previous_version(self):
        a = self.atlas
        a.observe(3, "布伦城", [0, 1])
        a.observe(3, "布伦城", [1, 1])
        a.path.write_text("broken")
        self.assertEqual(self.reopen(read_only=True).counts(3), {"布伦城": [0, 1]})
        self.assertEqual(a.path.read_text(), "broken")
        self.assertEqual(self.reopen().counts(3), {"布伦城": [0, 1]})
        self.assertEqual(a.path.read_bytes(), a.backup.read_bytes())
        a.path.write_text("broken")
        a.backup.write_text("broken")
        with self.assertRaises(ValueError):
            self.reopen()

    def test_dry_run_creates_no_files(self):
        target = self.root / "untouched"
        dry = TreasureAtlas(target, "guest", self.packs, read_only=True)
        dry.observe(3, "布伦城", [1, 1], frame=Image.new("RGB", (40, 20)))
        dry.finish_scan(3, ["布伦城"], complete=False)
        self.assertFalse(target.exists())

    def test_ocr_text_cannot_break_html_or_enter_model_summary(self):
        a = self.atlas
        payload = '</script><script>alert("bad")</script>&'
        a.observe(3, payload, [1, 1], source=payload)
        html = a.path.read_text(encoding="utf-8")
        self.assertNotIn(payload, html)
        self.assertNotIn("alert", self.reopen().summary(3))
        raw = html.split('<script id="atlas-data" type="application/json">')[1].split("</script>")[0]
        self.assertIn(payload, json.loads(raw)["chapters"]["3"]["areas"])
