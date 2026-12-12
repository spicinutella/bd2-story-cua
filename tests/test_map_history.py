"""仅在临时目录中回放 MFABD2 的 OCR 日志格式。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import map_history


def frame(area="战斗Ⅰ 凯洛山", notice="没有已激活的魔法阵。", title="移动魔法阵"):
    return [
        {"box": [162, 21, 171, 37], "score": 0.99, "text": title},
        {"box": [565, 595, 137, 17], "score": 0.99, "text": notice},
        {"box": [554, 632, 171, 24], "score": 0.93, "text": area},
    ]


def entry(items, stamp="2026-12-12 09:24:22.957"):
    data = json.dumps(items, ensure_ascii=False)
    return f"[{stamp}][DBG][OCRer.cpp] [all_results_={data}] [filtered_results_=[]]\n"


class MapHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.debug = self.root / "debug"
        self.debug.mkdir()
        self.log = self.debug / "maafw.log"

    def test_latest_timestamp_across_rotations_and_area_normalization(self):
        older = entry(frame("战斗I凯洛山"), "2026-12-11 23:12:24.156")
        (self.debug / "maafw.bak.1.log").write_text(older, encoding="utf-8")
        traditional = frame("戰鬥 Ⅱ 布倫下水道深處", "沒有已啟用的魔法陣。", "移動魔法陣")
        self.log.write_text(entry(frame()) + entry(traditional[::-1]) + older, encoding="utf-8")
        self.assertEqual(map_history.missing_gates(self.root), {
            "凯洛山": "2026-12-12 09:24:22.957",
            "布倫下水道深處": "2026-12-12 09:24:22.957",
        })

    def test_rejects_split_frames_wrong_screen_uncertain_and_ambiguous_results(self):
        low = frame()
        low[1]["score"] = 0.31
        misplaced = frame()
        misplaced[1]["box"][1] = 200
        examples = [frame()[:2], frame()[2:], low, misplaced, frame(""), frame("战斗Ⅱ"),
                    frame("战斗Ⅰ未知"), frame("战斗Ⅰ???"), frame(title="探索"),
                    frame(notice="有已激活的魔法阵。"), frame() + frame("战斗Ⅱ禁地矿山")]
        self.log.write_text("".join(map(entry, examples)), encoding="utf-8")
        self.assertEqual(map_history.missing_gates(self.root), {})

    def test_missing_unrelated_or_malformed_logs_have_no_effect(self):
        self.assertEqual(map_history.missing_gates(self.root / "absent"), {})
        (self.debug / "another.log").write_text(entry(frame()), encoding="utf-8")
        bad = entry(frame(), "2026-00-00 50:00:99") + entry({"text": "魔法阵"}) + entry(frame())[:100]
        self.log.write_bytes(bad.encode() + b"\xff\n")
        self.assertEqual(map_history.missing_gates(self.root), {})

    def test_reads_only_tail_within_budget(self):
        valid = entry(frame("安全施塔因之塔第1层")).encode()
        self.log.write_bytes(entry(frame()).encode() + valid)
        with patch.object(map_history, "_MAX_BYTES", len(valid)):
            self.assertEqual(map_history.missing_gates(self.root),
                             {"施塔因之塔第1层": "2026-12-12 09:24:22.957"})
