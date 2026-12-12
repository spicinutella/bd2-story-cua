"""离线验证视觉专家的独立连接、功能边界和安全回退。"""

import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from PIL import Image

from config import ActionDecision, CUAConfig
from deepseek_expert import DeepSeekExpertClient


class VisionExpertTests(unittest.TestCase):
    frame = Image.new("RGB", (64, 36))
    base = "https://vision.example.test/proxy/v1"
    click = '{"scene":"quest_map","action":"click","confidence":0.91,"x":830,"y":185}'

    def client(self, **changes):
        defaults = dict(expert_provider="openai", expert_base_url=self.base, expert_model="vision",
                        expert_api_key="expert-only", deepseek_api_key="deepseek-only",
                        omlx_api_key="primary-only")
        client = DeepSeekExpertClient(CUAConfig(**{**defaults, **changes}))
        client.session.get = Mock()
        client.session.post = Mock(return_value=self.reply(self.click))
        return client

    @staticmethod
    def reply(content):
        return Mock(status_code=200, json=lambda: {"choices": [{"message": {"content": content}}]})

    def test_independent_environment_and_no_secret_repr(self):
        env = dict(OMLX_API_KEY="primary-only", DEEPSEEK_API_KEY="deepseek-only",
                   EXPERT_PROVIDER="OpenAI", EXPERT_BASE_URL=self.base + "/",
                   EXPERT_MODEL="vision", EXPERT_API_KEY="expert-only")
        with patch.dict(os.environ, env, clear=True), patch("config.load_dotenv_file"):
            cfg = CUAConfig.from_env(Path("unused"))
        self.assertEqual((cfg.expert_provider, cfg.expert_base_url, cfg.expert_model, cfg.expert_api_key),
                         ("openai", self.base, "vision", "expert-only"))
        self.assertNotIn("-only", repr(cfg))

    def test_custom_vision_ignores_deepseek_search_even_when_enabled(self):
        client = self.client(expert_base_url=self.base + "/chat/completions/", enable_web_search=True)
        self.assertFalse(client.search_guide("查攻略")[0])
        local = ActionDecision(thought="未找到目标", action="ask_expert")
        result = client.consult_expert(self.frame, "上一步", local, auto_search_query="攻略")
        self.assertEqual((result.action, result.x, result.source), ("click", 830, "deepseek_expert"))
        self.assertEqual((client.search_calls, client.expert_calls), (0, 1))
        client.session.post.assert_called_once()
        args, kw = client.session.post.call_args
        self.assertEqual(args[0], self.base + "/chat/completions")
        self.assertEqual(kw["headers"]["Authorization"], "Bearer expert-only")
        self.assertFalse(kw["allow_redirects"])
        payload = kw["json"]
        self.assertEqual(set(payload), {"model", "messages"})
        self.assertEqual(payload["model"], "vision")
        self.assertNotIn("deepseek", str(payload).lower())
        self.assertNotIn("-only", str(payload))
        self.assertIn("联网搜索已关闭", payload["messages"][0]["content"])
        text, image = payload["messages"][1]["content"]
        self.assertIn("上一步", text["text"])
        self.assertIn("未找到目标", text["text"])
        self.assertTrue(image["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_keyless_custom_endpoint_and_proxy_policy(self):
        for address, use_proxy in [("http://127.0.0.1:1109", False), ("http://[::1]:8080", False),
                                   ("http://localhost:1234", False), ("https://api.example.test", True)]:
            with self.subTest(address=address):
                client = self.client(expert_base_url=address, expert_api_key="")
                self.assertEqual(client.session.trust_env, use_proxy)
                client.consult_expert(self.frame, "")
                args, kw = client.session.post.call_args
                self.assertEqual(args[0], address + "/v1/chat/completions")
                self.assertNotIn("Authorization", kw["headers"])

    def test_invalid_provider_or_configuration_never_contacts_another_service(self):
        for bad in [dict(expert_provider="unknown"), dict(expert_model=""), dict(expert_api_key="a\nb"),
                    dict(enable_expert=False)] + [dict(expert_base_url=address) for address in (
                        "", "http://example.test", "http://localhost.example.test",
                        "https://user:pass@host", "https://host/v1?key=secret", "https://host:0",
                        "https://host:99999", "https://[bad", "https://host#fragment")]:
            with self.subTest(config=bad):
                client = self.client(**bad)
                self.assertFalse(client.check_health()[0])
                self.assertEqual(client.consult_expert(self.frame, "").action, "pause_for_human")
                client.session.get.assert_not_called()
                client.session.post.assert_not_called()

    def test_models_endpoint_does_not_submit_images_or_leak_error_details(self):
        for status, model, success in [(200, "vision", True), (200, "another", False),
                                       (404, None, True), (405, None, True), (307, None, False),
                                       (401, None, False), (429, None, False)]:
            with self.subTest(status=status, model=model):
                client = self.client(expert_base_url=self.base + "/models")
                client.session.get.return_value = Mock(status_code=status, json=lambda: {"data": [{"id": model}]})
                ok, message = client.check_health()
                self.assertEqual(ok, success)
                self.assertNotIn("expert-only", message)
                if status in (404, 405):
                    self.assertIn("未验证", message)
                args, kw = client.session.get.call_args
                self.assertEqual(args[0], self.base + "/models")
                self.assertFalse(kw["allow_redirects"])
                self.assertEqual(kw["headers"]["Authorization"], "Bearer expert-only")
                client.session.post.assert_not_called()

    def test_error_and_dangerous_action_pause_without_retry_or_credentials(self):
        for reply in (self.reply(self.click.replace("quest_map", "shop_or_gacha")),
                      self.reply("not json"), Mock(status_code=307), Mock(status_code=400),
                      self.reply("Authorization: Bearer expert-only"),
                      requests.ConnectionError("gateway echoed expert-only")):
            client = self.client()
            client.session.post.side_effect = [reply]
            result = client.consult_expert(self.frame, "")
            self.assertEqual(result.action, "pause_for_human")
            self.assertNotIn("expert-only", repr(result))
            client.session.post.assert_called_once()

    def test_legacy_deepseek_still_uses_own_search_and_json_fallback(self):
        cfg = CUAConfig(deepseek_api_key="deepseek-only", expert_api_key="expert-only",
                        expert_base_url=self.base, expert_model="vision")
        client = DeepSeekExpertClient(cfg)
        post = client.session.post = Mock(side_effect=[self.reply(""), self.reply(self.click)])
        self.assertEqual(client.consult_expert(self.frame, "").action, "click")
        first, fallback = post.call_args_list
        self.assertEqual(first.args[0], cfg.deepseek_base_url + "/chat/completions")
        self.assertEqual(first.kwargs["headers"]["Authorization"], "Bearer deepseek-only")
        self.assertEqual(first.kwargs["json"]["model"], cfg.deepseek_model)
        self.assertEqual(first.kwargs["json"]["tools"], [{"type": "deepseek_web_search"}])
        self.assertNotIn("tools", fallback.kwargs["json"])
        self.assertEqual(fallback.kwargs["json"]["response_format"], {"type": "json_object"})
