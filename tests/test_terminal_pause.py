"""用隔离的伪终端检查真实控制字节，不会读写玩家的游戏终端。"""

import os
import unittest
from unittest.mock import patch

from terminal_pause import TerminalPause


@unittest.skipUnless(os.name == "posix", "需要 POSIX 终端")
class TerminalPauseTests(unittest.TestCase):
    def test_both_resume_keys_and_tty_restoration(self):
        import pty
        import termios

        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        original = termios.tcgetattr(slave)
        with os.fdopen(os.dup(slave), "r") as terminal, patch("sys.stdin", terminal), \
                patch("os.tcgetpgrp", return_value=os.getpgrp()):
            keys = TerminalPause()
            try:
                self.assertTrue(keys.start())
                self.assertTrue(termios.tcgetattr(slave)[3] & termios.ISIG)
                for resume_key in (b"\x10", b"\r"):
                    # 受理暂停前粘贴的回车会被清除；在提示出现后再发送恢复键。
                    os.write(master, b"\x10\r")
                    self.assertTrue(keys.requested.wait(timeout=3))

                    def answer(prompt, **kwargs):
                        if "已暂停" in prompt:
                            os.write(master, resume_key)

                    with patch("builtins.print", side_effect=answer):
                        keys.wait_for_resume()
                    self.assertFalse(keys.requested.is_set())
            finally:
                keys.stop()
        self.assertEqual(termios.tcgetattr(slave), original)
