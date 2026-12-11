"""
tests/test_cua_core.py — BD2 主线剧情 CUA 核心模块单元测试。

覆盖验证项：
1. 归一化坐标 [0, 1000] 到不同分辨率（1920x1080 / 1280x720）的映射与越界钳位；
2. VLM JSON 响应解析（纯 JSON、Markdown 代码块、带 <think> 思考标签、非法输出回退）；
3. 消费/抽卡高风险场景（shop_or_gacha）强制拦截护栏；
4. 代理分流断言（本地 oMLX 绕过代理 trust_env=False；云端 DeepSeek 走系统网络 trust_env=True）；
5. 画面停滞两级护栏（escalate -> pause）与同点连击检测；
6. DeepSeek 专家限流与冷却保护、准星标注图绘制。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from PIL import Image

# 将项目根目录加入模块搜索路径
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import ActionDecision, CUAConfig
from controller import norm_to_pixel
from deepseek_expert import DeepSeekExpertClient
from guardrails import (
    RunLogger,
    StuckGuardrail,
    compute_frame_mse,
    detect_puzzle_feedback_bubble,
    draw_annotated_image,
)
from main import execute_action
from vlm_client import LocalQwenClient, encode_image_to_data_url, parse_decision_json


class TestCoordinateMapping(unittest.TestCase):
    """测试归一化坐标到像素坐标的精准映射与边界保护。"""

    def test_standard_resolutions(self) -> None:
        # 左上角、中心、右下角映射到 1920x1080
        self.assertEqual(norm_to_pixel(0, 0, 1920, 1080), (0, 0))
        self.assertEqual(norm_to_pixel(1000, 1000, 1920, 1080), (1919, 1079))
        self.assertEqual(norm_to_pixel(500, 500, 1280, 720), (640, 360))

    def test_clamping_out_of_bounds(self) -> None:
        # 越界负数或大于 1000 时必须安全钳位
        self.assertEqual(norm_to_pixel(-50, 1200, 1280, 720), (0, 719))
        self.assertEqual(norm_to_pixel(1500, -10, 1920, 1080), (1919, 0))

    def test_unsuccessful_touch_is_not_a_completed_action(self) -> None:
        from unittest.mock import MagicMock
        from controller import PlayCoverGameController

        # 设备报告失败时，上层必须能区分“已尝试”和“已完成”，长按始终尝试释放。
        ctrl = PlayCoverGameController("127.0.0.1:1717", "test")
        ctrl._ctrl = MagicMock()
        ctrl._ctrl.post_click.return_value.wait.return_value.succeeded = False
        ctrl._ctrl.post_swipe.return_value.wait.return_value.succeeded = False
        ctrl._ctrl.post_touch_down.return_value.wait.return_value.succeeded = False
        ctrl._ctrl.post_touch_up.return_value.wait.return_value.succeeded = True
        with self.assertRaises(RuntimeError):
            ctrl.click_norm(500, 500)
        with self.assertRaises(RuntimeError):
            ctrl.swipe_norm(100, 200, 300, 400)
        with self.assertRaises(RuntimeError):
            ctrl.long_press_norm(500, 500)
        ctrl._ctrl.post_touch_up.assert_called_once()


class TestDecisionParsingAndSafety(unittest.TestCase):
    """测试模型输出解析与防误消费安全红线。"""

    def test_parse_with_think_and_code_fence(self) -> None:
        raw = """<think>右上角有明显的 SKIP 按钮，坐标大概在 940, 50。</think>
```json
{
  "scene": "dialogue",
  "thought": "点击右上角跳过剧情",
  "confidence": 0.96,
  "action": "click",
  "x": 940,
  "y": 50
}
```"""
        dec = parse_decision_json(raw, source="local")
        self.assertEqual(dec.scene, "dialogue")
        self.assertEqual(dec.action, "click")
        self.assertEqual(dec.x, 940.0)
        self.assertEqual(dec.y, 50.0)
        self.assertAlmostEqual(dec.confidence, 0.96)

    def test_dangerous_scene_forced_pause(self) -> None:
        # 即使模型企图在抽卡/商店界面点击，也必须被强制改为人工接管
        raw = '{"scene": "shop_or_gacha", "thought": "点购买", "confidence": 0.9, "action": "click", "x": 500, "y": 500}'
        dec = parse_decision_json(raw, source="local")
        self.assertEqual(dec.action, "pause_for_human")
        self.assertIn("安全护栏", dec.pause_reason)

    def test_malformed_json_fallback(self) -> None:
        # 本地输出无法解析时升级求助专家；专家输出无法解析时安全暂停
        dec_local = parse_decision_json("这是一段完全乱码的输出", source="local")
        self.assertEqual(dec_local.action, "ask_expert")
        dec_exp = parse_decision_json("not json", source="deepseek_expert")
        self.assertEqual(dec_exp.action, "pause_for_human")


class TestProxyIsolationAndRateLimits(unittest.TestCase):
    """测试代理分流隔离、图片压缩编码与专家限流保护。"""

    def test_proxy_trust_env_split(self) -> None:
        cfg = CUAConfig(deepseek_api_key="sk-test-dummy")
        local_client = LocalQwenClient(cfg)
        expert_client = DeepSeekExpertClient(cfg)
        # 本地 oMLX 必须关闭代理避免 Direct IP access is not allowed
        self.assertFalse(local_client.session.trust_env)
        # 云端 DeepSeek 需保留系统代理以正常访问公网
        self.assertTrue(expert_client.session.trust_env)

        # 若用户将主视觉模型指向公网 OpenAI 兼容 API，则应自动保留系统代理
        remote_cfg = CUAConfig(omlx_base_url="https://openrouter.ai/api/v1")
        remote_client = LocalQwenClient(remote_cfg)
        self.assertTrue(remote_client.session.trust_env)

    def test_unsupported_thinking_kwarg_auto_downgrade(self) -> None:
        from unittest.mock import MagicMock

        # 模拟某些不支持 chat_template_kwargs 的 OpenAI 兼容后端首次返回 HTTP 400
        cfg = CUAConfig(omlx_send_thinking_kwarg=True)
        client = LocalQwenClient(cfg)
        sent_payloads = []

        def fake_post(url, headers=None, json=None, timeout=None):
            sent_payloads.append(dict(json))
            resp = MagicMock()
            if "chat_template_kwargs" in json:
                resp.status_code = 400
                return resp
            resp.status_code = 200
            resp.raise_for_status.return_value = None
            resp.json.return_value = {
                "choices": [
                    {
                        "message": {
                            "content": '{"scene":"dialogue","thought":"点击跳过","confidence":0.9,"action":"click","x":825,"y":65}'
                        }
                    }
                ]
            }
            return resp

        client.session.post = fake_post
        img = Image.new("RGB", (640, 360), color=(30, 30, 30))
        dec = client.decide(img, history_text="")

        # 应自动剔除 chat_template_kwargs 重试成功，并在后续请求中保持关闭
        self.assertEqual(len(sent_payloads), 2)
        self.assertIn("chat_template_kwargs", sent_payloads[0])
        self.assertNotIn("chat_template_kwargs", sent_payloads[1])
        self.assertFalse(client._send_thinking_kwarg)
        self.assertEqual(dec.action, "click")

    def test_expert_rate_limit_and_cap(self) -> None:
        # 1. 默认配置不设总次数硬上限（0 = 不限），长时间持续运行后仍可正常求助（仅受冷却保护）
        default_cfg = CUAConfig(deepseek_api_key="sk-test-dummy")
        self.assertEqual(default_cfg.max_expert_calls, 0)
        self.assertEqual(default_cfg.max_search_calls, 0)
        unlimited_expert = DeepSeekExpertClient(default_cfg)
        unlimited_expert.expert_calls = 100
        unlimited_expert._last_expert_ts = 100.0
        self.assertTrue(unlimited_expert.can_consult_expert(now=120.0)[0])

        # 2. 若用户显式设置了正数上限，冷却与上限仍按预期生效
        cfg = CUAConfig(
            deepseek_api_key="sk-test-dummy",
            max_expert_calls=2,
            min_expert_interval_sec=10.0,
        )
        expert = DeepSeekExpertClient(cfg)
        self.assertTrue(expert.can_consult_expert(now=100.0)[0])

        # 模拟刚调用完一次：5 秒内应处于冷却中
        expert.expert_calls = 1
        expert._last_expert_ts = 100.0
        ok_cool, msg_cool = expert.can_consult_expert(now=105.0)
        self.assertFalse(ok_cool)
        self.assertIn("冷却中", msg_cool)

        # 12 秒后冷却解除
        self.assertTrue(expert.can_consult_expert(now=112.0)[0])

        # 达到显式上限后拒绝继续调用
        expert.expert_calls = 2
        ok_cap, msg_cap = expert.can_consult_expert(now=200.0)
        self.assertFalse(ok_cap)
        self.assertIn("上限", msg_cap)

    def test_encode_and_annotate(self) -> None:
        img = Image.new("RGB", (1920, 1080), color=(30, 60, 90))
        data_url = encode_image_to_data_url(img, max_width=1280, quality=80)
        self.assertTrue(data_url.startswith("data:image/jpeg;base64,"))

        dec = ActionDecision(
            scene="dialogue",
            action="click",
            x=900,
            y=80,
            confidence=0.95,
            source="deepseek_expert",
        )
        annotated = draw_annotated_image(img, dec, step_idx=1)
        self.assertEqual(annotated.size, (1920, 1080))


class TestStuckGuardrail(unittest.TestCase):
    """测试画面停滞两级护栏与同点重复点击防死循环。"""

    def test_frame_stuck_escalation_and_pause(self) -> None:
        cfg = CUAConfig(stuck_escalate_steps=2, stuck_pause_steps=4, stuck_mse_threshold=10.0)
        guard = StuckGuardrail(cfg)
        frame = Image.new("RGB", (320, 180), color=(40, 40, 40))

        self.assertEqual(guard.observe_frame(frame)[0], "ok")
        self.assertEqual(guard.observe_frame(frame, last_action="click")[0], "ok")
        # 连续 2 步无变化 -> 建议升级请教 DeepSeek 专家
        self.assertEqual(guard.observe_frame(frame, last_action="click")[0], "escalate")
        self.assertEqual(guard.observe_frame(frame, last_action="click")[0], "escalate")
        # 连续 4 步无变化 -> 强制暂停交由人工
        self.assertEqual(guard.observe_frame(frame, last_action="click")[0], "pause")

        # 若画面明显变化，则重置计数
        new_frame = Image.new("RGB", (320, 180), color=(220, 180, 90))
        self.assertGreater(compute_frame_mse(frame, new_frame), 100.0)
        self.assertEqual(guard.observe_frame(new_frame, last_action="click")[0], "ok")
        self.assertEqual(guard.stuck_steps, 0)

    def test_repeated_same_click_detection(self) -> None:
        cfg = CUAConfig(max_same_click_repeats=3, same_click_radius_norm=25.0)
        guard = StuckGuardrail(cfg)
        d1 = ActionDecision(action="click", x=500, y=500)
        d2 = ActionDecision(action="click", x=508, y=495)
        d3 = ActionDecision(action="click", x=505, y=502)

        self.assertFalse(guard.check_repeated_click(d1))
        self.assertFalse(guard.check_repeated_click(d2))
        self.assertTrue(guard.check_repeated_click(d3))

    def test_dialogue_repeated_clicks_do_not_false_trigger_when_advancing(self) -> None:
        # 剧情对话连点同一区域翻页，只要画面没有卡死（stuck_steps < 2），不应误报死循环
        cfg = CUAConfig(max_same_click_repeats=3, same_click_radius_norm=25.0)
        guard = StuckGuardrail(cfg)
        guard.stuck_steps = 0
        for _ in range(6):
            dec = ActionDecision(scene="dialogue", action="click", x=500, y=930)
            self.assertFalse(guard.check_repeated_click(dec))

        # 若剧情画面真的完全卡住（stuck_steps >= 2），连续 3 次同点仍应正常触发保护
        guard.stuck_steps = 2
        self.assertFalse(guard.check_repeated_click(ActionDecision(scene="dialogue", action="click", x=500, y=930)))
        self.assertFalse(guard.check_repeated_click(ActionDecision(scene="dialogue", action="click", x=500, y=930)))
        self.assertTrue(guard.check_repeated_click(ActionDecision(scene="dialogue", action="click", x=500, y=930)))

    def test_battle_rounds_and_victory_share_a_button_position(self) -> None:
        guard = StuckGuardrail(CUAConfig(max_same_click_repeats=3))
        battle = ActionDecision(scene="battle_prep", action="click", x=879, y=920)
        wait = ActionDecision(scene="battle_prep", action="wait")
        leave = ActionDecision(scene="battle_result", source="fast_path", fast_path_rule="victory_leave",
                               action="click", x=878.1, y=920.8)
        # 第115–126步：各回合切换和首次结算离开均有效，中间的等待不构成点击。
        for turn in (1, 3):
            self.assertFalse(guard.check_repeated_click(battle, turn))
            for _ in range(4):
                self.assertFalse(guard.check_repeated_click(wait))
        self.assertFalse(guard.check_repeated_click(leave))
        self.assertFalse(guard.check_repeated_click(leave))
        self.assertFalse(guard.check_repeated_click(wait))
        self.assertTrue(guard.check_repeated_click(leave))

    def test_wait_and_missing_ocr_do_not_release_a_stuck_battle_button(self) -> None:
        guard = StuckGuardrail(CUAConfig(max_same_click_repeats=3))
        battle = ActionDecision(scene="battle_prep", action="click", x=879, y=920)
        # 第二次 OCR 漏读，不把等待、模型自述或漏读视作回合变化。
        self.assertFalse(guard.check_repeated_click(battle, 3))
        self.assertFalse(guard.check_repeated_click(battle))
        self.assertFalse(guard.check_repeated_click(ActionDecision(action="wait")))
        self.assertTrue(guard.check_repeated_click(battle, 3))
        self.assertFalse(guard.check_repeated_click(battle, 5))


class TestScreenshotRetentionAndWaitCap(unittest.TestCase):
    """测试 50 步滚动删除旧截图与跳过等待上限（1.0s）。"""

    def test_rolling_delete_keeps_only_recent_50_screenshots(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            logger = RunLogger(Path(tmp), keep_recent_screenshots=50)
            img = Image.new("RGB", (64, 36), color=(20, 40, 60))
            dec = ActionDecision(scene="dialogue", action="click", x=825, y=65)

            # 连续写入 55 步，应该自动删除前 5 步的旧截图
            for step in range(1, 56):
                logger.save_step(step, img, dec, timings={"capture_sec": 0.05}, mse=100.0)

            remaining = sorted(p.name for p in logger.run_dir.glob("step_*.jpg"))
            self.assertEqual(len(remaining), 50)
            self.assertEqual(remaining[0], "step_006.jpg")
            self.assertEqual(remaining[-1], "step_055.jpg")
            # 轻量的文本轨迹 trace.jsonl 应完整保留全部 55 条记录
            trace_lines = logger.trace_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(trace_lines), 55)

    def test_fast_wait_trace_preserves_last_click_image(self) -> None:
        import json
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            logger = RunLogger(Path(tmp), keep_recent_screenshots=1)
            frame = Image.new("RGB", (64, 36))
            click = ActionDecision(scene="dialogue", action="click", x=940, y=50)
            click_image = logger.save_step(1, frame, click, {}, 0)
            # 快速等待应保留时间与场景，也不应编码 JPEG 或挤掉上一张点击图。
            wait = ActionDecision(scene="dialogue", action="wait", source="fast_path")
            with patch("guardrails.draw_annotated_image") as draw:
                self.assertIsNone(logger.save_step(2, frame, wait, {}, 0, save_image=False))
                draw.assert_not_called()
            records = [json.loads(line) for line in logger.trace_path.read_text().splitlines()]
            self.assertEqual([record["step"] for record in records], [1, 2])
            self.assertIsNone(records[1]["image"])
            self.assertEqual(list(logger.run_dir.glob("*.jpg")), [click_image])

    def test_non_battle_wait_capped_to_1s(self) -> None:
        from unittest.mock import patch

        slept = []
        with patch("main.time.sleep", side_effect=lambda s: slept.append(s)):
            # 对话/跳过转场等待：即使模型返回 2.5s，也会被压缩到 1.0s
            execute_action(
                ctrl=None,
                decision=ActionDecision(scene="dialogue", action="wait", wait_sec=2.5),
                dry_run=True,
                step_interval=1.0,
                skip_wait_sec=1.0,
            )
            # 自动战斗中允许保留 2.5s 等待
            execute_action(
                ctrl=None,
                decision=ActionDecision(scene="battle_running", action="wait", wait_sec=2.5),
                dry_run=True,
                step_interval=1.0,
                skip_wait_sec=1.0,
            )
        self.assertEqual(slept, [1.0, 2.5])

    def test_dual_frame_payload_and_long_history_defaults(self) -> None:
        from unittest.mock import MagicMock

        cfg = CUAConfig()
        # 常规保留最近 8 步，解谜保留 40 步并由路由按需选择上一帧。
        self.assertEqual(cfg.history_window, 8)
        self.assertEqual(cfg.puzzle_history_window, 40)
        self.assertEqual(cfg.dual_frame_mode, "adaptive")
        self.assertTrue(cfg.enable_dual_frame_compare)

        client = LocalQwenClient(cfg)
        captured_payloads = []

        def fake_post(url, headers=None, json=None, timeout=None):
            captured_payloads.append(json)
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            resp.json.return_value = {
                "choices": [
                    {
                        "message": {
                            "content": '{"scene":"puzzle","thought":"对比两帧后点击交互","confidence":0.9,"action":"click","x":683,"y":785}'
                        }
                    }
                ]
            }
            return resp

        client.session.post = fake_post
        prev_img = Image.new("RGB", (1280, 720), color=(10, 10, 10))
        curr_img = Image.new("RGB", (1280, 720), color=(90, 90, 90))

        # 传入 prev_img 时应发送 2 张图（图1上一帧 + 图2当前帧）
        dec = client.decide(curr_img, history_text="", prev_img=prev_img)
        self.assertEqual(dec.action, "click")
        user_content = captured_payloads[0]["messages"][1]["content"]
        image_blocks = [b for b in user_content if b.get("type") == "image_url"]
        self.assertEqual(len(image_blocks), 2)

        # 不传 prev_img 时应仅发送 1 张图
        client.decide(curr_img, history_text="", prev_img=None)
        user_content_single = captured_payloads[1]["messages"][1]["content"]
        image_blocks_single = [b for b in user_content_single if b.get("type") == "image_url"]
        self.assertEqual(len(image_blocks_single), 1)
        self.assertFalse(captured_payloads[1]["chat_template_kwargs"]["enable_thinking"])

        # 解谜模式开启 enable_thinking_override=True 与更大 max_tokens，并注入 puzzle_state
        dec_puzzle = client.decide(
            curr_img,
            history_text="",
            prev_img=None,
            puzzle_state="已知正确前缀=[白猫] | 失败排除=[白猫->紫猫]",
            enable_thinking_override=True,
            max_tokens_override=2048,
        )
        self.assertTrue(captured_payloads[2]["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(captured_payloads[2]["max_tokens"], 2048)
        self.assertEqual(dec_puzzle.action, "click")

    def test_missing_content_key_triggers_non_thinking_fallback(self) -> None:
        from unittest.mock import MagicMock

        # 模拟 oMLX 开启深度思考时用光 max_tokens：第一次只返回 reasoning_content、没有 content 键
        cfg = CUAConfig()
        client = LocalQwenClient(cfg)
        calls = []

        def fake_post(url, headers=None, json=None, timeout=None):
            calls.append(json)
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            if len(calls) == 1:
                resp.json.return_value = {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "reasoning_content": "经过推演应该先回放白猫再试灰猫...",
                            }
                        }
                    ]
                }
            else:
                resp.json.return_value = {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": '{"scene":"puzzle","thought":"先点白猫","confidence":0.88,"action":"click","x":255,"y":550}',
                            }
                        }
                    ]
                }
            return resp

        client.session.post = fake_post
        img = Image.new("RGB", (640, 360), color=(20, 20, 20))
        dec = client.decide(img, history_text="", enable_thinking_override=True, max_tokens_override=4096)

        # 验证自动触发了第二次 enable_thinking=False 补全，绝不抛 KeyError
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0]["chat_template_kwargs"]["enable_thinking"])
        self.assertFalse(calls[1]["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(dec.action, "click")
        self.assertEqual(dec.x, 255.0)

    def test_green_circle_puzzle_feedback_detector(self) -> None:
        from PIL import ImageDraw

        # 构造点击前与点击后两帧：点击后在 (320, 180) 处弹出白底绿圈 ⭕ 气泡
        before = Image.new("RGB", (640, 360), color=(45, 50, 55))
        after = before.copy()
        draw = ImageDraw.Draw(after)
        # 白色气泡底 + 纯绿圆环 ⭕（RGB 约 80, 170, 82）
        draw.ellipse([(275, 145), (365, 215)], fill=(235, 250, 232))
        draw.ellipse([(300, 160), (340, 200)], outline=(75, 175, 80), width=7)

        # 未变化的两帧不应误报
        self.assertIsNone(detect_puzzle_feedback_bubble(before, before))
        # 新出现绿圈气泡时应精准命中 green_circle 及中心坐标
        res = detect_puzzle_feedback_bubble(before, after)
        self.assertIsNotNone(res)
        kind, (cx, cy) = res
        self.assertEqual(kind, "green_circle")
        self.assertAlmostEqual(cx, 500, delta=25)
        self.assertAlmostEqual(cy, 500, delta=25)

    def test_controller_capture_retries_transient_failure(self) -> None:
        from unittest.mock import MagicMock
        import numpy as np
        from controller import PlayCoverGameController

        ctrl = PlayCoverGameController("127.0.0.1:1717", "com.test")
        fake_raw = MagicMock()
        calls = {"n": 0}

        def fake_screencap():
            calls["n"] += 1
            job = MagicMock()
            job.wait.return_value = job
            if calls["n"] < 2:
                # 第一次模拟 PlayCover 偶发 invalid image size 失败
                job.succeeded = False
                job.get.return_value = None
            else:
                job.succeeded = True
                job.get.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
            return job

        fake_raw.post_screencap.side_effect = fake_screencap
        ctrl._ctrl = fake_raw

        pil_img, _, size = ctrl.capture(retries=3, retry_delay_sec=0.01)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(size, (1280, 720))
        self.assertEqual(pil_img.size, (1280, 720))


class TestKnowledgeBaseAndTargetedSearch(unittest.TestCase):
    """测试全章节本地攻略库加载、匹配、自动沉淀与 DeepSeek 定向攻略检索。"""

    def test_builtin_story_puzzles_loaded_and_matched(self) -> None:
        import tempfile
        from knowledge_base import StoryKnowledgeBase

        cfg = CUAConfig()
        with tempfile.TemporaryDirectory() as tmp:
            kb = StoryKnowledgeBase(
                builtin_path=cfg.knowledge_builtin_path,
                learned_path=Path(tmp) / "learned_puzzles.json",
            )
            n_builtin, n_learned = kb.stats
            self.assertGreaterEqual(n_builtin, 15)
            self.assertEqual(n_learned, 0)

            # 测试多个代表性章节关键词精准命中
            hits_cat = kb.lookup("Ⅰ 主线 依次启动魔力装置")
            self.assertTrue(any("猫" in e.solution for e in hits_cat))

            hits_pw = kb.lookup("杰登之门 纠察队室 输入密码")
            self.assertTrue(any("123" in e.solution for e in hits_pw))

            hits_safe = kb.lookup("夏日骑士 保险箱")
            self.assertTrue(any("08175" in e.solution for e in hits_safe))

            # 测试自动沉淀持久化与重新加载
            added = kb.record_learned("第20章夜世界新机关", "先点左柱再点右柱即可开门")
            self.assertTrue(added)
            # 重复写入相同内容应自动去重
            self.assertFalse(kb.record_learned("第20章夜世界新机关", "先点左柱再点右柱即可开门"))

            kb2 = StoryKnowledgeBase(
                builtin_path=cfg.knowledge_builtin_path,
                learned_path=Path(tmp) / "learned_puzzles.json",
            )
            self.assertEqual(kb2.stats[1], 1)
            hits_new = kb2.lookup("第20章夜世界新机关")
            self.assertTrue(any("左柱" in e.solution for e in hits_new))

            # 升级前存下的战斗坐标应保留在原文件，按同一任务查询时只取机关解法。
            kb2.record_learned("第20章夜世界新机关", "战前请点击右下按钮，坐标约为 (852,562)", puzzle_type="battle_prep")
            kb2.record_learned("第20章夜世界新机关", "领取探索按钮在右下区域，坐标 (551,746)", puzzle_type="popup")
            self.assertEqual(kb2.stats[1], 3)
            hits = kb2.lookup("第20章夜世界新机关", max_results=10)
            self.assertEqual([e.solution for e in hits if e.source == "learned"], ["先点左柱再点右柱即可开门"])

    def test_targeted_bd2_search_query_prefers_wiki_and_forum(self) -> None:
        q = DeepSeekExpertClient._build_targeted_bd2_query("依次启动魔力装置 顺序 攻略")
        self.assertIn("site:gamekee.com", q)
        self.assertIn("site:forum.gamer.com.tw", q)
        self.assertIn("棕色尘埃2", q)


if __name__ == "__main__":
    unittest.main()
