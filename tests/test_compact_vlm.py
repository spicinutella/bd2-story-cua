"""离线核对紧凑 JSON 和实际发送的图像、模式、解谜备忘。"""

import base64
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

# 支持在其他工作目录下使用 unittest discover -s <tests> 运行。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import CUAConfig
from deepseek_expert import DeepSeekExpertClient
from vlm_client import LocalQwenClient, parse_decision_json


class TestCompactVLM(unittest.TestCase):
    def test_compact_click_and_legacy_null_fields(self):
        # 紧凑指令只含本动作需要的字段；旧模型返回的空字段也要有相同语义。
        click = {
            "scene": "quest_map", "action": "click", "x": 835, "y": 200,
            "confidence": 0.9, "thought": "点寻路",
        }
        compact = parse_decision_json(json.dumps(click, ensure_ascii=False))
        with_empty_fields = dict(click, x2=None, y2=None, question=None,
                                 search_query="", puzzle_state=None, pause_reason="")
        legacy = parse_decision_json(json.dumps(with_empty_fields))
        self.assertEqual(compact.to_summary_dict(), legacy.to_summary_dict())
        self.assertEqual((compact.action, compact.x, compact.y), ("click", 835, 200))
        self.assertEqual(compact.confidence, 0.9)

        # 即使省略暂停原因，危险场景仍必须触发拦截。
        unsafe = parse_decision_json(json.dumps(dict(click, scene="shop_or_gacha")))
        self.assertEqual(unsafe.action, "pause_for_human")

    def test_puzzle_state_object_round_trip(self):
        # 状态可以是兼容的旧文本，也可以是结构化对象；全部已知分支都应保留。
        memo = {"已知前缀": ["白猫"], "失败排除": [["白猫", "紫猫"]], "当前灯": []}
        response = {"scene": "puzzle", "action": "wait", "wait_sec": 1,
                    "confidence": 0.9, "thought": "观察机关", "puzzle_state": memo}
        self.assertEqual(json.loads(parse_decision_json(json.dumps(response)).puzzle_state), memo)

    def test_wire_images_and_stable_system_prefix(self):
        # 用本地假响应检查真正的请求体，测试不连接模型或云服务。
        cfg = CUAConfig(deepseek_api_key="test")
        local = LocalQwenClient(cfg)
        expert = DeepSeekExpertClient(cfg)
        reply = {"choices": [{"message": {"content": '{"action":"wait","confidence":0.95}'}}]}
        for client in (local, expert):
            client.session.post = Mock(return_value=Mock(status_code=200, json=lambda: reply))

        frame = Image.new("RGB", (1920, 1080), (70, 75, 80))
        local.decide(frame, history_text="")
        regular = local.session.post.call_args.kwargs["json"]
        cfg.story_mode = "read"
        cfg.battle_mode = "pause"
        state = "前缀=[白猫]，失败分支=[白猫→紫猫]"
        local.decide(frame, "测试记录", prev_img=frame, puzzle_state=state,
                     enable_thinking_override=True, max_tokens_override=cfg.omlx_puzzle_max_tokens)
        puzzle = local.session.post.call_args.kwargs["json"]
        cfg.dual_frame_mode = "off"
        local.decide(frame, "", prev_img=frame)
        off = local.session.post.call_args.kwargs["json"]
        expert.consult_expert(frame, "")
        escalated = expert.session.post.call_args.kwargs["json"]

        # 解码图像，从 JPEG 实际像素尺寸验证当前帧/上一帧/云端专家各自的分辨率。
        def sizes(payload):
            result = []
            for block in payload["messages"][1]["content"]:
                if block["type"] == "image_url":
                    b64 = block["image_url"]["url"].split(",", 1)[1]
                    with Image.open(io.BytesIO(base64.b64decode(b64))) as image:
                        result.append(image.size)
            return result

        self.assertEqual(sizes(regular), [(960, 540)])
        self.assertEqual(sizes(puzzle), [(480, 270), (960, 540)])
        self.assertEqual(sizes(off), [(960, 540)])
        self.assertEqual(sizes(escalated), [(1280, 720)])
        self.assertEqual(regular["max_tokens"], 220)
        self.assertEqual(puzzle["max_tokens"], 2048)
        self.assertFalse(regular["chat_template_kwargs"]["enable_thinking"])
        self.assertTrue(puzzle["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(regular["messages"][0], puzzle["messages"][0])
        user_text = puzzle["messages"][1]["content"][0]["text"]
        for value in ("read", "pause", "测试记录", state):
            self.assertIn(value, user_text)
        self.assertNotIn(state, puzzle["messages"][0]["content"])
