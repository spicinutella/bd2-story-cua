"""图鉴页码、宝箱状态及可选的只读 Maa 实图回放。"""

import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PIL import Image

from fast_path import LocalOCRFastPath
from map_vision import _area, _navigation, _pagination, observe


def line(text, x=190):
    return SimpleNamespace(text=text, box=(x, 28, 92, 25), score=.99)


class AtlasVisionTests(unittest.TestCase):
    def setUp(self):
        # 仅模拟地图按钮、统计栏问号及标题，页码和箱子由各测试独立添加。
        self.frame = np.full((720, 1280, 3), 40, np.uint8)
        self.frame[647:670, 1024:1168] = 218
        self.frame[644:652, 477:492] = 112
        self.frame[644:652, 483:486] = 55
        self.fast = LocalOCRFastPath(Path("."))
        self.fast._ocr_lines = lambda img, roi: [line("世界地图 探索")] if roi[1] == 612 else []
        self.fast._match_ocr = Mock(return_value=None)

    def read(self):
        return _navigation(self.fast, self.frame, [line("安全 布伦城 普通?")])

    def bars(self, page, pages):
        # 真实地图的分段条位于标题下方，并随分区数量向右延伸。
        for index in range(pages):
            x = round(193 + index * 34.5)
            self.frame[64:69, x:x+27] = 218 if index + 1 == page else 65

    def test_page_number_and_ambiguous_transitions(self):
        self.assertEqual(_pagination(self.frame), {})
        for page, pages in ((1, 5), (2, 5), (5, 5), (3, 6), (12, 14)):
            self.bars(page, pages)
            self.assertEqual(_pagination(self.frame), {"page": page, "pages": pages})
        # 切换动画中的双高亮、灰条缺口以及无高亮都不可用作翻页证据。
        self.frame[64:69, 193:220] = 218
        self.assertEqual(_pagination(self.frame), {})
        self.bars(1, 14)
        self.frame[64:69, 225:257] = 40
        self.assertEqual(_pagination(self.frame), {})
        self.bars(0, 14)
        self.assertEqual(_pagination(self.frame), {})

    def test_repeated_floor_preserves_distinct_numbers(self):
        self.assertEqual(_area([line("安全 施塔因之塔第8层"), line("层普通?", 430)]), "施塔因之塔第8层")
        self.assertEqual(_area([line("戰鬥II 第10層層出現暗屬性怪物")]), "第10層")
        self.assertEqual(_area([line("安全施塔因之塔弟8层"), line("晋通7", 430)]), "施塔因之塔第8层")

    def test_no_chest_and_unreadable_chest_are_different(self):
        self.bars(1, 5)
        result = self.read()
        self.assertTrue(result["safe_zone"])
        self.assertEqual(result["area"], "布伦城")
        self.assertEqual(result["counter_status"], "none")
        # 页脚缺失和只见箱盖时不能判定为无宝箱。
        self.frame[644:652, 477:492] = 40
        self.assertEqual(self.read()["counter_status"], "unknown")
        self.frame[644:652, 477:492] = 112
        self.frame[644:652, 483:486] = 55
        self.frame[629:636, 206:227] = 150
        self.assertEqual(self.read()["counter_status"], "unknown")

    def test_shifted_chest_and_one_pixel_seam(self):
        # 白色未满图标经缩放后只剩一行暗缝，灰色满额图标整体偏下一像素。
        for y, light, digits, expected in ((629, 215, "0/1", [0, 1]), (630, 137, "3/3", [3, 3])):
            self.frame[627:650, 200:230] = 40
            self.frame[y:y+18, 206:227] = light
            self.frame[y+8, 206:227] = 73
            self.frame[y+9:y+15, 215:219] = 50
            self.fast._match_ocr.return_value = line(digits)
            result = self.read()
            self.assertEqual(result["counter_status"], "count")
            self.assertEqual(result["chest_count"], expected)
            self.fast._match_ocr.return_value = None
            self.assertEqual(self.read()["counter_status"], "unknown")


@unittest.skipUnless(os.environ.get("BD2_ATLAS_SCREENSHOTS") or os.environ.get("BD2_REPLAY_RAW_DIR"),
                     "未提供图鉴截图或实机回放")
class AtlasScreenshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 仅读取指定目录中对应文件，Maa 使用会拒绝一切设备输入的回放控制器。
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        cls.fast = SavedFrameTests.fast

    def screenshot(self, prefix, size, crop=None):
        folder = Path(os.environ["BD2_ATLAS_SCREENSHOTS"])
        with Image.open(next(folder.glob("codex-clipboard-" + prefix + "*.png"))) as original:
            # 使用实际游戏内容的 16:9 边界归一化，排除桌面和窗口标题栏。
            im = original.convert("RGB")
            if crop:
                im = im.crop(crop)
            return np.ascontiguousarray(np.asarray(im.resize(size))[:, :, ::-1])

    @unittest.skipUnless(os.environ.get("BD2_ATLAS_SCREENSHOTS"), "未提供四张图鉴截图")
    def test_minimap_summary_pager_and_both_counters(self):
        field = self.screenshot("f4f8e498", (1280, 720), (2, 22, 3634, 2065))
        self.assertIn("minimap", observe(self.fast, field))
        summary = self.screenshot("ed05c648", (1280, 720), (4, 14, 3636, 2057))
        town = observe(self.fast, summary)
        self.assertTrue(town["safe_zone"])
        self.assertEqual((town["area"], town["page"], town["pages"]), ("布伦城", 1, 5))
        self.assertEqual(town["chest_count"], [0, 1])
        self.assertNotIn("left", town)
        self.assertIn("right", town)
        # 局部截图只验证本身包含的特征，用完整地图作为其余控件的背景。
        counter = summary.copy()
        counter[588:683, 170:256] = self.screenshot("8b06b16e", (86, 95))
        self.assertEqual(observe(self.fast, counter)["chest_count"], [3, 3])
        map_frame = summary.copy()
        map_frame[64:596, 77:767] = self.screenshot("4311e61c", (690, 532))
        page = observe(self.fast, map_frame)
        self.assertEqual((page["page"], page["pages"]), (2, 5))
        for direction in ("left", "right"):
            self.assertTrue(460 < page[direction][1] < 520)

    @unittest.skipUnless(os.environ.get("BD2_REPLAY_RAW_DIR"), "未提供塔楼地图回放")
    def test_seven_tower_pages_and_non_chest_areas(self):
        # 同一章节先后出现 6 页和 7 页，楼层号与页码并不对应，不能按攻略推算。
        root = Path(os.environ["BD2_REPLAY_RAW_DIR"])
        pages = [
            ("111129464048", "施塔因之塔第1层", None),
            ("111142226004", "施塔因之塔第6层", [1, 1]),
            ("111143453738", "施塔因之塔第7层", [1, 1]),
            ("111144648669", "施塔因之塔第8层", None),
            ("111145852193", "施塔因之塔宿舍", None),
            ("111147059052", "施塔因之塔第13层", [0, 1]),
            ("111219366409", "封印指定室", None),
        ]
        for index, (stamp, name, count) in enumerate(pages, 1):
            path = root / (stamp + ".png")
            if not path.is_file():
                self.skipTest("缺少塔楼地图原图")
            with Image.open(path) as im:
                frame = np.ascontiguousarray(np.asarray(im.convert("RGB"))[:, :, ::-1])
            page = observe(self.fast, frame)
            self.assertEqual((page["area"], page["page"], page["pages"]), (name, index, 7))
            self.assertEqual(page["counter_status"], "count" if count else "none")
            self.assertEqual(page.get("chest_count"), count)
            self.assertEqual("left" in page, index > 1)
            self.assertEqual("right" in page, index < 7)
