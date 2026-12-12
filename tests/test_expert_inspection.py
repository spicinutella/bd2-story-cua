"""寻宝专家只观察单帧。网络调用全部替换为本地假响应。"""
import base64
import io
import unittest
from unittest.mock import Mock, patch

import requests
from PIL import Image

from config import CUAConfig
from deepseek_expert import DeepSeekExpertClient
from vlm_client import MAP_SYSTEM_PROMPT


class ExpertInspectionTests(unittest.TestCase):
    frame = Image.new("RGB", (128, 72))
    prompt = "只报闭合的箱子"
    observation = '{"scene":"field","confidence":0.94,"chest":[390,550]}'

    def client(self, **overrides):
        # 两个专家服务使用不同的假凭据，以便检测意外串用。
        settings = dict(deepseek_api_key="only-deepseek", expert_provider="openai",
                        expert_base_url="https://example.test/v1", expert_model="vision",
                        expert_api_key="only-custom", expert_image_max_width=64, enable_web_search=True)
        client = DeepSeekExpertClient(CUAConfig(**{**settings, **overrides}))
        client.session.post = Mock(return_value=self.reply(self.observation))
        return client

    @staticmethod
    def reply(text, **fields):
        message = {"content": text, **fields}
        return Mock(status_code=200, json=lambda: {"choices": [{"message": message}]})

    def test_hunt_sends_just_one_frame_without_story_or_search_tools(self):
        for provider in ("deepseek", "openai"):
            with self.subTest(provider=provider):
                client = self.client(expert_provider=provider)
                self.assertEqual(client.inspect_map(self.frame, self.prompt),
                                 {"scene": "field", "confidence": .94, "chest": [390, 550]})
                self.assertEqual((client.expert_calls, client.search_calls), (1, 0))
                client.session.post.assert_called_once()
                args, kw = client.session.post.call_args
                self.assertFalse(kw["allow_redirects"])
                payload = kw["json"]
                self.assertNotIn("tools", payload)
                if provider == "deepseek":
                    self.assertEqual(args[0], client.config.deepseek_base_url + "/chat/completions")
                    self.assertEqual(kw["headers"]["Authorization"], "Bearer only-deepseek")
                    self.assertEqual(payload["model"], client.config.deepseek_model)
                    self.assertEqual(payload["response_format"], {"type": "json_object"})
                    self.assertEqual(payload["thinking"], {"type": "disabled"})
                    self.assertEqual(payload["max_tokens"], 1024)
                else:
                    self.assertEqual(args[0], "https://example.test/v1/chat/completions")
                    self.assertEqual(kw["headers"]["Authorization"], "Bearer only-custom")
                    self.assertEqual(set(payload), {"model", "messages"})
                    self.assertEqual(payload["model"], "vision")
                system, user = payload["messages"]
                self.assertEqual(system, {"role": "system", "content": MAP_SYSTEM_PROMPT})
                text, image = user["content"]
                self.assertEqual(text, {"type": "text", "text": self.prompt})
                # 读取实际发送的 JPEG，验证专家独立的缩放设置。
                prefix, data = image["image_url"]["url"].split(",", 1)
                self.assertEqual(prefix, "data:image/jpeg;base64")
                with Image.open(io.BytesIO(base64.b64decode(data))) as jpg:
                    self.assertEqual(jpg.size, (64, 36))

    def test_truncated_field_observation_never_authorizes_a_walk(self):
        # 复现矿山第 301 步。服务返回 HTTP 200 但只给出截断标志或不完整的观察。
        for text in ("", '{"scene":"field","confidence":0.97,"walk":[400,650]}'):
            client = self.client(expert_provider="deepseek")
            response = self.reply(text)
            body = response.json()
            body["choices"][0]["finish_reason"] = "length"
            response.json = Mock(return_value=body)
            client.session.post.return_value = response
            self.assertIsNone(client.inspect_map(self.frame, self.prompt))
            client.session.post.assert_called_once()

    def test_observation_whitelist_and_fenced_json(self):
        client = self.client(min_expert_interval_sec=0)
        client.session.post.side_effect = [
            self.reply('<think>...</think>```json\n{"scene":"field","confidence":1,'
                       '"lit_gate":false,"hand":[680,789],"dark_gate":"false","walk":[500,1001],'
                       '"pack_button":[410,871],"near_chest":true,"chest":[400,450]}\n```'),
            self.reply('{"scene":"map","confidence":0.95,"area":"卢戈森林","chest":[410,600]}'),
        ]
        self.assertEqual(client.inspect_map(self.frame, self.prompt),
                         dict(scene="field", confidence=1, lit_gate=False, near_chest=True, chest=[400, 450]))
        self.assertEqual(client.inspect_map(self.frame, self.prompt),
                         dict(scene="map", confidence=.95, area="卢戈森林"))

    def test_reject_refusals_actions_invalid_responses_and_transport_errors(self):
        # 回复带拒绝标志时，即使另有合法观察也不应交给路线规划。
        for reply in (self.reply(self.observation, refusal="declined"), self.reply("non-json"),
                      self.reply('{"scene":"field","confidence":1,"action":"click","x":400,"y":350}'),
                      self.reply('{"scene":"blocked","confidence":1}'),
                      self.reply('{"scene":"field","confidence":true}'),
                      self.reply('{"scene":"field","confidence":NaN}'),
                      self.reply('{"scene":"map","confidence":1,"area":"only-custom"}'),
                      Mock(status_code=307), Mock(status_code=403), requests.Timeout()):
            client = self.client()
            client.session.post.side_effect = [reply]
            self.assertIsNone(client.inspect_map(self.frame, self.prompt))
            self.assertEqual((client.expert_calls, client.search_calls), (1, 0))
            client.session.post.assert_called_once()

    def test_disabled_cooldown_and_cap_never_sleep_or_retry(self):
        client = self.client(enable_expert=False)
        self.assertIsNone(client.inspect_map(self.frame, self.prompt))
        client.session.post.assert_not_called()
        # 调用失败仍与主线共享同一次数上限和冷却窗口。
        client = self.client(max_expert_calls=2, min_expert_interval_sec=10)
        client.session.post.side_effect = [requests.Timeout(), self.reply(self.observation)]
        with patch("deepseek_expert.time.monotonic", return_value=20) as now, patch("deepseek_expert.time.sleep") as wait:
            self.assertIsNone(client.inspect_map(self.frame, self.prompt))
            now.return_value = 25
            self.assertIsNone(client.inspect_map(self.frame, self.prompt))
            now.return_value = 30
            self.assertIsNotNone(client.inspect_map(self.frame, self.prompt))
            now.return_value = 60
            self.assertIsNone(client.inspect_map(self.frame, self.prompt))
            wait.assert_not_called()
        self.assertEqual((client.session.post.call_count, client.expert_calls), (2, 2))
