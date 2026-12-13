"""主循环路由回归：所有点击、等待和模型响应都在本地模拟。"""

import io
import json
import tempfile
import threading
import unittest
from collections import deque
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import main
from config import ActionDecision, CUAConfig


class TestOptimizationRouting(unittest.TestCase):
    def test_auto_exploration_does_not_pause_during_loading(self):
        # 第 326–329 步先显示旧按钮和转圈，然后同一槽位变成「战斗」。
        with tempfile.TemporaryDirectory() as temp, ExitStack() as mocks:
            cfg = CUAConfig(runs_dir=Path(temp), enable_knowledge_base=False)
            mocks.enter_context(patch("main.CUAConfig.from_env", return_value=cfg))
            mocks.enter_context(patch("sys.argv", ["main", "--dry-run", "--max-steps", "4", "--no-expert"]))
            mocks.enter_context(patch("main.time.sleep"))
            mocks.enter_context(patch("main.notify_human"))
            ctrl = mocks.enter_context(patch("main.PlayCoverGameController")).return_value
            ctrl.connect.return_value = (True, "")
            frame = Image.new("RGB", (1280, 720), "grey")
            ctrl.capture.return_value = (frame, object(), frame.size)
            fast = mocks.enter_context(patch("main.LocalOCRFastPath")).return_value
            fast.check.side_effect = [
                ActionDecision(source="fast_path", scene=scene, action="click", fast_path_rule=rule, x=837, y=919)
                for scene, rule in [("quest_map", "explore_auto")] * 3 + [("battle_prep", "explore_battle")]
            ]
            fast.battle_button_turn.return_value = None
            qwen = mocks.enter_context(patch("main.LocalQwenClient")).return_value
            qwen.check_health.return_value = (True, "")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(), 0)
            rows = [json.loads(s) for s in next(Path(temp).glob("*/trace.jsonl")).read_text().splitlines()]
            self.assertEqual([row["action"] for row in rows], ["click", "wait", "wait", "click"])
            self.assertEqual(rows[-1]["fast_path_rule"], "explore_battle")
            qwen.decide.assert_not_called()
            ctrl.click_norm.assert_not_called()

    def test_exploration_waits_for_spinner_retries_once_and_times_out(self):
        # 用可控时间保证等待不受测试运行速度影响。动画或漏读不能无限延长等待。
        guard = main.StuckGuardrail(CUAConfig(), clock=lambda: now)
        frame = Image.new("RGB", (1280, 720))
        ImageDraw.Draw(frame).rectangle((741, 151, 819, 165), fill="white")
        spinner = frame.copy()
        ImageDraw.Draw(spinner).arc((624, 264, 655, 295), 20, 240, fill="white", width=3)
        auto = ActionDecision(scene="quest_map", source="fast_path", action="click", fast_path_rule="explore_auto",
                              x=837, y=919)
        for now, screen, expected in [(0, frame, "click"), (1, spinner, "wait"), (4.1, spinner, "wait"),
                                      (5, frame, "click"), (10, frame, "wait"), (15, spinner, "pause_for_human")]:
            guard.observe_frame(screen, "wait")
            decision = guard.pace_exploration(auto)
            self.assertEqual(decision.action, expected)
            self.assertFalse(guard.check_repeated_click(decision))
            self.assertFalse(guard.check_repeated_click(ActionDecision(action="wait")))
        self.assertIn("点击 2 次", decision.pause_reason)
        guard.reset()
        guard.observe_frame(frame)
        self.assertEqual(guard.pace_exploration(auto).action, "click")
        # 真实标题变化、不同步骤的两个弹窗均应立刻放行。
        changed = Image.new("RGB", frame.size)
        ImageDraw.Draw(changed).rectangle((850, 151, 936, 165), fill="white")
        guard.observe_frame(changed)
        self.assertEqual(guard.pace_exploration(auto).action, "click")
        for rule in ("explore_accept", "explore_go"):
            popup = ActionDecision(scene="popup", action="click", source="fast_path", fast_path_rule=rule, x=554, y=735)
            self.assertEqual(guard.pace_exploration(popup).action, "click")
            self.assertEqual(guard.pace_exploration(popup).action, "wait")

    def test_battle_ocr_preempts_expert_and_discards_button_notes(self):
        # 第一帧即使已经触发停滞升级，也要用本地按钮。下一帧模拟专家在其他战斗界面给出临时坐标。
        with tempfile.TemporaryDirectory() as temp, ExitStack() as mocks:
            cfg = CUAConfig(runs_dir=Path(temp))
            mocks.enter_context(patch("main.CUAConfig.from_env", return_value=cfg))
            mocks.enter_context(patch("sys.argv", ["main", "--dry-run", "--max-steps", "2"]))
            mocks.enter_context(patch("main.time.sleep"))
            mocks.enter_context(patch("main.StuckGuardrail.observe_frame", return_value=("escalate", 0)))
            ctrl = mocks.enter_context(patch("main.PlayCoverGameController")).return_value
            ctrl.connect.return_value = (True, "")
            frame = Image.new("RGB", (120, 70))
            ctrl.capture.return_value = (frame, object(), frame.size)
            fast = mocks.enter_context(patch("main.LocalOCRFastPath")).return_value
            fast.check.side_effect = [ActionDecision(source="fast_path", scene="battle_prep", action="click",
                                                     fast_path_rule="explore_battle", x=836, y=922), None]
            fast.battle_button_turn.return_value = None
            kb = mocks.enter_context(patch("main.StoryKnowledgeBase")).return_value
            kb.stats = (1, 0)
            qwen = mocks.enter_context(patch("main.LocalQwenClient")).return_value
            expert = mocks.enter_context(patch("main.DeepSeekExpertClient")).return_value
            qwen.check_health.return_value = expert.check_health.return_value = (True, "")
            expert.consult_expert.return_value = ActionDecision(source="deepseek_expert", scene="battle_prep",
                action="wait", guide_note="下次点击(852,562)", puzzle_state="开始战斗")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(), 0)
            records = [json.loads(s) for s in next(Path(temp).glob("*/trace.jsonl")).read_text().splitlines()]
            self.assertEqual(records[0]["fast_path_rule"], "explore_battle")
            self.assertNotIn("expert_sec", records[0]["timings"])
            self.assertEqual((records[1]["guide_note"], records[1]["puzzle_state"]), ("", ""))
            qwen.decide.assert_not_called()
            expert.consult_expert.assert_called_once()
            kb.record_learned.assert_not_called()

    def test_hotfix_request_is_targeted_and_respects_remaining_budget(self):
        with tempfile.TemporaryDirectory() as temp, patch("main.os.execve") as restart:
            # 同秒启动的干跑和实机应有独立的请求文件与日志。
            first = main.RunLogger(Path(temp)).run_dir
            second = main.RunLogger(Path(temp)).run_dir
            self.assertNotEqual(first, second)
            marker = first / "reload.request"
            marker.touch()
            main.apply_requested_hotfix(second, 10, 3)
            main.apply_requested_hotfix(first, 10, 10)
            restart.assert_not_called()
            with redirect_stdout(io.StringIO()):
                restore_terminal = Mock()
                main.apply_requested_hotfix(first, 10, 3, before_exec=restore_terminal)
                main.apply_requested_hotfix(first, 10, 3, before_exec=restore_terminal)
            restore_terminal.assert_called_once()
            restart.assert_called_once()
            self.assertEqual(restart.call_args.args[2]["_BD2_HOTFIX_REMAINING"], "7")
            self.assertFalse(marker.exists())

    def test_ctrl_p_during_inference_discards_click_and_preserves_step_budget(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as mocks:
            cfg = CUAConfig(runs_dir=Path(temp), enable_knowledge_base=False)
            mocks.enter_context(patch("main.CUAConfig.from_env", return_value=cfg))
            mocks.enter_context(patch("sys.argv", ["main", "--max-steps", "1", "--no-expert"]))
            mocks.enter_context(patch("main.time.sleep"))
            keys = mocks.enter_context(patch("main.TerminalPause")).return_value
            keys.requested = threading.Event()
            keys.wait_for_resume.side_effect = keys.requested.clear
            ctrl = mocks.enter_context(patch("main.PlayCoverGameController")).return_value
            ctrl.connect.return_value = (True, "")
            before, after = [Image.new("RGB", (100, 60), color) for color in ("red", "blue")]
            ctrl.capture.side_effect = [(img, object(), img.size) for img in (before, after)]
            ctrl.click_norm.return_value = (42, 28)
            fast = mocks.enter_context(patch("main.LocalOCRFastPath")).return_value
            fast.check.return_value = fast.detect_interaction_hand.return_value = None
            fast.battle_button_turn.return_value = None
            model = mocks.enter_context(patch("main.LocalQwenClient")).return_value
            model.check_health.return_value = (True, "")

            def decide(*, pil_img, prev_img, **kwargs):
                # 旧帧决策期间模拟 Ctrl+P；恢复后的目标和坐标均已改变。
                self.assertIsNone(prev_img)
                if pil_img is before:
                    keys.requested.set()
                    x = 200
                else:
                    self.assertIs(pil_img, after)
                    x = 420
                return ActionDecision(scene="quest_map", action="click", x=x, y=480, confidence=.99)

            model.decide.side_effect = decide
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(), 0)
            ctrl.click_norm.assert_called_once_with(420, 480)
            keys.wait_for_resume.assert_called_once()
            records = next(Path(temp).glob("*/trace.jsonl")).read_text().splitlines()
            self.assertEqual([(json.loads(r)["step"], json.loads(r)["x"]) for r in records], [(1, 420)])

    def test_frame_modes_and_legacy_flags(self):
        # 首帧无历史图；一般走位只在画面变化过小、卡住或解谜时需要比较。
        config = CUAConfig()
        click = ActionDecision(action="click", confidence=0.9)
        self.assertFalse(main.request_previous_frame(config, False, None, 0, 999))
        self.assertFalse(main.request_previous_frame(config, False, click, 0, 151))
        self.assertTrue(main.request_previous_frame(config, False, click, 0, 149))
        self.assertTrue(main.request_previous_frame(config, True, None, 0, 999))
        self.assertTrue(main.request_previous_frame(config, False, None, 1, 999))
        for flag, mode in [("--no-dual-frame", "off"), ("--always-dual-frame", "always")]:
            config.dual_frame_mode = main.parse_args([flag]).dual_frame_mode
            self.assertEqual(config.dual_frame_mode, main.parse_args(["--dual-frame", mode]).dual_frame_mode)
            self.assertEqual(main.request_previous_frame(config, False, None, 0, 999), mode == "always")
            self.assertEqual(main.request_previous_frame(config, True, click, 1, 0), mode == "always")

    def test_adaptive_puzzle_thinking(self):
        # 靠近和点互动本身可用快速通道；互动后阅读结果、低置信和停滞时才加深。
        config = CUAConfig()
        walk = ActionDecision(scene="puzzle", action="click", x=310, y=530, confidence=0.9)
        interact = ActionDecision(scene="puzzle", action="click", x=683, y=785, confidence=0.9)
        self.assertFalse(main.needs_puzzle_thinking(config, True, walk, "", False, 0, 800))
        self.assertTrue(main.needs_puzzle_thinking(config, True, interact, "", False, 0, 800))
        for signal, prompt, stuck, mse in [("红叉", False, 0, 800), ("", True, 0, 800),
                                          ("", False, 1, 800), ("", False, 0, 125)]:
            self.assertTrue(main.needs_puzzle_thinking(config, True, walk, signal, prompt, stuck, mse))
            self.assertFalse(main.needs_puzzle_thinking(config, False, walk, signal, prompt, stuck, mse))
        walk.confidence = 0.5
        self.assertTrue(main.needs_puzzle_thinking(config, True, walk, "", False, 0, 800))
        config.omlx_puzzle_enable_thinking = False
        self.assertFalse(main.needs_puzzle_thinking(config, True, interact, "红叉", True, 1, 125))

    def test_action_delays(self):
        # 断言实际传给 sleep 的值，包含点击后的等待与自动移动的独立时长。
        cases = [
            ("dialogue", "skip_icon", "click", 1, 0.40),
            ("popup", "skip_confirm", "click", 1, 0.55),
            ("battle_result", "victory_leave", "click", 1, 0.8),
            ("dialogue", "", "click", 1, 0.45),
            ("quest_map", "", "click", 1, 1.0),
            ("puzzle", "", "click", 1, 1.0),
            ("dialogue", "black_transition", "wait", 0.6, 0.6),
            ("quest_map", "auto_moving", "wait", 1.2, 1.2),
            ("battle_running", "auto_battle", "wait", 2.5, 2.5),
        ]
        with patch("main.time.sleep") as sleep, redirect_stdout(io.StringIO()):
            for scene, rule, action, wait_sec, delay in cases:
                dec = ActionDecision(scene=scene, action=action, wait_sec=wait_sec,
                                     fast_path_rule=rule, source="fast_path" if rule else "local")
                with self.subTest(scene=scene, rule=rule):
                    main.execute_action(None, dec, dry_run=True, step_interval=1.0)
                    sleep.assert_called_with(delay)

    def test_main_loop_preserves_feedback_through_loading(self):
        # 模拟初次规划、点机关、黑屏加载、重置对白及后续行走，检查真实主循环交给模型的输入。
        def click(scene, x, y, memo=""):
            return ActionDecision(scene=scene, action="click", x=x, y=y, confidence=0.9, puzzle_state=memo)

        with tempfile.TemporaryDirectory() as temp, ExitStack() as mocks:
            cfg = CUAConfig(runs_dir=Path(temp))
            mocks.enter_context(patch("main.CUAConfig.from_env", return_value=cfg))
            mocks.enter_context(patch("sys.argv", ["main.py", "--no-expert", "--max-steps", "7"]))
            mocks.enter_context(patch("main.time.sleep"))
            ctrl = mocks.enter_context(patch("main.PlayCoverGameController")).return_value
            ctrl.connect.return_value = (True, "模拟连接")
            ctrl.click_norm.return_value = (30, 50)
            frames = [Image.new("RGB", (100, 60), (i * 34,) * 3) for i in range(7)]
            ctrl.capture.side_effect = [(img, object(), img.size) for img in frames]
            feedback_img = Image.new("RGB", (100, 60), "red")
            mocks.enter_context(patch("main.capture_puzzle_interaction", return_value=("红叉，机关重置", feedback_img)))
            kb = mocks.enter_context(patch("main.StoryKnowledgeBase")).return_value
            kb.stats = (1, 0)
            kb.lookup.side_effect = [[], [Mock(id="cat", pack="机关关卡")], []]
            kb.format_entries.return_value = "已收录的机关顺序"
            fast = mocks.enter_context(patch("main.LocalOCRFastPath")).return_value
            # 步 2 首次确立规划时手掌亮起；同帧复判延用提示，后续帧不沿用旧证据。
            fast.detect_interaction_hand.side_effect = [None, (683, 785), None, None, None, None]
            fast.read_quest_tracker.side_effect = [(title, None) for title in ("进入神殿", "依次启动装置", "离开神殿")]
            black = ActionDecision(scene="dialogue", action="wait", wait_sec=0.6, confidence=1,
                                   source="fast_path", fast_path_rule="black_transition")
            fast.check.side_effect = [None, None, None, black, None, None, None]
            qwen = mocks.enter_context(patch("main.LocalQwenClient")).return_value
            qwen.check_health.return_value = (True, "模拟 VLM")
            memo = "已知前缀与已排除组合" * 60
            qwen.decide.side_effect = [
                click("quest_map", 835, 200), click("puzzle", 400, 400), click("puzzle", 400, 400, memo),
                click("puzzle", 683, 785), click("dialogue", 500, 940),
                click("puzzle", 380, 400), click("puzzle", 385, 410), click("puzzle", 420, 400),
            ]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(), 0)
            calls = [call.kwargs for call in qwen.decide.call_args_list]
            self.assertIsNone(calls[0]["prev_img"])
            self.assertNotIn("手掌交互槽", calls[0]["extra_hint"])
            for call in (calls[1], calls[2]):
                self.assertIn("手掌交互槽(683,785)", call["extra_hint"])
                self.assertIn("核对角色身旁", call["extra_hint"])
            self.assertNotIn("手掌交互槽", calls[3]["extra_hint"])
            self.assertEqual(fast.detect_interaction_hand.call_count, 6)
            self.assertTrue(calls[2]["enable_thinking_override"])
            self.assertIn("已收录", calls[2]["guide_notes"])
            self.assertFalse(calls[3]["enable_thinking_override"])
            self.assertEqual(calls[3]["puzzle_state"], memo)
            self.assertTrue(calls[4]["enable_thinking_override"])
            self.assertIn("红叉", calls[4]["extra_hint"])
            self.assertIs(calls[4]["prev_img"], feedback_img)
            self.assertTrue(calls[5]["enable_thinking_override"])
            self.assertEqual(calls[6]["guide_notes"], "")
            self.assertEqual(calls[7]["guide_notes"], "")
            self.assertFalse(calls[7]["enable_thinking_override"])
            self.assertEqual(fast.check.call_args_list[3].kwargs["story_mode"], "read")
            records = [json.loads(row) for row in next(Path(temp).glob("*/trace.jsonl")).read_text().splitlines()]
            self.assertEqual(len(records), 7)
            self.assertIsNone(records[3]["image"])
            self.assertNotIn("quest_title_sec", records[3]["timings"])
            self.assertNotIn("quest_title_sec", records[4]["timings"])
            self.assertTrue(all("step_sec" in row["timings"] for row in records))

    def test_tracker_requires_fresh_box_and_explicit_intent(self):
        # 第二帧 OCR 无法证实文字框，须丢弃第一帧的坐标；世界物体和暂停指令不能吸附。
        with tempfile.TemporaryDirectory() as temp, ExitStack() as mocks:
            cfg = CUAConfig(runs_dir=Path(temp), enable_knowledge_base=False)
            mocks.enter_context(patch("main.CUAConfig.from_env", return_value=cfg))
            mocks.enter_context(patch("sys.argv", ["main", "--dry-run", "--no-expert", "--max-steps", "4"]))
            mocks.enter_context(patch("main.time.sleep"))
            mocks.enter_context(patch("main.notify_human"))
            ctrl = mocks.enter_context(patch("main.PlayCoverGameController")).return_value
            ctrl.connect.return_value = (True, "")
            frames = [Image.new("RGB", (100, 60), (i * 50,) * 3) for i in range(4)]
            ctrl.capture.side_effect = [(im, object(), im.size) for im in frames]
            fast = mocks.enter_context(patch("main.LocalOCRFastPath")).return_value
            fast.check.return_value = None
            fast.detect_interaction_hand.return_value = None
            fast.read_quest_tracker.side_effect = [("追赶葛洛堤", (812, 181)), ("", None)]
            qwen = mocks.enter_context(patch("main.LocalQwenClient")).return_value
            qwen.check_health.return_value = (True, "")
            intent = "点右上主线任务名寻路，追赶葛洛堤"
            qwen.decide.side_effect = [
                ActionDecision(scene="quest_map", action="click", x=835, y=200, confidence=0.95, thought=t)
                for t in (intent, intent, "点击货架上的发光物体")
            ]
            # 同一点连续三次可能会触发旧护栏，第三个世界物体设在附近的另一个位置。
            decisions = list(qwen.decide.side_effect)
            decisions[-1].x = 868
            decisions.append(ActionDecision(scene="shop_or_gacha", action="pause_for_human", thought=intent))
            qwen.decide.side_effect = decisions
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(), 0)
            records = [json.loads(row) for row in next(Path(temp).glob("*/trace.jsonl")).read_text().splitlines()]
            self.assertEqual([(r["x"], r["y"]) for r in records], [(812,181), (None,None), (868,200), (None,None)])
            self.assertEqual((records[1]["source"], records[1]["action"]), ("guardrail", "wait"))
            self.assertEqual(fast.read_quest_tracker.call_count, 2)

        # 有效文字框也不可替换不相关的世界物体、解谜或非地图动作。
        for scene, action, source, x, y in [
            ("puzzle", "click", "local", 835, 200), ("shop_or_gacha", "click", "local", 835, 200),
            ("quest_map", "wait", "local", 835, 200), ("quest_map", "click", "local", 720, 190),
        ]:
            decision = ActionDecision(scene=scene, action=action, source=source, x=x, y=y, thought=intent)
            result = main.verify_hud_click(decision, fast, None, ("主线", (812, 181)), "skip", False)
            self.assertIs(result, decision)
            self.assertEqual((result.x, result.y), (x,y))

    def test_local_and_expert_hud_clicks_use_current_evidence(self):
        fast = Mock(enabled=True)
        fast.dialogue_action.return_value = None
        fast.quick_exploration_action.return_value = None
        for source in ("local", "deepseek_expert"):
            # 覆盖模型误把背包当 SKIP、寻路偏高、背包内开箱及返回描述与坐标矛盾。
            for scene, text, x, y, expected in [
                ("dialogue", "对话中，点SKIP跳过", 825, 65, (None, None)),
                ("quest_map", "主线收集材料，点文字条寻路", 870, 130, (825, 182)),
                ("quest_map", "点右上角主线文字条寻路", 825, 65, (825, 182)),
                ("quest_map", "主线任务栏寻路，与鲁会合", 825, 65, (825, 182)),
                ("quest_map", "点击右上快速探索推进主线", 825, 65, (None, None)),
                ("quest_map", "点击主线任务栏下方的快速探索按钮寻路", 872, 234, (None, None)),
                ("quest_map", "背包/箱子界面，点一键使用箱子", 862, 510, (None, None)),
                ("quest_map", "背包界面，点左上返回", 835, 185, (None, None)),
                ("quest_map", "消耗品界面，点左上返回", 108, 62, (108, 62)),
            ]:
                with self.subTest(source=source, text=text):
                    proposal = ActionDecision(scene=scene, action="click", x=x, y=y, source=source, thought=text)
                    result = main.verify_hud_click(proposal, fast, None, ("收集材料", (825, 182)), "skip", False)
                    self.assertEqual((result.x, result.y), expected)
                    self.assertEqual(result.action, "wait" if expected[0] is None else "click")

        # 即使同帧有跳过图标，看剧情或解谜模式也不得触发这次点击。
        proposal = ActionDecision(scene="dialogue", action="click", x=825, y=65, thought="跳过")
        fast.dialogue_action.reset_mock()
        for mode, puzzle in [("read", False), ("skip", True)]:
            self.assertEqual(main.verify_hud_click(proposal, fast, None, None, mode, puzzle).action, "wait")
        # 阅读模式允许点台词；解谜提示必须交给模型读取。
        fast.dialogue_action.assert_called_once_with(None, "read")

    def test_repeat_expert_cannot_send_unverified_skip_or_wait_forever(self):
        # 重复点击护栏位于常规定位之后，模拟它连续换入两个错误的专家点击。
        with tempfile.TemporaryDirectory() as temp, ExitStack() as mocks:
            config = CUAConfig(runs_dir=Path(temp), enable_knowledge_base=False, stuck_pause_steps=2)
            mocks.enter_context(patch("main.CUAConfig.from_env", return_value=config))
            mocks.enter_context(patch("sys.argv", ["main", "--dry-run", "--max-steps", "2"]))
            mocks.enter_context(patch("main.notify_human"))
            execute = mocks.enter_context(patch("main.execute_action"))
            ctrl = mocks.enter_context(patch("main.PlayCoverGameController")).return_value
            ctrl.connect.return_value = (True, "")
            frame = Image.new("RGB", (100, 60))
            ctrl.capture.return_value = (frame, object(), frame.size)
            guard = mocks.enter_context(patch("main.StuckGuardrail")).return_value
            guard.observe_frame.return_value = ("ok", 999)
            guard.stuck_steps = 0
            guard.check_repeated_click.return_value = True
            fast = mocks.enter_context(patch("main.LocalOCRFastPath")).return_value
            fast.check.return_value = fast.detect_interaction_hand.return_value = fast.dialogue_action.return_value = None
            qwen = mocks.enter_context(patch("main.LocalQwenClient")).return_value
            qwen.check_health.return_value = (True, "")
            qwen.decide.return_value = ActionDecision(scene="quest_map", action="click", x=300, y=480, confidence=0.99)
            expert = mocks.enter_context(patch("main.DeepSeekExpertClient")).return_value
            expert.check_health.return_value = (True, "")
            expert.consult_expert.return_value = ActionDecision(scene="dialogue", action="click", x=825, y=65,
                                                               source="deepseek_expert", thought="点SKIP跳过")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main.main(), 0)
            records = [json.loads(row) for row in next(Path(temp).glob("*/trace.jsonl")).read_text().splitlines()]
            self.assertEqual([r["action"] for r in records], ["wait", "pause_for_human"])
            # 干跑求助包只属于本轮，不能覆盖真实游戏的最近求助包。
            self.assertTrue(list(Path(temp).glob("*/latest_help.json")))
            self.assertFalse((Path(temp) / "latest_help.json").exists())
            self.assertEqual([call.args[1].action for call in execute.call_args_list], ["wait"])

    def test_interrupted_or_failed_confirm_is_logged_without_completed_pair(self):
        # 同一对 SKIP+确认，验证中断与派发失败都不会被计入成功样本。
        for error, status in [(KeyboardInterrupt(), "interrupted"), (RuntimeError("点击失败"), "failed")]:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temp, ExitStack() as mocks:
                cfg = CUAConfig(runs_dir=Path(temp), enable_knowledge_base=False)
                mocks.enter_context(patch("main.CUAConfig.from_env", return_value=cfg))
                mocks.enter_context(patch("sys.argv", ["main", "--no-expert", "--max-steps", "2"]))
                mocks.enter_context(patch("main.time.sleep"))
                mocks.enter_context(patch("main.notify_human"))
                ctrl = mocks.enter_context(patch("main.PlayCoverGameController")).return_value
                ctrl.connect.return_value = (True, "")
                frame = Image.new("RGB", (100, 60), "grey")
                ctrl.capture.return_value = (frame, None, frame.size)
                ctrl.click_norm.side_effect = [(90, 10), error]
                qwen = mocks.enter_context(patch("main.LocalQwenClient")).return_value
                qwen.check_health.return_value = (True, "")
                fast = mocks.enter_context(patch("main.LocalOCRFastPath")).return_value
                fast.check.side_effect = [
                    ActionDecision(scene=scene, action="click", fast_path_rule=rule, source="fast_path", x=900, y=y)
                    for scene, rule, y in [("dialogue", "skip_icon", 75), ("popup", "skip_confirm", 765)]
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main.main(), 1 if status == "failed" else 0)
                self.assertNotIn("确认连续实机动作", output.getvalue())
                trace = next(Path(temp).glob("*/trace.jsonl"))
                records = [json.loads(row) for row in trace.read_text().splitlines()]
                self.assertEqual([r["action_status"] for r in records], ["completed", status])
                self.assertTrue(Path(records[-1]["image"]).is_file())
                if status == "failed":
                    self.assertTrue((Path(temp) / "latest_help.json").is_file())

    def test_history_bounds_and_click_location(self):
        # 超长文字不淹没历史，位置和动作仍可被下一次决策使用。
        history = deque({"step": i, "scene": "puzzle", "action": "click", "x": 683, "y": 785,
                         "thought": "操作\n" * 40} for i in range(65))
        for limit in [8, 40]:
            result = main.format_history(history, limit).splitlines()
            self.assertEqual(len(result), limit)
            self.assertTrue(result[-1].startswith("64 puzzle/click@683,785"))
            self.assertLess(len(result[-1]), 50)
