"""MAA Story 的可选父子进程协议。仅在动作边界读取命令，不接管终端。"""

import json
import os
import select
import sys


class GUIControl:
    def __init__(self):
        self.enabled = os.environ.get("BD2_STORY_GUI") == "1"
        self.token = os.environ.get("BD2_STORY_GUI_TOKEN", "")
        self._partial = b""
        self._pause = False

    def emit(self, event, **fields):
        if self.enabled:
            record = {"event": event, "token": self.token, **fields}
            print("@@BD2 " + json.dumps(record, ensure_ascii=False), flush=True)

    def _read(self, timeout):
        """只读已到达的字节。父进程退出或管道断开时，禁止派发下一次操作。"""
        fd = sys.stdin.fileno()
        if not select.select([fd], [], [], timeout)[0]:
            return None
        chunk = os.read(fd, 4096)
        if not chunk:
            raise EOFError
        *lines, self._partial = (self._partial + chunk).split(b"\n")
        if len(self._partial) > 64:
            raise ValueError("MAA Story 控制命令过长")
        return lines

    def pause_requested(self):
        # 只有进入等待状态后收到的 resume 才生效。推理期间取消的动作不耗费步数。
        while (lines := self._read(0)) is not None:
            if b"pause" in lines:
                self._pause = True
        return self._pause

    def wait_for_resume(self, reason, on_idle=None):
        # 丢弃之前排队的恢复指令及残行。玩家主动接管时不允许热修自动继续。
        if self.pause_requested():
            on_idle = None
        self._partial = b""
        self._pause = False
        self.emit("paused", reason=reason)
        while True:
            lines = self._read(0.5 if on_idle else None)
            if lines is None:
                on_idle()
            elif b"pause" in lines:
                on_idle = None
            elif b"resume" in lines:
                self._partial = b""
                self.emit("resumed")
                return
