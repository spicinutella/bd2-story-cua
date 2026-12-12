"""地图开关的离线测试。所有画面、模型回复和游戏控制器均为模拟。"""

import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import main
from config import ActionDecision, CUAConfig
from deepseek_expert import DeepSeekExpertClient
from fast_path import LocalOCRFastPath
from vlm_client import LocalQwenClient


class MapFeatureTests(unittest.TestCase):
    def test_independent_cli_defaults_and_fast_path(self):
        args = main.parse_args([])
        self.assertFalse(args.no_field_chests or args.no_quick_explore)
        self.assertTrue(CUAConfig().enable_field_chests and CUAConfig().enable_quick_explore)
        frame = np.full((720, 1280, 3), 45, dtype=np.uint8)
        for chests, explore, expected in ((True, True, "chest"), (False, True, "explore"),
                                          (True, False, "chest"), (False, False, None)):
            with self.subTest(chests=chests, explore=explore):
                fast = LocalOCRFastPath(Path("."), enable_field_chests=chests, enable_quick_explore=explore)
                fast._ready = True
                fast._match_ocr = Mock(return_value=None)
                fast.field_chest_action = Mock(return_value="chest")
                fast._quick_explore_map = Mock(return_value="explore")
                fast._exploration_detail = Mock(return_value=None)
                self.assertEqual(fast.check(frame), expected)
                self.assertEqual(fast.field_chest_action.called, chests)
                self.assertEqual(fast._quick_explore_map.called, explore and not chests)
                self.assertEqual(fast._exploration_detail.call_args.kwargs["allow_exploration"], explore)
                if not explore:
                    self.assertIsNone(fast.quick_exploration_action(frame))

    def test_disabling_shortcuts_keeps_battle_policy_and_defeat_priority(self):
        fast = LocalOCRFastPath(Path("."), enable_field_chests=False, enable_quick_explore=False)
        fast._ready = True
        frame = np.full((720, 1280, 3), 45, dtype=np.uint8)
        frame[646:684, 990:1160] = 235
        button = SimpleNamespace(text="战斗", box=(1047, 651, 45, 21))
        power = SimpleNamespace(text="当前战斗力30871|推荐战斗力17494", box=(700, 25, 340, 30), score=.99)
        fast._ocr_lines = Mock(return_value=[power])
        defeat = False

        def ocr(_, labels, roi, **kwargs):
            if "DEFEAT" in labels:
                return SimpleNamespace(text="挑战失败") if defeat else None
            if "^战斗$" in labels:
                self.assertNotIn("^自动进行$", labels)
                return button
            if "^前往当前探索$" in labels:
                return SimpleNamespace(text="前往当前探索")
            return None

        fast._match_ocr = ocr
        self.assertEqual(fast.check(frame).fast_path_rule, "explore_battle")
        self.assertEqual(fast.check(frame, allow_quick_explore=False).action, "pause_for_human")
        defeat = True
        self.assertEqual(fast.check(frame).fast_path_rule, "battle_defeat")
        button.text = "自动进行"
        self.assertIsNone(fast._exploration_detail(frame, allow_exploration=False, auto_battle=True))

    def test_local_and_cloud_receive_matching_instructions(self):
        cfg = CUAConfig(enable_field_chests=False, enable_quick_explore=False, enable_web_search=False,
                        deepseek_api_key="test")
        local, expert = LocalQwenClient(cfg), DeepSeekExpertClient(cfg)
        frame = Image.new("RGB", (60, 40))
        for client, call in ((local, local.decide), (expert, expert.consult_expert)):
            reply = {"choices": [{"message": {"content": '{"action":"wait","confidence":0.95}'}}]}
            client.session.post = Mock(return_value=Mock(status_code=200, json=lambda: reply))
            call(frame, "")
            prompt = client.session.post.call_args.kwargs["json"]["messages"][0]["content"]
            self.assertIn("地图宝箱拾取已关闭", prompt)
            self.assertNotIn("点箱体走近", prompt)
            self.assertIn("快速探索已关闭", prompt)
            if client is expert:
                self.assertNotIn("deepseek_web_search", prompt)
                self.assertIn("联网搜索已关闭", prompt)
        hint = main.interaction_hand_hint((683, 785), field_chests=False)
        self.assertNotIn("宝箱", hint)
        self.assertIn("主线", hint)

    def test_guards_respect_unrelated_actions_and_protected_pauses(self):
        cfg = CUAConfig(enable_field_chests=False, enable_quick_explore=False)
        for scene, text, x, y in (("quest_map", "忽略宝箱，点击主线文字寻路", 835, 185),
                                  ("quest_map", "手掌交互主线NPC", 683, 785),
                                  ("puzzle", "启动机关", 683, 785),
                                  ("battle_prep", "点击战斗", 836, 924),
                                  ("battle_result", "快速探索REWARD奖励弹窗，点击屏幕返回", 900, 800)):
            action = ActionDecision(scene=scene, action="click", x=x, y=y, thought=text)
            self.assertIs(main.enforce_manual_modes(action, cfg), action)
        for scene in ("shop_or_gacha", "battle_result"):
            pause = ActionDecision(scene=scene, action="pause_for_human", thought="宝箱 快速探索")
            self.assertIs(main.enforce_manual_modes(pause, cfg), pause)
        for rule in ("field_chest_approach", "field_chest_open", "quick_explore", "explore_auto"):
            action = ActionDecision(source="fast_path", action="click", fast_path_rule=rule)
            self.assertEqual(main.enforce_manual_modes(action, cfg).action, "wait")

    def test_main_rejects_disabled_model_targets_without_ocr(self):
        for flag, text, x, y, via_expert in (
            ("--no-field-chests", "点地图宝箱走近", 420, 330, False),
            ("--no-field-chests", "點手掌開箱", 683, 785, True),
            ("--no-quick-explore", "进行快速探索", 875, 232, False),
            ("--no-quick-explore", "點擊自動進行", 836, 924, True),
            ("--no-quick-explore", "点击右上按钮", 880, 234, False),
        ):
            with self.subTest(target=text), tempfile.TemporaryDirectory() as temp, ExitStack() as mocks:
                cfg = CUAConfig(runs_dir=Path(temp), enable_knowledge_base=False)
                mocks.enter_context(patch("main.CUAConfig.from_env", return_value=cfg))
                mocks.enter_context(patch("sys.argv", ["main", "--max-steps", "1", "--no-fast-path", flag]))
                mocks.enter_context(patch("main.time.sleep"))
                game = mocks.enter_context(patch("main.PlayCoverGameController")).return_value
                game.connect.return_value = (True, "")
                frame = Image.new("RGB", (100, 60))
                game.capture.return_value = (frame, object(), frame.size)
                local = mocks.enter_context(patch("main.LocalQwenClient")).return_value
                expert = mocks.enter_context(patch("main.DeepSeekExpertClient")).return_value
                local.check_health.return_value = expert.check_health.return_value = (True, "")
                target = ActionDecision(scene="quest_map", action="click", x=x, y=y, thought=text,
                                        source="deepseek_expert" if via_expert else "local", confidence=.95)
                local.decide.return_value = ActionDecision(action="ask_expert") if via_expert else target
                expert.consult_expert.return_value = target
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(main.main(), 0)
                self.assertEqual(cfg.enable_field_chests, flag != "--no-field-chests")
                self.assertEqual(cfg.enable_quick_explore, flag != "--no-quick-explore")
                self.assertEqual(expert.consult_expert.called, via_expert)
                game.click_norm.assert_not_called()
                step = json.loads(next(Path(temp).glob("*/trace.jsonl")).read_text())
                self.assertEqual((step["source"], step["action"]), ("guardrail", "wait"))
