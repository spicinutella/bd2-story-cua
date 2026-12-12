"""用匿名管道和模拟控制器检查 macOS 前端协议，不连接游戏或模型。"""

import io
import json
import os
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import main
from config import ActionDecision, CUAConfig
from gui_control import GUIControl


@unittest.skipUnless(os.name == "posix", "macOS 前端依赖 POSIX 管道")
class GUIControlTests(unittest.TestCase):
    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, BD2_STORY_GUI="1", BD2_STORY_GUI_TOKEN="local-test"))
        read_fd, write_fd = os.pipe()
        stack.enter_context(patch("sys.stdin", stack.enter_context(os.fdopen(read_fd, "r"))))
        self.writer = stack.enter_context(os.fdopen(write_fd, "wb", buffering=0))
        self.output = stack.enter_context(redirect_stdout(io.StringIO()))

    def events(self):
        events = [json.loads(line[6:]) for line in self.output.getvalue().splitlines() if line.startswith("@@BD2 ")]
        self.assertTrue(all(e["token"] == "local-test" for e in events))
        return events

    def test_only_gui_emits_records(self):
        with patch.dict(os.environ, BD2_STORY_GUI="0"):
            GUIControl().emit("step", step=3)
        GUIControl().emit("paused", reason='第一行\n@@BD2 {"event":"resumed"}')
        self.assertEqual([e["event"] for e in self.events()], ["paused"])

    def test_check_reports_capture_failure_and_disabled_expert(self):
        local, expert, game = Mock(), Mock(), Mock()
        local.check_health.return_value = (True, "ok")
        game.connect.return_value = (True, "ok")
        game.capture.side_effect = RuntimeError("window hidden")
        self.assertEqual(main.run_connectivity_check(CUAConfig(enable_expert=False), local, expert, game), 1)
        expert.check_health.assert_not_called()
        self.assertEqual([(e["service"], e["status"]) for e in self.events()], [
            ("local", "ok"), ("expert", "disabled"), ("game", "error"),
        ])
        self.assertIn("window hidden", self.events()[-1]["message"])

    def test_protected_pause_ignores_queued_resume_and_reload(self):
        gui = GUIControl()
        self.writer.write(b"resume\nres")
        with patch("main.apply_requested_hotfix") as reload, patch.object(gui, "emit", wraps=gui.emit) as send:
            # 丢弃暂停前写入的完整恢复指令和半条指令。仅发送剩下的半条，随即关闭管道。
            def after_pause(*args, **kwargs):
                self.writer.write(b"ume\n")
                self.writer.close()

            send.side_effect = after_pause
            with self.assertRaises(EOFError):
                main.wait_for_player(gui, "战败", "", None, 10, 1, technical=False)
            send.assert_called_once_with("paused", reason="战败")
            reload.assert_not_called()

    def test_technical_pause_accepts_targeted_reload(self):
        with patch("main.apply_requested_hotfix", side_effect=lambda *_: self.writer.write(b"resume\n")) as reload:
            main.wait_for_player(GUIControl(), "截屏失败", "", Path("example"), 7, 2, technical=True)
        reload.assert_called_once_with(Path("example"), 7, 2)
        self.assertEqual([e["event"] for e in self.events()], ["paused", "resumed"])

    def simulated_run(self):
        temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        config = CUAConfig(runs_dir=temp, enable_knowledge_base=False)
        self.stack.enter_context(patch("main.CUAConfig.from_env", return_value=config))
        self.stack.enter_context(patch("sys.argv", ["main", "--no-expert", "--max-steps", "1"]))
        self.stack.enter_context(patch("main.time.sleep"))
        model = self.stack.enter_context(patch("main.LocalQwenClient")).return_value
        model.check_health.return_value = (True, "")
        game = self.stack.enter_context(patch("main.PlayCoverGameController")).return_value
        game.connect.return_value = (True, "")
        frame = Image.new("RGB", (120, 70))
        game.capture.return_value = (frame, object(), frame.size)
        game.click_norm.return_value = (1, 2)
        fast = self.stack.enter_context(patch("main.LocalOCRFastPath")).return_value
        fast.battle_button_turn.return_value = None
        return temp, game, fast

    def test_disconnect_during_inference_prevents_click(self):
        _, game, fast = self.simulated_run()

        def disconnect(*args, **kwargs):
            self.writer.close()
            return ActionDecision(source="fast_path", scene="battle_result", action="click", x=900, y=800)

        fast.check.side_effect = disconnect
        main.main()
        game.click_norm.assert_not_called()
        self.assertEqual([e["event"] for e in self.events()], ["run"])

    def test_pause_cancels_pending_click_then_recaptures_and_keeps_budget(self):
        temp, game, fast = self.simulated_run()
        gui = GUIControl()
        self.stack.enter_context(patch("main.GUIControl", return_value=gui))
        emit = gui.emit

        def send(event, **fields):
            emit(event, **fields)
            if event == "paused":
                self.writer.write(b"resume\n")

        def decide(*args, **kwargs):
            if fast.check.call_count == 1:
                self.writer.write(b"pause\nresume\n")
            return ActionDecision(source="fast_path", scene="battle_result", action="click",
                                  x=fast.check.call_count * 100, y=800)

        gui.emit = send
        fast.check.side_effect = decide
        self.assertEqual(main.main(), 0)
        game.click_norm.assert_called_once_with(200, 800)
        events = self.events()
        self.assertEqual([e["event"] for e in events], ["run", "paused", "resumed", "step"])
        self.assertEqual((events[0]["maxSteps"], events[-1]["step"]), (1, 1))
        self.assertTrue((temp / events[0]["name"] / "trace.jsonl").exists())
