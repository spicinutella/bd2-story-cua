"""卡带栏置顶顺序、播放遮罩及编号核验的离线测试。"""

import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PIL import Image

from map_shelf_vision import verified_packs


class ShelfTests(unittest.TestCase):
    def setUp(self):
        self.img = np.zeros((720, 1280, 3), np.uint8)
        self.fast = Mock()
        # 模拟三张完整卡和一张边缘残卡。首张是置顶并处于游戏中的第 3 章。
        for x in (120, 264, 408, 1272):
            self.img[563, x-55:x+55] = 145
        self.img[636:638, 90:150] = [30, 186, 245]
        self.img[591:602, 116:124] = [30, 186, 245]
        self.candidates = {7: (206, 834), 1: (319, 834)}

    def read(self, *numbers):
        self.fast._match_ocr.side_effect = [SimpleNamespace(text=str(n)) for n in numbers]
        return verified_packs(self.fast, self.img, self.candidates)

    def test_two_badge_reads_and_gold_play_marker(self):
        targets, active = self.read(3, 7, 1, 3)
        self.assertEqual(active, 3)
        self.assertEqual(targets, {**self.candidates, 3: (93.8, 830.6)})
        # 不同裁切结果冲突或中央播放标记缺失时，不能用金色底线猜测当前卡。
        self.assertEqual(self.read(3, 7, 1, 8), (self.candidates, None))
        self.img[591:602, 116:124] = 0
        self.assertEqual(self.read(3, 7, 1), (self.candidates, None))

    def test_badge_conflict_duplicates_and_locked_cards(self):
        self.assertEqual(self.read(3, 1, 7, 3)[0].keys(), {3})
        self.assertEqual(self.read(7, 7, 1), ({1: self.candidates[1]}, None))
        self.candidates.clear()
        self.assertEqual(self.read(3, 7, 1, 3)[0].keys(), {3})


@unittest.skipUnless(os.environ.get("BD2_REPLAY_RAW_DIR"), "未提供卡带栏回放")
class ShelfReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 使用内存回放控制器，不建立游戏连接。
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        cls.fast = SavedFrameTests.fast

    def test_pinned_three_seven_precede_chapter_one(self):
        from map_collection import pack_targets

        # 原图是每周奖励标签，同款剧情卡在此仅离线检验编号和金色播放标记。
        root = Path(os.environ["BD2_REPLAY_RAW_DIR"])
        for stamp, sequence in (("09.18.55.922", [3, 7, 1, 2, 4, 5, 6, 8]),
                                ("09.19.51.387", [7, 1, 2, 4, 5, 6, 8, 9])):
            path = next(root.glob(f"*{stamp}_Collect_PackLocation_PassFieldsAndHub.png"), None)
            if path is None:
                self.skipTest("缺少置顶剧情卡原图")
            with Image.open(path) as im:
                img = np.ascontiguousarray(np.asarray(im.convert("RGB"))[:, :, ::-1])
            targets, active = verified_packs(self.fast, img, pack_targets(self.fast, img))
            self.assertEqual(active, sequence[0])
            self.assertEqual(sorted(targets, key=targets.get), sequence)
