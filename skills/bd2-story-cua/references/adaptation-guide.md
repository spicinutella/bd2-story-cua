# BD2 Story CUA — Multi-Platform Adaptation & Troubleshooting Guide

Reference guide for AI agents adapting **BD2 Story CUA** to different hardware, operating systems, game controllers, or VLM providers.

---

## 1. PlayCover MAA (`hguandl/PlayCover`) Setup Checklist (Apple Silicon Mac)

Official upstream PlayCover does **not** expose an automation bridge. Users on M1/M2/M3/M4 Macs must use the MAA-adapted fork: **[hguandl/PlayCover](https://github.com/hguandl/PlayCover)**.

1. Install **Brown Dust 2** decrypted `.ipa` (`com.neowizgames.game.browndust2ios`) inside `hguandl/PlayCover`.
2. Right-click the game in PlayCover → **Settings → Bypass (绕过)** and enable:
   - `Enable PlayChain` (`启用 PlayChain`)
   - `Jailbreak Bypass` (`启用越狱检测绕过`)
   - `Insert Introspection Libraries` (`插入内省库`)
   - **`MaaTools`** (default port `1717`; configurable)
3. Restart Brown Dust 2 and verify the game window title ends with `[127.0.0.1:1717]` (or `[localhost:<port>]`).
4. **Do NOT run MFABD2 tasks simultaneously** while BD2 Story CUA is connected to the same MaaTools port, or they will contend for input/capture.
5. **macOS Window Visibility Caveat**: macOS suspends Metal capture for minimized windows, hidden Spaces, or Stage Manager background windows. Keep the game window visible (it does not need keyboard focus, only on-screen visibility).

---

## 2. Adapting `controller.py` to Windows PC Client or Android (ADB)

All VLM decisions use resolution-independent `[0, 1000]` normalized coordinates and only rely on four controller methods: `connect()`, `capture()`, `click_norm()`, `long_press_norm()`, `swipe_norm()`.

Because `MaaFramework` (`maafw`) exposes an identical Python interface across controllers, an AI agent can adapt `controller.py` for non-Mac machines in ~20 lines:

### Option A: Android Emulator / Shizuku Phone (`AdbController`)

```python
# 示例：将 controller.py 中的 PlayCoverController 替换为 AdbController
from maa.controller import AdbController
from maa.toolkit import Toolkit

# 自动扫描正在运行的安卓模拟器或 ADB 设备（如 MuMu / 雷电 / BlueStacks）
devices = Toolkit.find_adb_devices()
dev = devices[0]
self._ctrl = AdbController(
    adb_path=dev.adb_path,
    address=dev.address,
    screencap_methods=dev.screencap_methods,
    input_methods=dev.input_methods,
    config=dev.config,
)
job = self._ctrl.post_connection().wait()
```

### Option B: Brown Dust 2 Windows PC Client (`Win32Controller`)

```python
# 示例：将 controller.py 替换为 Windows 窗口控制器 Win32Controller
from maa.controller import Win32Controller
from maa.toolkit import Toolkit

# 按窗口标题关键词匹配《棕色尘埃2》PC 客户端窗口句柄
windows = Toolkit.find_desktop_windows()
target = next(w for w in windows if "BrownDust" in w.window_name or "棕色尘埃" in w.window_name)
self._ctrl = Win32Controller(hwnd=target.hwnd)
job = self._ctrl.post_connection().wait()
```

> **Tip**: Keep `norm_to_pixel()` unchanged—regardless of whether the window is 1280×720, 1920×1080, or 2560×1440, `[0, 1000]` maps accurately to the live capture size.

---

## 3. VLM Backend `.env` Presets

### Preset 1: Apple Silicon + oMLX (Recommended for 32 GB+ Unified Memory)

```dotenv
OMLX_BASE_URL=http://127.0.0.1:1109/v1
OMLX_API_KEY=
OMLX_MODEL=Qwen4-35B-A3B-Uncensored-MLX-AD-4bit
OMLX_SEND_THINKING_KWARG=true
OMLX_ENABLE_THINKING=false
OMLX_PUZZLE_ENABLE_THINKING=true
```

- Fast non-thinking responses (~3.5–5s median) for dialogue & map navigation.
- Automatically enables deep thinking (`enable_thinking=True`, `max_tokens=4096`) only when `scene == "puzzle"`, allowing offline prefix-backtracking on sequential statue puzzles.

### Preset 2: Local Ollama (16–24 GB RAM / 8–16 GB VRAM)

```dotenv
OMLX_BASE_URL=http://127.0.0.1:11434/v1
OMLX_API_KEY=ollama
OMLX_MODEL=qwen2.5vl:7b
OMLX_SEND_THINKING_KWARG=false
```

> Pair smaller 7B–9B models with `DEEPSEEK_API_KEY` so `deepseek-flash` handles unfamiliar tutorials and complex puzzles automatically.

### Preset 3: Pure Cloud OpenAI-Compatible VLM (No Local GPU Needed)

```dotenv
OMLX_BASE_URL=https://openrouter.ai/api/v1
OMLX_API_KEY=sk-or-...
OMLX_MODEL=qwen/qwen2.5-vl-72b-instruct
OMLX_SEND_THINKING_KWARG=false
```

- `LocalQwenClient` automatically sets `trust_env=True` for non-localhost HTTPS URLs so corporate/Clash/Surge proxies work transparently.

---

## 4. Common Issues & Fixes

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| `Direct IP access is not allowed` on local VLM | System HTTP proxy intercepted `127.0.0.1` | Already handled automatically (`is_local_url` sets `trust_env=False`). Make sure `OMLX_BASE_URL` uses `127.0.0.1` or `localhost`. |
| HTTP 400/422 from Ollama / LM Studio / Cloud API | Server rejects `chat_template_kwargs` | Set `OMLX_SEND_THINKING_KWARG=false` in `.env` (vlm_client also auto-downgrades on first 400/422). |
| PlayCover connects but screenshot is grey / black | Game window minimized, in another macOS Space, or behind Stage Manager | Bring the PlayCover window onto the active desktop and keep it unminimized. |
| `本地 OCR 快路径未启用` | `MFABD2` is not installed or `MFABD2_ROOT` points elsewhere | Completely optional! Either set `MFABD2_ROOT=/path/to/MFABD2` in `.env`, or leave it disabled—the VLM handles battle & defeat detection directly. |
| Non-Simplified-Chinese BD2 client (EN / JP / TW) | Prompts & OCR keywords default to Simplified Chinese | Update `expected=[...]` in `fast_path.py` (e.g. `"AUTO BATTLE"`, `"DEFEAT"`) and adjust quest-bar text hints in `vlm_client.py` (`build_local_system_prompt`). |
