---
name: bd2-story-cua
description: >-
  Deploy, configure, adapt, and run the Brown Dust 2 (棕色尘埃2) Vision-LLM
  Hybrid Computer-Use Agent (BD2 Story CUA) tailored to the user's computer
  hardware and game platform. Use when the user asks to set up, deploy, run,
  or troubleshoot AI-driven main-story auto-progression, puzzle solving, or
  PlayCover/MaaFramework CUA automation for Brown Dust 2.
---

# BD2 Story CUA — Cross-Machine Deployment & Operations Skill

This skill guides an AI agent to inspect its owner's hardware and game setup, pick the optimal Vision-Language Model (VLM) backend and MaaFramework controller, configure `.env` safely, and verify the agent before sending live clicks to **Brown Dust 2 (棕色尘埃2)**.

> **Upstream Credits**: This project builds on [MaaFramework](https://github.com/MaaXYZ/MaaFramework), reuses the embedded Python runtime and local PaddleOCR models from [MFABD2 (`sunyink/MFABD2`)](https://github.com/sunyink/MFABD2), and connects natively on Apple Silicon Macs via the MaaTools edition of PlayCover ([`hguandl/PlayCover`](https://github.com/hguandl/PlayCover)).

## Step 1: Probe the Owner's Hardware & Environment

Run the zero-dependency environment detector first:

```bash
python3 skills/bd2-story-cua/scripts/detect_env.py
```

Inspect the JSON output to determine:
1. **OS & Silicon**: Apple Silicon Mac (`is_apple_silicon: true`) vs Windows vs Linux.
2. **Memory / VRAM**: `ram_gb` and `nvidia_gpus`.
3. **Running local OpenAI-compatible VLM servers**: `oMLX` (`:1109`), `Ollama` (`:11434`), `LM Studio` (`:1234`), or `vLLM` (`:8000`) and their loaded `models`.
4. **Game automation runtime**: existing `MFABD2` path (embedded Python + PaddleOCR models) and `PlayCover.app` / port `127.0.0.1:1717`.

## Step 2: Select Deployment Profile Based on Hardware

Present a concise recommendation to the user and confirm before installing packages or writing `.env`.

### A. VLM Backend Selection

| Owner Hardware | Primary VLM (`OMLX_*`) | Cloud Expert (`DEEPSEEK_*`) | Key `.env` Flags |
| :--- | :--- | :--- | :--- |
| **Apple Silicon ≥ 32 GB RAM** | Local **oMLX** + 30B–35B MoE 4-bit VLM (e.g. `Qwen4-35B-A3B` / `Qwen3-VL-30B`) | Optional DeepSeek Flash (for rare tutorials/guides; `--no-expert` also works offline) | `OMLX_SEND_THINKING_KWARG=true` |
| **Apple Silicon 16–24 GB RAM** | Local **oMLX** / **Ollama** + 7B–9B VLM (e.g. `qwen2.5vl:7b`, `qwen3-vl:8b`) | **Recommended** (DeepSeek Flash handles tricky puzzles & one-off UI) | `OMLX_SEND_THINKING_KWARG=false` (Ollama) |
| **NVIDIA GPU ≥ 16 GB VRAM** | Local **vLLM** / **Ollama** / **LM Studio** (8B–32B VLM) | Optional | `OMLX_SEND_THINKING_KWARG=false` unless vLLM supports it |
| **Low RAM / No GPU** | Cloud OpenAI-compatible VLM (OpenRouter, DashScope Qwen-VL, SiliconFlow, DeepSeek, etc.) | Optional (or same provider) | `OMLX_BASE_URL=https://...`, `OMLX_SEND_THINKING_KWARG=false` |

> **Proxy note**: `vlm_client.py` automatically disables system proxies (`trust_env=False`) for localhost URLs (`127.0.0.1`/`localhost`) and inherits system proxies (`trust_env=True`) for remote HTTPS endpoints.

### B. Game Controller Selection

- **Apple Silicon Mac (Out of the Box)**: Use [hguandl/PlayCover](https://github.com/hguandl/PlayCover) (MAA / MaaTools fork) with `MaaTools` enabled on `com.neowizgames.game.browndust2ios` (`127.0.0.1:1717`). See [references/adaptation-guide.md](./references/adaptation-guide.md) for the exact PlayCover bypass checklist.
- **Windows PC Client / Android Emulator / Android Phone**: Because the entire VLM pipeline operates in resolution-independent `[0, 1000]` normalized coordinates, adapt `controller.py` to MaaFramework's `Win32Controller` or `AdbController` following [references/adaptation-guide.md](./references/adaptation-guide.md).

## Step 3: Set Up Python Runtime & Configuration

1. **Choose Python interpreter**:
   - If `MFABD2` is installed (`has_embedded_python: true`), reuse its embedded Python (`<MFABD2_ROOT>/python/bin/python3`) so `maafw` and local PaddleOCR models work out of the box with zero extra setup.
   - Otherwise, create a virtual environment and install dependencies:
     ```bash
     python3 -m venv .venv
     .venv/bin/python3 -m pip install -r requirements.txt maafw
     ```
2. **Create `.env` from `.env.example`**:
   - Copy `.env.example` to `.env` and fill in `OMLX_BASE_URL`, `OMLX_MODEL`, `OMLX_API_KEY`, `PLAYCOVER_ADDRESS` (matching the `[127.0.0.1:PORT]` suffix in PlayCover's title bar), and optionally `DEEPSEEK_API_KEY` and `MFABD2_ROOT`.
   - **Never commit `.env`** and never hardcode machine-specific paths into Python files.
3. **In-game prerequisites** (confirm with user):
   - Set Brown Dust 2 language to **Simplified Chinese (简体中文)** (or localize prompts/OCR keywords in `vlm_client.py` / `fast_path.py` per the adaptation guide).
   - Enable **Touch / Tap-to-Move (点击地面移动)** in BD2 field controls.
   - Keep the game window visible on screen (on macOS, do **not** minimize it or hide it behind Stage Manager, or MaaTools screenshots will turn grey).

## Step 4: Mandatory 3-Stage Verification Before Live Control

Always verify in order before letting the agent click the live game:

1. **Unit tests (offline safety & parser check)**:
   ```bash
   <PYTHON_BIN> -m unittest discover -s tests -v
   ```
2. **3-way connectivity self-check (Primary VLM + Optional DeepSeek Expert + PlayCover capture)**:
   ```bash
   <PYTHON_BIN> main.py --check
   ```
   Confirm all active checks report `✅` and a valid capture resolution (e.g. `1280x720` or `1920x1080`).
3. **Dry-run crosshair calibration (zero live clicks)**:
   ```bash
   <PYTHON_BIN> main.py --dry-run --max-steps 3
   ```
   Open `runs/<latest_timestamp>/step_001.jpg` and inspect the crosshair overlay (red = local VLM, blue = cloud expert, green = OCR fast path) to confirm coordinates land dead-center on the intended UI target.

## Step 5: Live Run & Safe Operating Modes

Start with a bounded step budget on the first live test, then remove `--max-steps` once stable:

```bash
# First live test (15 steps, skip story, auto-battle mobs)
<PYTHON_BIN> main.py --max-steps 15

# Full hands-free run (Ctrl+C to stop safely anytime)
<PYTHON_BIN> main.py

# Pure local / zero cloud API cost
<PYTHON_BIN> main.py --no-expert

# Story-reader mode (advance dialogue without clicking SKIP) + pause before battles
<PYTHON_BIN> main.py --story-mode read --battle-mode pause
```

## Guardrails & Troubleshooting

- **Built-in Financial Safety**: Any `shop_or_gacha` screen (shop, draw, diamond spend, dismantle) is hard-blocked to `pause_for_human` in `parse_decision_json()`. Never weaken `DANGEROUS_SCENES`.
- **When paused for human takeover**: The script saves `runs/latest_help.png` and `runs/latest_help.json` and triggers a macOS notification. Inspect those two files to diagnose stuck states immediately.
- For Windows/ADB controller adaptation, Ollama/OpenRouter presets, and custom prompt tuning, read [references/adaptation-guide.md](./references/adaptation-guide.md).
