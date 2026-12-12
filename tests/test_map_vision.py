"""地图识别的无设备回归测试。可用 BD2_REPLAY_RAW_DIR 补充 Maa 原图回放。"""

import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from fast_path import LocalOCRFastPath
from map_vision import auto_move_dialog, observe, travel_dialog


def item(text, box, score=.99):
    return SimpleNamespace(text=text, box=box, score=score)


class MapVisionTests(unittest.TestCase):
    def test_material_reward_obscures_avatar_until_it_fades(self):
        # 在无设备环境也检验必须同时具备横条及文字，再回放第一记忆空间的真实遮挡。
        from map_vision import route_banner
        frame = np.zeros((720,1280,3), dtype=np.uint8)
        frame[309:347, 150:417] = (102,76,46)
        self.assertFalse(route_banner(frame))
        frame[319:336, 202:268:3] = 233
        self.assertTrue(route_banner(frame))
        root = Path(__file__).resolve().parents[1]/"runs/hunt_replay/205110"
        for step, visible in [(316,True), (323,True), (326,False), (334,False)]:
            path = root / f"step_{step}.jpg"
            if path.exists():
                with Image.open(path) as im:
                    self.assertEqual(route_banner(np.asarray(im.convert("RGB"))[:,:,::-1]), visible)

    def test_route_banner_requires_both_borders_and_text(self):
        # 路面和地名会在同一高度出现，单个标记不能令路线一直等待。
        from map_vision import route_banner
        frame = np.full((720,1280,3), 30, dtype=np.uint8)
        frame[154:184, 200:1100] = 18
        self.assertFalse(route_banner(frame))
        frame[160:176, 550:680:3] = 231
        self.assertTrue(route_banner(frame))
        frame[184:195, 200:1100] = 18
        self.assertFalse(route_banner(frame))

    def setUp(self):
        self.img = np.full((720, 1280, 3), 40, np.uint8)
        self.fast = LocalOCRFastPath(Path("."))
        self.fast._ready = self.fast._templates_ready = True
        self.fast.detect_interaction_hand = Mock(return_value=None)
        self.icons = {}
        self.lines = {}
        self.fast._match_template = lambda im, name, roi, threshold, **kw: self.icons.get(name)
        self.fast._ocr_lines = lambda im, roi: self.lines.get(roi[1], [])
        self.fast._match_ocr = Mock(return_value=None)

    def read(self):
        return observe(self.fast, self.img)

    def icon(self, name, box):
        x, y, w, h = box
        self.img[y:y+h, x:x+w] = 235
        self.icons[name + ".png"] = item("", box)

    def field(self):
        self.icon("Run", (1067, 535, 62, 65))
        self.icon("UI_QuickPack_GE", (534, 635, 40, 40))
        self.icon("UI_miniMap_B", (312, 263, 20, 24))

    def test_glare_alone_never_supplies_a_minimap(self):
        # 全白窗口、单个减号或缺少左侧图案时，不猜测地图中心。
        from map_vision import _sunlit_minimap
        self.img[263:287,312:332] = 255
        self.assertFalse(_sunlit_minimap(self.img))
        self.img[273:277,317:327] = 218
        self.assertFalse(_sunlit_minimap(self.img))

    def test_corridor_glare_needs_both_icons_pack_and_run(self):
        # 同一实景逐一遮去关键按钮，任意一项消失都不能启用亮窗补读。
        root = Path(__file__).resolve().parents[1] / "runs/hunt_replay/195350"
        if not (root / "window.png").is_file():
            self.skipTest("缺少右侧回廊实机画面")
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        with Image.open(root / "window.png") as frame:
            img = np.asarray(frame.convert("RGB"))[:, :, ::-1].copy()
        fast = SavedFrameTests.fast
        obs = observe(fast, img)
        self.assertEqual((obs["scene"], obs["minimap"]), ("field", [164.8,252.8]))
        for x,y,w,h in ((101,255,40,40),(306,257,32,36),(476,610,170,90),(1040,516,120,110)):
            missing = img.copy()
            missing[y:y+h,x:x+w] = 0
            self.assertNotEqual(observe(fast, missing)["scene"], "field")

    def test_bridge_rejection_beats_valid_walk_but_not_quest_text(self):
        # 第四章桥仍然画在道路上。只阻止游戏明确拒绝的过桥尝试。
        self.field()
        def match(img, patterns, roi, **kwargs):
            if any(re.search(pattern, notice) for pattern in patterns):
                return item(notice, (540, 160, 188, 19))
        self.fast._match_ocr.side_effect = match
        for notice in ("蓝色魔力屏障挡住了桥。", "紅色魔力屏障擋住了橋。",
                       "寻找消除粘网陷阱的方法吧", "尋找消除黏網陷阱的方法吧"):
            self.assertEqual(self.read(), {"scene": "blocked", "reason": notice})
        for notice in ("解除魔力屏障", "通过黄色魔力屏障", "前往魔物粘网陷阱所在地"):
            self.assertEqual(self.read()["scene"], "field")

    def navigation(self):
        self.img[647:670, 1024:1168] = 218
        self.lines[15] = [item("战斗I 施塔因之塔第6层出现暗属性怪物", (190, 28, 442, 26))]
        self.lines[612] = [item("世界地图", (1058, 649, 67, 21)), item("探索0", (884, 649, 62, 21))]
        self.icon("Nvimap_Butt_left", (158, 326, 51, 49))
        self.icon("Nvimap_Butt_right", (634, 326, 50, 50))

    def test_map_gates_menu_and_unlabelled_exits(self):
        self.navigation()
        self.icon("Nvi_TpCircleMap", (340, 412, 40, 40))
        self.lines[88] = [item("魔法陣", (310, 212, 60, 24)), item("别的地名", (348, 285, 80, 13))]
        result = self.read()
        self.assertEqual(result["scene"], "map")
        self.assertEqual(result["area"], "施塔因之塔第6层")
        self.assertEqual(result["gate"], [281.2, 600.0])
        self.assertEqual(result["gates"], [result["gate"]])
        self.assertIn("gate_menu", result)
        self.assertNotIn("exits", result)
        self.assertNotIn("lit_gate", result)
        self.assertLess(result["left"][0], result["right"][0])
        self.img //= 2
        self.assertEqual(self.read()["scene"], "unknown")

    def test_achievement_hides_the_map_name_after_looting(self):
        # 即使页脚和计数已可读，也不能把被成就条截断的地名当作另一张地图。
        self.navigation()
        for color in ([161, 88, 123], [64, 147, 184]):
            self.img[25:59, 338:942] = color
            self.assertEqual(self.read(), {"scene": "loading"})
        self.img[25:59, 338:942] = 35
        self.assertEqual(self.read()["area"], "施塔因之塔第6层")
        self.lines[15] = [item("战斗I 卢戈森✓成就", (188, 19, 331, 27))]
        self.assertEqual(self.read(), {"scene": "loading"})

    def test_exit_requires_crossed_swords_under_unique_label(self):
        self.navigation()
        self.lines[88] = [item("施塔因之塔第7层", (358, 285, 80, 14))]
        dy, dx = np.ogrid[-11:11, -11:11]
        patch = self.img[296:318, 387:409]
        patch[dx**2 + dy**2 < 49] = [25, 30, 205]
        self.assertNotIn("exits", self.read())
        patch[:] = 45
        patch[np.abs(np.abs(dx) - np.abs(dy)) <= 1] = [25, 30, 205]
        self.assertEqual(self.read()["exits"], {"施塔因之塔第7层": [310.9, 426.4]})
        self.lines[88] *= 2
        self.assertNotIn("exits", self.read())

    def test_only_count_fraction_under_lit_locked_chest_shape(self):
        self.navigation()
        def rec(im, labels, roi, **kwargs):
            if kwargs.get("only_rec"):
                return item(self.digits, roi)
        self.fast._match_ocr = rec
        self.digits = "1/3"
        self.assertNotIn("chest_count", self.read())
        # 用几何图形模拟箱盖、锁孔、箱体。单有分数、纯白或同色块均不够。
        self.img[629:647, 206:227] = 255
        self.assertNotIn("chest_count", self.read())
        self.img[636:638, 206:227] = 45
        self.img[638:644, 215:219] = 45
        self.assertEqual(self.read()["chest_count"], [1, 3])
        self.img[629:647, 312:333] = self.img[629:647, 206:227]
        self.assertNotIn("chest_count", self.read())
        self.img[629:647, 206:227] = 45
        self.assertEqual(self.read()["chest_count"], [1, 3])
        for self.digits in ("2/1", "0/0", "0%", "2/3?"):
            self.assertNotIn("chest_count", self.read())

    def test_teleport_never_interpreted_as_navigation(self):
        self.navigation()
        self.lines[15] = [item("移動魔法陣 初級", (171, 29, 197, 29))]
        self.lines[626] = [item("安全 施塔因之塔第1層", (537, 635, 203, 21))]
        self.assertEqual(self.read(), {"scene": "teleport", "area": "施塔因之塔第1層"})

    def test_dim_chest_requires_full_counter_and_unique_shape(self):
        self.navigation()
        # 模拟实图收齐后变暗的箱体与暗缝，数字仍为白色。
        self.img[629:647, 206:227] = 137
        self.img[636:638, 206:227] = 97
        self.img[638:644, 215:219] = 64
        for digits in ("0/1", "1/1", "3/3"):
            self.fast._match_ocr.side_effect = lambda im, labels, roi, **kw: (
                item(digits, roi) if kw.get("only_rec") else None)
            self.assertEqual(self.read().get("chest_count"), {"1/1": [1, 1], "3/3": [3, 3]}.get(digits))
        # 即使另一个箱子较亮也不应在两处计数中任选其一。
        self.img[629:647, 312:333] = np.where(self.img[629:647, 206:227] > 109, 255, 40)
        self.assertNotIn("chest_count", self.read())

    def test_loading_logo_requires_dark_backdrop_and_no_risk(self):
        self.img[:] = 22
        self.assertEqual(self.read()["scene"], "unknown")
        self.icon("UI_loading_black", (551, 330, 178, 59))
        self.assertEqual(self.read()["scene"], "loading")
        self.fast._match_ocr.return_value = item("复活", (580, 305, 80, 22))
        self.assertEqual(self.read()["scene"], "blocked")
        self.fast._match_ocr.return_value = None
        self.img[380:550, 200:980] = 178
        self.assertEqual(self.read()["scene"], "unknown")

    def test_hand_alone_is_not_a_gate_and_autowalk_is_not_arrival(self):
        self.field()
        self.fast.detect_interaction_hand.return_value = (682.4, 784.7)
        result = self.read()
        self.assertEqual(result["scene"], "field")
        self.assertEqual(result["minimap"], [164.8, 252.8])
        self.assertEqual(result["hand"], [682.4, 784.7])
        self.assertEqual(result["pack_button"], [432.8, 909.7])
        self.assertNotIn("lit_gate", result)
        self.icon("TpCircle3", (558, 398, 44, 37))
        self.icon("TpCircle4", (685, 407, 42, 34))
        self.assertNotIn("lit_gate", self.read())
        self.img[360:395, 570:708] = [220, 238, 80]
        self.assertTrue(self.read()["lit_gate"])
        self.fast.detect_interaction_hand.return_value = None
        self.assertTrue(self.read()["lit_gate"])
        self.icon("AutoNvi_ico", (626, 630, 28, 27))
        self.assertTrue(self.read()["moving"])
        self.assertNotIn("lit_gate", self.read())

    def test_packs_need_sibling_and_contrast(self):
        self.lines[495] = [item("劇情遊戲卡", (576, 513, 82, 19))]
        self.assertEqual(self.read()["scene"], "unknown")
        self.lines[495].append(item("最近", (79, 508, 40, 27)))
        self.assertNotIn("story_selected", self.read())
        self.img[509:531, 80:116] = 231
        self.assertFalse(self.read()["story_selected"])
        self.img[509:531, 80:116] = 93
        self.img[513:532, 576:658] = 230
        self.assertTrue(self.read()["story_selected"])

    def test_home_needs_menu_labels_and_back_button(self):
        self.icon("BackButGe", (127, 23, 21, 33))
        self.assertEqual(self.read()["scene"], "unknown")
        labels = {641: "返回战场", 89: "好友"}
        self.fast._match_ocr = lambda im, pattern, roi, **kw: item(labels[roi[1]], roi) if roi[1] in labels else None
        self.assertEqual(self.read(), {"scene": "home", "back": [107.4, 54.9]})

    def test_travel_requires_exact_title_text_buttons_and_no_cost(self):
        button = item("确认", (714, 438, 45, 25))
        original = [item(text, (500, 295, 50, 30)) for text in
                    ("立即前往", "是否立即前往所选目的地？", "不再显示", "取消")] + [button]
        with patch("map_vision.match_node", return_value=button):
            self.lines[225] = original
            self.assertEqual(travel_dialog(self.fast, self.img), [575.4, 625.7])
            for unsafe in (original[1:], original + [item("100钻石", (505, 250, 44, 20))],
                           [item("生成魔法阵", (550, 190, 55, 22))] + original[1:]):
                self.lines[225] = unsafe
                self.assertIsNone(travel_dialog(self.fast, self.img))

    def test_auto_move_rejects_mixed_prompts_costs_and_low_confidence(self):
        button = item("确认", (714, 438, 45, 25))
        original = [item(text, (500, 295, 50, 30)) for text in
                    ("自动移动", "是否自动移动前往所选目的地？", "不再显示", "取消")] + [button]
        with patch("map_vision.match_node", return_value=button):
            self.lines[225] = original
            self.assertEqual(auto_move_dialog(self.fast, self.img), [575.4, 625.7])
            self.assertIsNone(travel_dialog(self.fast, self.img))
            # 两组合法确认也不能互换标题或正文。
            for unsafe in (original[1:], original + [item("100钻石", (505, 250, 44, 20))],
                           [item("立即前往", original[0].box)] + original[1:],
                           [original[0], item("是否立即前往所选目的地?", original[1].box)] + original[2:],
                           [item("自动移动", original[0].box, .89)] + original[1:]):
                self.lines[225] = unsafe
                self.assertIsNone(auto_move_dialog(self.fast, self.img))
                self.assertIsNone(travel_dialog(self.fast, self.img))

    def test_risk_precedes_real_hud_and_dim_hud_is_ignored(self):
        self.field()
        for risk in ("DEFEAT", "购买", "復活"):
            self.fast._match_ocr.return_value = item(risk, (580, 305, 80, 22))
            self.assertEqual(self.read(), {"scene": "blocked", "reason": risk})
        self.fast._match_ocr.return_value = None
        self.img //= 2
        self.assertEqual(self.read()["scene"], "unknown")
        self.img[:, :62] = 255
        self.assertEqual(self.read()["scene"], "blocked")
        self.img[:] = 35
        self.fast.enabled = False
        self.assertEqual(self.read()["scene"], "blocked")
        self.img[:] = 0
        self.assertEqual(self.read()["scene"], "loading")


@unittest.skipUnless(os.environ.get("BD2_REPLAY_RAW_DIR"), "未提供本地地图截图")
class MapReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 复用只接受内存帧且拒绝设备输入的 Maa 测试控制器。
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        cls.fast = SavedFrameTests.fast

    def frame(self, pattern):
        path = next(Path(os.environ["BD2_REPLAY_RAW_DIR"]).glob(pattern), None)
        if not path:
            self.skipTest(f"缺少对应回放 {pattern}")
        with Image.open(path) as im:
            return np.ascontiguousarray(np.asarray(im.convert("RGB"))[:, :, ::-1])

    def test_tower_map_and_two_in_memory_gate_icons(self):
        frame = self.frame("*09.31.27.834_Collect_S06_5F_WaitArrive.png")
        result = observe(self.fast, frame)
        self.assertEqual(result["area"], "施塔因之塔第6层")
        self.assertEqual(result["chest_count"], [0, 1])
        self.assertIn("back", result)
        self.assertEqual(set(result["exits"]), {"施塔因之塔第7层", "施塔因之塔第5层"})
        self.assertNotIn("gate", result)
        with Image.open(self.fast.image_dir / "Nvi_TpCircleMap.png") as im:
            icon = np.asarray(im.convert("RGB"))[:, :, ::-1]
        mask = icon[:, :, 1] < 249
        for x, y, light in ((202, 141, .65), (386, 380, 1)):
            frame[y:y+40, x:x+40][mask] = (icon * light)[mask]
        result = observe(self.fast, frame)
        self.assertEqual(sorted(result["gates"]), [[173.4, 223.6], [317.2, 555.6]])

    def test_field_and_pack_selector(self):
        early = observe(self.fast, self.frame("*09.40.54.650_Collect_WayPoint_Arrived_TryFix.png"))
        self.assertTrue(early["lit_gate"])
        self.assertNotIn("hand", early)
        field = observe(self.fast, self.frame("*09.32.14.334_Collect_WayPoint_Arrived_TryFix.png"))
        self.assertTrue(field["lit_gate"])
        self.assertIn("hand", field)
        self.assertIn("minimap", field)
        packs = observe(self.fast, self.frame("*09.33.25.397_Collect_PackLocation_PassFieldsAndHub.png"))
        self.assertEqual(packs["scene"], "packs")
        self.assertFalse(packs["story_selected"])
        from map_collection import pack_targets
        covers = pack_targets(self.fast, self.frame("*09.33.25.397_Collect_PackLocation_PassFieldsAndHub.png"))
        self.assertTrue({9, 10, 11, 12, 13, 14, 15}.issubset(covers))
