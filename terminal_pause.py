"""前台终端的 Ctrl+P 手动接管快捷键。只读取助手自己的标准输入。"""

import os
import select
import sys
import threading

if os.name == "posix":
    import termios
    import tty


class TerminalPause:
    def __init__(self):
        self.fd = None
        self.saved = None
        self.reader = None
        self.stopping = threading.Event()
        self.requested = threading.Event()

    def start(self):
        """逐键读取前台终端，保留 Ctrl+C 的系统中断；管道和后台任务沿用原行为。"""
        if os.name != "posix" or not sys.stdin or not sys.stdin.isatty():
            return False
        fd = sys.stdin.fileno()
        try:
            if os.tcgetpgrp(fd) != os.getpgrp():
                return False
            self.saved = termios.tcgetattr(fd)
            tty.setcbreak(fd, termios.TCSANOW)
        except (OSError, termios.error):
            # 某些重定向或已分离的伪终端仍会报告 isatty=True。
            self.saved = None
            return False
        self.fd = fd
        self._listen()
        return True

    def _listen(self):
        # 只有这个线程在运行中读键。收到 Ctrl+P 就退出，暂停时由主线程读恢复键。
        self.stopping.clear()
        self.requested.clear()
        self.reader = threading.Thread(target=self._read_request, daemon=True)
        self.reader.start()

    def _read_request(self):
        while not self.stopping.is_set():
            try:
                ready, _, _ = select.select([self.fd], [], [], 0.1)
                if not ready:
                    continue
                keys = os.read(self.fd, 64)
            except OSError:
                return
            if not keys:
                return
            if b"\x10" in keys:
                self.requested.set()
                print("\n⏸ 收到 Ctrl+P，正在交还控制。", flush=True)
                return

    def wait_for_resume(self):
        """主线程在无操作进行时确认接管；只有随后输入的恢复键有效。"""
        self.reader.join()
        termios.tcflush(self.fd, termios.TCIFLUSH)
        print("⏸ 已暂停，可手动操作游戏。回到本终端按 Ctrl+P 或 Enter 继续。", flush=True)
        while True:
            keys = os.read(self.fd, 64)
            if not keys:
                raise EOFError
            if any(key in keys for key in (b"\x10", b"\r", b"\n")):
                break
        print("▶ 已继续，将重新截取当前游戏画面。", flush=True)
        self._listen()

    def stop(self):
        """还原原始终端属性，让人工输入、热修重载和退出后的 shell 正常接收键盘。"""
        if self.saved is None:
            return
        self.stopping.set()
        if self.reader is not None:
            self.reader.join()
        try:
            # 只清理未消费的按键；等待输出排空会在无人读取的伪终端卡住退出/重载。
            termios.tcsetattr(self.fd, termios.TCSANOW, self.saved)
            termios.tcflush(self.fd, termios.TCIFLUSH)
        finally:
            self.saved = None
            self.requested.clear()
