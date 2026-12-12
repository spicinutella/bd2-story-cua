"""收集路线的离线状态回放。所有游戏输入均为 mock。"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import main
from config import CUAConfig
from deepseek_expert import DeepSeekExpertClient
from map_collection import (GUIDE, MapCollector, Route, guide_for, inspect_frame, point, mfabd2_active,
                            valid_counter, area_name)
from vlm_client import LocalQwenClient

FIELD = dict(scene="field", minimap=[165, 250], pack_button=[432, 907])
GATE = [300, 540]
HAND = [683, 785]
GUIDES = json.loads(GUIDE.read_text(encoding="utf-8"))["packs"]


def page(name="卢戈森林深处", obtained=0, **kw):
    return dict(scene="map", area=name, chest_count=[obtained, 3], **kw)


def field(**kw):
    return {**FIELD, **kw}


def current(chests=True):
    r = Route("current", chests, GUIDES, {})
    assert r.next(FIELD).fast_path_rule == "collect_minimap"
    return r


def rule(r, o):
    return r.next(o).fast_path_rule


class CollectionTests(unittest.TestCase):
    def test_hunt_expert_is_explicit_and_keeps_search_disabled(self):
        # 主线开关不会影响寻宝。检查、模拟和实机使用相同的配置入口。
        flags = ["main.py", "--check", "--collect-map", "all", "--hunt-chests"]
        for extra in ([], ["--no-expert"], ["--hunt-expert"]):
            cfg = CUAConfig()
            with (patch("sys.argv", flags + extra), patch("main.CUAConfig.from_env", return_value=cfg),
                  patch("main.run_connectivity_check", return_value=0), patch("main.PlayCoverGameController")):
                self.assertEqual(main.main(), 0)
            self.assertEqual(cfg.enable_expert, extra == ["--hunt-expert"])
            self.assertFalse(cfg.enable_web_search or cfg.enable_guide_learning)
        for bad in (["--hunt-expert"], flags[1:] + ["--hunt-expert", "--no-expert"]):
            with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                main.parse_args(bad)

    def test_required_hunt_expert_failure_stops_before_game_input(self):
        # 即使上次自检成功，接续任务时专家服务离线也不能直接开始操作。
        flags = ["main.py", "--collect-map", "all", "--hunt-chests", "--hunt-expert"]
        with (patch("sys.argv", flags), patch("main.CUAConfig.from_env", return_value=CUAConfig()),
              patch("main.LocalQwenClient.check_health", return_value=(True, "ok")),
              patch("main.DeepSeekExpertClient.check_health", return_value=(False, "offline")),
              patch("main.PlayCoverGameController") as game, redirect_stdout(io.StringIO())):
            self.assertEqual(main.main(), 1)
            game.return_value.connect.assert_not_called()

    def test_expert_only_for_unclear_hunt_frames_and_never_for_blocked_scenes(self):
        fast, primary, expert = Mock(), Mock(), Mock()
        fast.field_chest_action.return_value = None
        route = Route("current", True, GUIDES, {}, hunt_chests=True)
        with patch("map_collection.observe", return_value=field()):
            # 本地已能开图，不询问任何模型。
            inspect_frame(fast, primary, None, None, route, expert=expert)
            primary.inspect_map.assert_not_called()
        route.phase = "search"
        for scene in ("blocked", "shop_or_gacha", "map", "field"):
            primary.inspect_map.return_value = dict(scene=scene, confidence=.95, chest=[400, 480])
            with (patch("map_collection.observe", return_value=field()),
                  patch("map_collection.field_targets", return_value={})):
                obs = inspect_frame(fast, primary, None, None, route, expert=expert)
            self.assertEqual(obs["scene"], "field" if scene == "field" else "blocked")
        # 旧版非寻宝巡查仍禁止使用寻宝专家。
        route.hunt_chests = False
        primary.inspect_map.return_value = {}
        with (patch("map_collection.observe", return_value=field()),
              patch("map_collection.field_targets", return_value={}), patch("map_collection.match_node", return_value=None)):
            inspect_frame(fast, primary, None, None, route, expert=expert)
        expert.inspect_map.assert_not_called()

    def test_missing_chest_review_once_per_unconfirmed_guide_view(self):
        # 到达攻略点时主模型若只报木箱，专家仍应复核。两者都不能直接改写路线。
        route = Route("all", True, GUIDES, {}, hunt_chests=True)
        route.phase, route.physical, route.pack = "survey_walk", "封锁矿山", 2
        row = route.record(route.physical)
        row.update(visited=True, chests=[4, 5], guide_projection={"views": [[225,370], [376,531]]},
                   collected_views=[[376,531]], last_player=[376,531])
        fast, primary, expert = Mock(), Mock(), Mock()
        fast.field_chest_action.return_value = None
        fast._template_frame.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
        primary.inspect_map.return_value = dict(scene="field", confidence=.95, chest=[462,678])
        expert.expert_calls = 0
        def review(*args):
            expert.expert_calls += 1
            return dict(scene="field", confidence=.95, walk=[300,400], chest=[330,480])
        expert.inspect_map.side_effect = review
        with (patch("map_collection.observe", return_value=field()),
              patch("map_collection.field_targets", return_value={})):
            for location in ([376,531], [275,380], [225,370]):
                row["last_player"] = location
                obs = inspect_frame(fast, primary, None, None, route, expert=expert)
                self.assertNotIn("walk", obs)
                self.assertNotIn("chest", obs)
            self.assertTrue(obs["expert"])
            inspect_frame(fast, primary, None, None, route, expert=expert)
        primary.inspect_map.assert_called_once()
        expert.inspect_map.assert_called_once()
        self.assertEqual(row["reviewed_views"], [[225,370]])
        self.assertEqual((row["chests"], row["count_increases"]), ([4,5], 0))

    def test_expert_review_must_pass_live_recapture_and_target_checks(self):
        # 只在临时目录写回放，模拟服务和两次本地识别，不发送游戏截图或点击。
        image = Image.new("RGB", (220, 118))
        fast, primary = Mock(), Mock()
        # 为专家提出的位置提供真实尺寸的亮边证据，空白画面不能触发寻宝点击。
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[306:389, 460:464] = frame[306:389, 565:569] = 220
        frame[302:306, 460:569] = frame[389:393, 460:569] = 220
        fast._template_frame.return_value = frame
        fast.field_chest_action.return_value = None
        primary.inspect_map.return_value = dict(scene="field", confidence=.45, chest=[440, 510])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = CUAConfig(mfabd2_root=Path(tmp), deepseek_api_key="mock", enable_expert=True, dry_run=False)
            for changed, review in ((False, dict(scene="field", confidence=.98, chest=[401, 482], hand=HAND)),
                                    (True, dict(scene="field", confidence=.98, chest=[401, 482])),
                                    (False, dict(scene="map", confidence=.99, area="卢戈森林")),
                                    (False, dict(scene="field", confidence=.58, chest=[401, 482])),
                                    (False, dict(scene="field", confidence=.99, action="click", x=830, y=190))):
                collector = MapCollector(cfg, "current", Path(tmp), hunt_chests=True)
                collector.route.phase = "search"
                collector.route.physical = "卢戈森林"
                expert = DeepSeekExpertClient(cfg)
                reply = {"choices": [{"message": {"content": json.dumps(review)}}]}
                expert.session.post = Mock(return_value=Mock(status_code=200, json=lambda: reply))
                timings = {}
                with (patch("map_collection.observe", side_effect=[field(), field(hand=HAND) if changed else field()]),
                      patch("map_collection.field_targets", return_value={})):
                    result = collector.decide(fast, primary, image, None, expert=expert, timings=timings,
                                              recapture=lambda: (image, None, image.size))
                self.assertEqual(expert.expert_calls, 1)
                # 报告记录实际调用，即便模型建议被本地复核拦下。
                report = json.loads(collector.path.read_text(encoding="utf-8"))
                self.assertTrue(report["hunt_expert"])
                self.assertEqual(report["expert_calls"], 1)
                self.assertTrue({"local_vlm_sec", "expert_sec"} <= timings.keys())
                if changed or review.get("confidence") != .98:
                    self.assertNotEqual(result.action, "click")
                else:
                    self.assertEqual((result.fast_path_rule, result.source, result.x, result.y),
                                     ("collect_chest", "deepseek_expert", 401, 482))

    def test_index(self):
        self.assertEqual([p["id"] for p in GUIDES], list(range(1, 21)))
        areas = [a for p in GUIDES for a in p["areas"]]
        self.assertEqual((len(areas), sum(a["chests"] for a in areas)), (55, 148))
        for p in GUIDES:
            for a in p["areas"]:
                for name in [a["name"], *a.get("aliases", [])]:
                    self.assertEqual(guide_for(GUIDES, p["id"], area_name(name))[1], a)
        self.assertFalse(guide_for(GUIDES, None, "无名森林")[1])
        self.assertEqual(guide_for(GUIDES, None, "卢戈森林深处")[1]["chests"], 3)
        self.assertEqual(area_name("战斗Ⅱ 施塔因之塔第6层 出现暗属性怪物"), "施塔因之塔第6层")
        # 同一矿山的 OCR 偶尔把战斗编号读成希腊字母，不得分成两个账目。
        for title in ("Ι封锁矿山", "战斗 Ι 封锁矿山", "Ⅰ 封锁矿山"):
            self.assertEqual(area_name(title), "封锁矿山")

    def test_bounds(self):
        for bad in ([True, 240], [float("inf"), 512], [781, 175], ["50", 90], [140, 247], [684, 780]):
            self.assertIsNone(point(bad, "chest"))
        for pair in ([True, 1], [0, 0], [-1, 1], [5, 1], "0/3", [1, None]):
            self.assertFalse(valid_counter(pair))

    def test_only_confirm_lit_gate_on_matching_area(self):
        r = current(False)
        self.assertEqual(rule(r, page(gate=GATE)), "collect_gate")
        self.assertEqual(rule(r, field(moving=True)), "auto_moving")
        self.assertEqual(r.next(field(hand=HAND)).action, "wait")
        self.assertEqual(rule(r, field(dark_gate=True, hand=HAND)), "collect_hand")
        self.assertEqual(r.next(field(dark_gate=True, hand=HAND)).action, "wait")
        self.assertEqual(rule(r, field(lit_gate=True)), "collect_minimap")
        self.assertEqual(r.record(r.area)["gate"], "unverified")
        self.assertEqual(rule(r, page(gate=GATE)), "collect_end")
        self.assertEqual(r.record(r.area)["gate"], "lit_on_site")
        r = current()
        r.next(page(gate=GATE))
        r.next(field(lit_gate=True))
        self.assertEqual(r.next(page("其他地区")).action, "pause_for_human")
        self.assertTrue(all(row["gate"] == "unverified" for row in r.records.values()))

    def test_multiple_gates_and_overlap_menu(self):
        r = current(False)
        p = page(gates=[GATE, [390, 455]])
        r.next(p)
        self.assertEqual(rule(r, page(gate_menu=[344, 565])), "collect_gate_menu")
        r.next(field(lit_gate=True))
        self.assertEqual(r.next(p).x, 390)
        r.next(field(lit_gate=True))
        self.assertEqual(rule(r, p), "collect_end")
        self.assertEqual(len(r.record(r.area)["lit_icons"]), 2)

    def test_overlap_uses_same_zone_list_only_and_never_repeated_clicks(self):
        p = dict(scene="map", area="亚拉里克城", safe_zone=True, back=[107, 56], gate=GATE)
        menu = dict(p, gate_menu=[375, 290], board_menu=[389, 427])
        r = current()
        self.assertEqual(rule(r, p), "collect_gate")
        self.assertEqual(rule(r, menu), "collect_gate_menu")
        self.assertEqual(rule(r, menu), "collect_back")
        self.assertEqual(rule(r, field(waypoint=[250, 120])), "collect_waypoint")
        self.assertEqual(rule(r, dict(scene="list", board=[260, 320])), "collect_board")
        self.assertEqual(rule(r, field(moving=True)), "auto_moving")
        self.assertEqual(rule(r, field(lit_gate=True)), "collect_minimap")
        self.assertEqual(rule(r, p), "collect_end")
        self.assertEqual(r.record(r.area)["gate"], "lit_on_site")
        r = Route("current", True, GUIDES, {})
        self.assertEqual(rule(r, menu), "collect_back")
        r.next(FIELD)
        self.assertEqual(rule(r, p), "collect_back")
        self.assertEqual(r.phase, "waypoint")
        self.assertEqual(r.next(field()).action, "pause_for_human")
        r = current()
        r.next(p)
        r.next(menu)
        self.assertEqual(r.next(dict(menu, area="其他区域")).action, "pause_for_human")

    def test_mfabd2_only_imports_native_recognition_and_safe_timings(self):
        from mfabd2_navigation import navigation
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Path(tmp) / "pipeline"
            pipeline.mkdir()
            nodes = {"Collect_TeleporCircle_OnFoot_TPIco": {
                "recognition": "TemplateMatch", "template": ["Map.png"], "roi": [210, 90, 401, 472],
                "action": "Click", "target": [900, 600], "next": ["ShouldNotRun"]},
                "Collect_TeleporCircle_OnFoot_TPIco_Click": {"post_delay": 2000},
                "Collect_TeleporCircle_OnFoot_ToNavMap": {"post_delay": 999999},
                "Rec_NavMap_Lift": {"recognition": "Custom", "custom_recognition": "Unknown"}}
            (pipeline / "Collect_TeleportRecall.json").write_text(json.dumps(nodes))
            native, delays = navigation(Path(tmp) / "image")
            self.assertEqual(delays, {"collect_gate": 2})
            if not native:
                self.skipTest("缺少 MaaFramework 原生节点解析接口")
            self.assertEqual(set(native), {"gate"})
            self.assertEqual(list(native["gate"].param.roi), [210, 90, 401, 472])
            self.assertFalse(hasattr(native["gate"], "action"))
            self.assertFalse(hasattr(native["gate"], "next"))

    def test_big_minimap_needs_full_label_and_neighboring_rows(self):
        from map_collection import local_board
        from types import SimpleNamespace
        fast = Mock()
        native = SimpleNamespace(param=SimpleNamespace(roi=[247, 59, 201, 440], expected=["探索告示板"]))
        def row(label):
            return SimpleNamespace(text=label, score=.99, box=(387, 275, 96, 23))
        with patch("map_collection.navigation", return_value=({"board": native}, {})):
            labels = [row("旅馆"), row("商店"), row("狩猎场")]
            fast._ocr_lines.return_value = labels + [row("探索告")]
            self.assertIsNone(local_board(fast, None, [129, 190]))
            fast._ocr_lines.assert_called_with(None, (247, 59, 201, 440))
            fast._ocr_lines.return_value = [row("探索告示板")]
            self.assertIsNone(local_board(fast, None, [165, 250]))
            fast._ocr_lines.return_value = labels + [row("探索告示板")]
            self.assertEqual(local_board(fast, None, [165, 250]), [339.8, 397.9])
            fast._ocr_lines.assert_called_with(None, (247, 59, 301, 440))

    def test_resume_at_open_waypoint_list_checks_on_site_before_credit(self):
        r = Route("current", True, GUIDES, {})
        self.assertEqual(rule(r, dict(scene="list", board=[340, 398])), "collect_board")
        self.assertEqual(rule(r, field(circle=[310, 370], hand=HAND)), "collect_circle")
        self.assertEqual(rule(r, field(lit_gate=True)), "collect_minimap")
        self.assertFalse(r.records)
        self.assertEqual(rule(r, dict(scene="map", area="亚拉里克城", safe_zone=True)), "collect_end")
        self.assertEqual(r.record(r.area)["gate"], "lit_on_site")

    def test_board_landing_reopens_map_and_relocates_gate_only_once(self):
        p = dict(scene="map", area="亚拉里克城", safe_zone=True, back=[107, 56], gate=[307, 282])
        menu = dict(p, gate_menu=[375, 290], board_menu=[389, 427])
        r = current()
        for frame, expected in (
            (p, "collect_gate"), (menu, "collect_gate_menu"), (menu, "collect_back"),
            (field(waypoint=[250, 120]), "collect_waypoint"),
            (dict(scene="list", board=[340, 398]), "collect_board"),
            (dict(scene="travel", confirm=[576, 626]), "collect_travel"),
            (field(moving=True), "auto_moving"),
            (field(hand=HAND, dark_gate=True), "collect_minimap"),
        ):
            self.assertEqual(rule(r, frame), expected)
        self.assertEqual(r.record(r.area)["gate"], "unverified")
        self.assertEqual(r.next(dict(p, gate=[311, 283])).x, 311)
        self.assertEqual(rule(r, menu), "collect_gate_menu")
        self.assertEqual(r.next(menu).action, "pause_for_human")
        self.assertEqual(r.record(r.area)["gate"], "unverified")

    def test_resumed_board_route_never_reselects_board_or_other_area_menu(self):
        r = Route("current", True, GUIDES, {})
        p = dict(scene="map", area="亚拉里克城", safe_zone=True, back=[107, 56], gate=GATE)
        self.assertEqual(rule(r, dict(scene="list", board=[340, 398])), "collect_board")
        self.assertEqual(rule(r, field()), "collect_minimap")
        self.assertEqual(rule(r, p), "collect_gate")
        self.assertTrue(r.record(r.area)["board_attempt"])
        other = dict(p, area="亚拉里克遗迹", gate_menu=[375, 290], board_menu=[389, 427])
        self.assertEqual(r.next(other).action, "pause_for_human")

    def test_travel_never_approved_on_startup_repeat_or_after_other_screens(self):
        r = Route("current", True, GUIDES, {})
        prompt = dict(scene="travel", confirm=[576, 626])
        self.assertEqual(r.next(prompt).action, "pause_for_human")
        r.next(dict(scene="list", board=[340, 398]))
        self.assertEqual(rule(r, prompt), "collect_travel")
        self.assertEqual(r.next(prompt).action, "pause_for_human")
        r = current()
        r.next(page(gate=GATE))
        r.next(dict(scene="loading"))
        self.assertEqual(r.next(prompt).action, "pause_for_human")
        r = current()
        r.next(page(gate=GATE))
        self.assertEqual(r.next(dict(scene="travel", confirm=[531, 529])).action, "pause_for_human")

    def test_chest_interruption_returns_to_gate(self):
        r = current()
        r.next(page(gate=GATE))
        self.assertEqual(rule(r, field(chest=[548, 452], moving=True)), "collect_chest")
        self.assertEqual(rule(r, field(chest=[520, 508], moving=True)), "auto_moving")
        self.assertEqual(rule(r, field(chest=[520, 508], hand=HAND, near_chest=True)), "collect_hand")
        self.assertEqual(rule(r, FIELD), "collect_minimap")
        self.assertEqual(rule(r, page(obtained=1, gate=GATE)), "collect_gate")
        self.assertEqual(r.record(r.area)["count_increases"], 1)

    def test_no_chest_without_nearby_confirmation_or_with_npc_hand(self):
        r = current()
        r.next(page())
        r.next(field(chest=[548, 452]))
        for frame in (field(hand=HAND), field(chest=[523, 500], near_chest=True, hand=HAND, lit_gate=True),
                      field(chest=[706, 161], near_chest=True, hand=HAND)):
            self.assertNotEqual(r.next(frame).action, "click")

    def test_no_loop_when_counter_does_not_change(self):
        r = current()
        r.next(page())
        for i in range(2):
            self.assertEqual(rule(r, field(chest=[548, 452])), "collect_chest")
            self.assertEqual(rule(r, field(chest=[520, 508], hand=HAND, near_chest=True)), "collect_hand")
            r.next(FIELD)
            d = r.next(page())
        self.assertEqual(d.action, "pause_for_human")
        self.assertEqual(r.record(r.area)["count_increases"], 0)

    def test_guided_walk_and_limits(self):
        r = current()
        self.assertEqual(rule(r, page()), "collect_back")
        self.assertIn("北侧", r.walk_hint())
        for i in range(8):
            self.assertEqual(rule(r, field(walk=[350 + 14*i, 600])), "collect_walk")
        self.assertEqual(rule(r, field(walk=[350, 600])), "collect_minimap")
        self.assertEqual(rule(r, page()), "collect_end")
        r = current(False)
        self.assertEqual(rule(r, page()), "collect_end")
        r = current()
        self.assertEqual(rule(r, page(obtained=3)), "collect_end")

    def test_filtered_pack_selection_and_page_boundaries(self):
        r = Route("all", False, GUIDES, {})
        self.assertEqual(rule(r, FIELD), "collect_pack_button")
        selector = dict(scene="packs", story_tab=[460, 718], targets={3: [115, 833], 1: [230, 833]})
        self.assertEqual(rule(r, selector), "collect_story_tab")
        selector["story_selected"] = True
        self.assertEqual(r.next(selector).x, 230)
        self.assertEqual(rule(r, FIELD), "collect_minimap")
        self.assertEqual(rule(r, page("村庄", right=[516, 483])), "collect_right")
        self.assertEqual(rule(r, page("卢戈森林", left=[145, 485])), "collect_left")
        self.assertEqual(rule(r, page("村庄", right=[516, 483])), "collect_back")
        self.assertEqual(r.scanned, {1})
        self.assertEqual(rule(r, FIELD), "collect_pack_button")
        self.assertEqual(r.next(selector).x, 115)

    def test_current_never_changes_area_or_pack(self):
        r = current()
        self.assertEqual(rule(r, page(obtained=3, exits={"卢戈森林": [285, 420]}, right=[512, 483])), "collect_end")
        for scene in ("packs", "blocked", "teleport", "shop_or_gacha", "battle_result", "unknown"):
            self.assertEqual(current().next(dict(scene=scene, hand=HAND, chest=GATE)).action, "pause_for_human")

    def test_relocalize_when_starting_in_a_map_preview(self):
        r = Route("current", True, GUIDES, {})
        self.assertEqual(r.next(page(gate=GATE)).action, "pause_for_human")
        self.assertEqual(rule(r, page(gate=GATE, back=[107, 56])), "collect_back")
        self.assertFalse(r.records)
        self.assertEqual(rule(r, FIELD), "collect_minimap")
        self.assertEqual(rule(r, page("卢戈森林", 3)), "collect_end")
        self.assertEqual(r.physical, "卢戈森林")

    def test_missing_count_allows_a_visual_check_but_not_a_blind_walk(self):
        r = current()
        unknown_area = dict(scene="map", area="新区域")
        self.assertEqual(rule(r, unknown_area), "collect_back")
        self.assertEqual(rule(r, field(walk=[520, 525])), "collect_minimap")
        self.assertEqual(rule(r, unknown_area), "collect_end")
        r = current()
        r.next(unknown_area)
        self.assertEqual(rule(r, field(chest=[507, 551])), "collect_chest")

    def test_automatic_chest_pickup_does_not_use_nearby_quest_hand(self):
        r = current()
        r.next(page())
        r.next(field(chest=[392, 615]))
        self.assertEqual(r.next(dict(scene="unknown")).action, "wait")
        self.assertEqual(rule(r, field(model=True, hand=HAND)), "collect_minimap")
        r.next(page(obtained=1))
        self.assertEqual(r.record(r.area)["count_increases"], 1)
        self.assertEqual(rule(r, field(chest=[459, 554])), "collect_chest")
        reward = dict(scene="chest_reward", reward=[900, 800])
        self.assertEqual(rule(r, reward), "collect_reward")
        self.assertEqual(rule(r, field()), "collect_minimap")
        self.assertEqual(rule(r, page(obtained=3)), "collect_end")
        self.assertEqual(current().next(reward).action, "pause_for_human")

    def test_new_task_during_recognition_cancels_click(self):
        from datetime import datetime
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "logs").mkdir()
            log = root / "logs" / datetime.now().strftime("log-%Y%m%d.log")
            log.write_text(">>> 任务 启动任务开始（异步）。")
            self.assertTrue(mfabd2_active(root))
            with log.open("a") as fp:
                fp.write(">>> 任务 启动任务完成（异步）。")
            self.assertFalse(mfabd2_active(root))
            collector = MapCollector(CUAConfig(mfabd2_root=root, dry_run=False), "current", root)
            with (patch("map_collection.mfabd2_active", side_effect=[False, True]),
                  patch("map_collection.inspect_frame", return_value=FIELD)):
                result = collector.decide(None, None, None, None)
            self.assertEqual(result.action, "pause_for_human")
            self.assertIn("MFABD2", result.thought)

    def test_moving_during_model_call_invalidates_coordinates(self):
        with tempfile.TemporaryDirectory() as d:
            collector = MapCollector(CUAConfig(mfabd2_root=Path(d), dry_run=False), "current", Path(d))
            with (patch("map_collection.inspect_frame", return_value=field(model=True)),
                  patch("map_collection.observe", return_value=field(moving=True))):
                im = Image.new("RGB", (200, 120))
                result = collector.decide(None, None, im, None, recapture=lambda: (im, None, im.size))
            self.assertEqual(result.action, "pause_for_human")
            self.assertFalse(collector.route.opened_map)

    def test_single_chapter_exit_not_just_page_preview(self):
        r = Route("all", True, GUIDES, {})
        r.phase, r.pack = "audit", 6
        r.next(FIELD)
        self.assertEqual(rule(r, page("施塔因之塔第6层", 3, exits={"施塔因之塔第7层": [290, 412]})), "collect_gate")
        self.assertEqual(r.physical, "施塔因之塔第6层")
        r.next(field(moving=True))
        r.next(FIELD)
        r.next(FIELD)
        r.next(page("施塔因之塔第7层"))
        self.assertEqual(r.physical, "施塔因之塔第7层")

    def test_untrusted_model_cannot_supply_hand_or_trigger_story(self):
        fast, model = Mock(), Mock()
        fast.field_chest_action.return_value = None
        r = current()
        r.next(page())
        model.inspect_map.return_value = dict(scene="field", confidence=.95, hand=HAND, action="click",
                                              x=830, y=190, walk=[830, 190], dark_gate=True)
        with patch("map_collection.observe", return_value=field()):
            o = inspect_frame(fast, model, None, None, r)
            self.assertNotIn("hand", o)
            self.assertEqual(rule(r, o), "collect_minimap")
        for scene in ("blocked", "shop_or_gacha", "map"):
            model.inspect_map.return_value = dict(scene=scene, confidence=.99)
            r.phase = "search"
            with patch("map_collection.observe", return_value=field()):
                self.assertEqual(inspect_frame(fast, model, None, None, r)["scene"], "blocked")

    def test_model_uses_map_instructions_only(self):
        q = LocalQwenClient(CUAConfig())
        ok = Mock(status_code=200)
        ok.json.return_value = {"choices": [{"message": {"content": '{"scene":"field"}'}}]}
        q.session.post = Mock(side_effect=[Mock(status_code=422), ok])
        self.assertEqual(q.inspect_map(Image.new("RGB", (20, 20)), "宝箱方向")["scene"], "field")
        payload = q.session.post.call_args.kwargs["json"]
        self.assertNotIn("chat_template_kwargs", payload)
        self.assertNotIn("点主线", payload["messages"][0]["content"])

    def test_dry_run_is_three_independent_previews(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = CUAConfig(runs_dir=Path(td), mfabd2_root=Path(td))
            with (patch("main.CUAConfig.from_env", return_value=cfg),
                  patch("sys.argv", ["main", "--collect-map", "current", "--dry-run", "--max-steps", "3"]),
                  patch("main.time.sleep"), patch("main.PlayCoverGameController") as ctrl,
                  patch("main.LocalQwenClient") as local, patch("main.DeepSeekExpertClient") as expert,
                  patch("main.LocalOCRFastPath") as fast, patch("map_collection.observe", side_effect=lambda *_:field()),
                  redirect_stdout(io.StringIO())):
                ctrl.return_value.connect.return_value = (True, "")
                ctrl.return_value.capture.return_value = (Image.new("RGB", (200, 120)), np.zeros((120, 200, 3)), (200, 120))
                local.return_value.check_health.return_value = (True, "")
                self.assertEqual(main.main(), 0)
                ctrl.return_value.click_norm.assert_not_called()
                fast.return_value.check.assert_not_called()
                local.return_value.decide.assert_not_called()
                expert.return_value.check_health.assert_not_called()
                self.assertFalse(cfg.enable_quick_explore)
                self.assertFalse(cfg.enable_auto_puzzle)
                log = next(Path(td).glob("*/trace.jsonl"))
                rows = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertEqual([r["fast_path_rule"] for r in rows], ["collect_minimap"] * 3)
                self.assertTrue(json.loads((log.parent / "collection.json").read_text())["dry_run"])

    def test_takeover_clears_pending_location_and_does_not_lose_records(self):
        with tempfile.TemporaryDirectory() as d:
            collector = MapCollector(CUAConfig(mfabd2_root=Path(d)), "all", Path(d))
            r = collector.route
            r.pack, r.phase = 1, "audit"
            r.next(FIELD)
            r.next(page(gate=GATE))
            collector.reset_after_takeover()
            self.assertEqual(collector.route.phase, "choose")
            self.assertEqual(collector.route.destination, "")
            self.assertTrue(collector.route.records)
