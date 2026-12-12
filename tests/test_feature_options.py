"""验证 macOS 可选能力的实际行为。不发出网络请求或控制指令。"""
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import main
from config import ActionDecision, CUAConfig
from deepseek_expert import DeepSeekExpertClient
from guardrails import draw_annotated_image


class FeatureOptionsTests(unittest.TestCase):
    def test_disabled_search_allows_vision_only(self):
        client = DeepSeekExpertClient(CUAConfig(enable_web_search=False, deepseek_api_key="test"))
        reply = {"choices": [{"message": {"content": '{"action":"wait","confidence":0.9}'}}]}
        client.session.post = Mock(return_value=Mock(status_code=200, json=lambda: reply))
        self.assertFalse(client.search_guide("test")[0])
        client.session.post.assert_not_called()
        client.consult_expert(Image.new("RGB", (10, 10)), "", auto_search_query="test")
        client.session.post.assert_called_once()
        self.assertNotIn("tools", client.session.post.call_args.kwargs["json"])
        self.assertEqual(client.search_calls, 0)

    def test_puzzle_and_battle_pauses_are_independent(self):
        for scene, other, config in [
            ("puzzle", "battle_prep", CUAConfig(enable_auto_puzzle=False)),
            ("battle_prep", "puzzle", CUAConfig(battle_mode="pause")),
        ]:
            for source in ("fast_path", "local", "deepseek_expert"):
                target = ActionDecision(action="click", source=source, scene=scene, x=410, y=800)
                self.assertEqual(main.enforce_manual_modes(target, config).action, "pause_for_human")
                target.scene = other
                self.assertIs(main.enforce_manual_modes(target, config), target)
                target.action, target.scene = "pause_for_human", scene
                self.assertIs(main.enforce_manual_modes(target, config), target)

    def test_arguments_reach_configuration(self):
        cfg = CUAConfig()
        flags = ["main.py", "--check", "--no-knowledge-base", "--no-guide-learning",
                 "--no-puzzle-thinking", "--no-auto-puzzle", "--no-web-search", "--save-wait-screenshots"]
        with patch("main.CUAConfig.from_env", return_value=cfg), patch("sys.argv", flags), \
                patch("main.run_connectivity_check", return_value=0), patch("main.PlayCoverGameController"):
            self.assertEqual(main.main(), 0)
        self.assertTrue(cfg.enable_expert and cfg.save_fast_wait_screenshots)
        for flag in (cfg.enable_knowledge_base, cfg.enable_guide_learning, cfg.omlx_puzzle_enable_thinking,
                     cfg.enable_auto_puzzle, cfg.enable_web_search):
            self.assertFalse(flag)

    def test_banner_does_not_hide_top_navigation(self):
        frame = Image.new("RGB", (1280, 720), "white")
        decision = ActionDecision(action="click", x=75, y=38)
        annotated = draw_annotated_image(frame, decision, 1)
        self.assertEqual(annotated.getpixel((138, 29)), (255, 255, 255))
        self.assertNotEqual(annotated.getpixel((0, 719)), frame.getpixel((0, 719)))

    def test_custom_expert_search_intent_uses_vision_and_retains_feature_guard(self):
        import io
        import json
        import tempfile
        from contextlib import ExitStack, redirect_stdout
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            cfg = CUAConfig(runs_dir=Path(temp), enable_knowledge_base=False,
                            expert_provider="openai", expert_base_url="https://expert.example.test/v1",
                            expert_model="custom-vl")
            stack.enter_context(patch("main.CUAConfig.from_env", return_value=cfg))
            stack.enter_context(patch("sys.argv", ["main", "--dry-run", "--max-steps", "1",
                                                   "--no-fast-path", "--no-field-chests"]))
            stack.enter_context(patch("main.time.sleep"))
            game = stack.enter_context(patch("main.PlayCoverGameController")).return_value
            game.connect.return_value = (True, "")
            frame = Image.new("RGB", (160, 90))
            game.capture.return_value = (frame, object(), frame.size)
            local = stack.enter_context(patch("main.LocalQwenClient")).return_value
            local.check_health.return_value = (True, "")
            local.decide.return_value = ActionDecision(action="web_search", search_query="线索")
            client = DeepSeekExpertClient(cfg)
            stack.enter_context(patch("main.DeepSeekExpertClient", return_value=client))
            client.check_health = Mock(return_value=(True, ""))
            client.search_guide = Mock()
            reply = {"action": "click", "scene": "quest_map", "thought": "点地图宝箱走近",
                     "confidence": .95, "x": 420, "y": 330}
            client.session.post = Mock(return_value=Mock(status_code=200, json=lambda: {
                "choices": [{"message": {"content": json.dumps(reply)}}]}))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(), 0)
            self.assertFalse(cfg.enable_web_search)
            client.search_guide.assert_not_called()
            client.session.post.assert_called_once()
            self.assertEqual(client.session.post.call_args.args[0], cfg.expert_base_url + "/chat/completions")
            step = json.loads(next(Path(temp).glob("*/trace.jsonl")).read_text())
            self.assertEqual((step["source"], step["action"]), ("guardrail", "wait"))
            game.click_norm.assert_not_called()
