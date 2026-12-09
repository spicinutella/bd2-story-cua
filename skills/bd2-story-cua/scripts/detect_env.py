#!/usr/bin/env python3
"""
detect_env.py — BD2 Story CUA 跨平台硬件与运行环境自动探测脚本（仅依赖 Python 标准库）。

用途：
供其他 AI Agent（如 Antigravity / Claude Code / Codex / Cursor）在帮用户部署本工具前一键运行，
自动输出本机硬件配置、已运行的本地大模型服务（oMLX / Ollama / LM Studio / vLLM）、
PlayCover MaaTools 端口状态、MFABD2 安装情况，以及可直接采纳的部署档位建议（JSON 格式）。
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Optional


def get_ram_gb() -> Optional[float]:
    """获取当前机器的物理内存大小（单位 GB，保留 1 位小数）。"""
    system = platform.system()
    try:
        if system == "Darwin":
            # macOS 通过 sysctl 读取统一内存总字节数
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=3).strip()
            return round(int(out) / (1024 ** 3), 1)
        if system == "Linux":
            # Linux 读取 /proc/meminfo 的 MemTotal 字段（单位 kB）
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024 ** 2), 1)
        if system == "Windows":
            # Windows 优先通过 PowerShell CIM 查询物理内存
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory",
                ],
                text=True,
                timeout=5,
            ).strip()
            if out.isdigit():
                return round(int(out) / (1024 ** 3), 1)
    except Exception:
        return None
    return None


def detect_nvidia_gpu() -> list[dict[str, Any]]:
    """若机器装有 NVIDIA 显卡驱动，通过 nvidia-smi 检测型号与显存（MB）。"""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return []
    try:
        out = subprocess.check_output(
            [smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            text=True,
            timeout=4,
        )
        gpus = []
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                gpus.append({"name": parts[0], "vram_mb": int(float(parts[1]))})
        return gpus
    except Exception:
        return []


def check_tcp_open(host: str, port: int, timeout: float = 0.6) -> bool:
    """快速检测本机某个 TCP 端口是否正在监听。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe_openai_endpoint(name: str, base_url: str, timeout: float = 1.5) -> dict[str, Any]:
    """
    探测本机 OpenAI 兼容推理服务是否在线，并列出已加载模型 ID。
    显式使用空 ProxyHandler({}) 绕过系统代理，避免本机回环地址被代理拦截。
    """
    models_url = f"{base_url.rstrip('/')}/models"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        req = urllib.request.Request(models_url, headers={"Accept": "application/json"})
        with opener.open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return {"name": name, "base_url": base_url, "online": False, "models": []}
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            # 兼容标准 OpenAI {"data": [{"id": ...}]} 与 Ollama 原生格式
            items = body.get("data") or body.get("models") or []
            model_ids = [
                str(item.get("id") or item.get("name") or "")
                for item in items
                if isinstance(item, dict) and (item.get("id") or item.get("name"))
            ]
            return {
                "name": name,
                "base_url": base_url,
                "online": True,
                "models": model_ids[:20],
            }
    except Exception:
        return {"name": name, "base_url": base_url, "online": False, "models": []}


def probe_python_packages(python_bin: str) -> dict[str, Any]:
    """检测指定 Python 解释器是否安装了核心依赖（requests / PIL / numpy / maa）。"""
    code = (
        "import json, importlib.util; "
        "pkgs = ['requests', 'PIL', 'numpy', 'maa']; "
        "print(json.dumps({p: bool(importlib.util.find_spec(p)) for p in pkgs}))"
    )
    try:
        out = subprocess.check_output([python_bin, "-c", code], text=True, timeout=5).strip()
        return {"python": python_bin, "usable": True, "packages": json.loads(out)}
    except Exception as exc:
        return {"python": python_bin, "usable": False, "error": str(exc), "packages": {}}


def _safe_exists(path: Path) -> bool:
    """安全检查路径是否存在，避免在沙盒/TCC 受限目录触发 PermissionError。"""
    try:
        return path.exists()
    except OSError:
        return False


def detect_mfabd2_and_playcover() -> dict[str, Any]:
    """检测常见路径下是否已安装 MFABD2（含内置 Python 与 OCR 模型）及 PlayCover。"""
    home = Path.home()
    env_mfa = os.environ.get("MFABD2_ROOT", "").strip()
    mfa_candidates = [
        *([Path(env_mfa).expanduser()] if env_mfa else []),
        home / "Applications" / "MFABD2",
        Path("/Applications/MFABD2"),
    ]
    found_mfa = []
    for path in mfa_candidates:
        if _safe_exists(path):
            py_bin = path / "python" / "bin" / "python3"
            ocr_dir = path / "resource" / "base" / "model" / "ocr"
            has_py = _safe_exists(py_bin)
            found_mfa.append(
                {
                    "root": str(path),
                    "has_embedded_python": has_py,
                    "embedded_python": str(py_bin) if has_py else "",
                    "has_ocr_models": _safe_exists(ocr_dir),
                }
            )

    playcover_apps = [
        str(p)
        for p in (Path("/Applications/PlayCover.app"), home / "Applications" / "PlayCover.app")
        if _safe_exists(p)
    ]
    # 检测默认 PlayCover MaaTools 端口 1717 是否正在监听
    playcover_port_1717_open = check_tcp_open("127.0.0.1", 1717)

    return {
        "mfabd2_installations": found_mfa,
        "playcover_apps": playcover_apps,
        "playcover_port_1717_open": playcover_port_1717_open,
    }


def build_recommendation(
    system: str,
    arch: str,
    ram_gb: Optional[float],
    gpus: list[dict[str, Any]],
    local_servers: list[dict[str, Any]],
    game_env: dict[str, Any],
) -> dict[str, Any]:
    """根据硬件与软件探测结果，为 AI Agent 生成明确的部署策略建议。"""
    is_apple_silicon = system == "Darwin" and arch in ("arm64", "aarch64")
    online_servers = [s for s in local_servers if s["online"]]

    # 1. 推荐游戏操控后端
    if is_apple_silicon:
        controller_mode = "playcover_maatools"
        controller_note = (
            "原生支持本仓库开箱即用的 PlayCoverController（配合 hguandl/PlayCover 的 MaaTools）。"
            if game_env["playcover_apps"] or game_env["playcover_port_1717_open"]
            else "Apple Silicon Mac 推荐安装 hguandl/PlayCover 并开启 MaaTools，零模拟器原生操控 iOS 版 BD2。"
        )
    elif system == "Windows":
        controller_mode = "win32_or_adb"
        controller_note = (
            "Windows 建议参考 references/adaptation-guide.md 将 controller.py 切换为 "
            "MaaFramework 的 Win32Controller（BD2 PC 端）或 AdbController（安卓模拟器），"
            "上层 [0, 1000] 归一化视觉决策流水线完全复用。"
        )
    else:
        controller_mode = "adb"
        controller_note = (
            "Linux 建议通过 MaaFramework 的 AdbController 连接安卓手机（Shizuku/USB 调试）或容器化安卓模拟器。"
        )

    # 2. 推荐视觉模型部署档位
    if online_servers:
        first = online_servers[0]
        vlm_tier = f"reuse_running_local_server ({first['name']})"
        vlm_note = (
            f"检测到本机已运行 {first['name']} ({first['base_url']})，模型列表: {first['models'][:5]}。"
            "可直接将其填入 .env 的 OMLX_BASE_URL 与 OMLX_MODEL。"
        )
    elif is_apple_silicon and (ram_gb or 0) >= 32:
        vlm_tier = "apple_silicon_high_ram_local"
        vlm_note = (
            f"Apple Silicon + {ram_gb}GB 统一内存：推荐本机运行 oMLX + 30B~35B MoE 4-bit VLM "
            "（如 Qwen3/Qwen4-35B-A3B MLX 4-bit），实测常规步骤约 3~5 秒、解谜可开深度思考，96%+ 步骤零 API 费用。"
        )
    elif is_apple_silicon and (ram_gb or 0) >= 16:
        vlm_tier = "apple_silicon_mid_ram_hybrid"
        vlm_note = (
            f"Apple Silicon + {ram_gb}GB 统一内存：推荐本机 oMLX / Ollama 运行 7B~9B 量化 VLM "
            "（如 Qwen2.5-VL-7B / Qwen3-VL-8B），并强烈建议开启 DeepSeek Flash 云端专家兜底复杂教学与解谜。"
        )
    elif gpus and max(g["vram_mb"] for g in gpus) >= 16000:
        vlm_tier = "nvidia_gpu_local"
        vlm_note = (
            f"检测到 NVIDIA GPU ({gpus[0]['name']}, {gpus[0]['vram_mb']}MB VRAM)："
            "推荐通过 vLLM / Ollama / LM Studio 部署本地视觉模型（8B~32B 量化版），并设置 OMLX_SEND_THINKING_KWARG=false（若非 vLLM/oMLX）。"
        )
    elif gpus and max(g["vram_mb"] for g in gpus) >= 8000:
        vlm_tier = "nvidia_gpu_mid_vram_hybrid"
        vlm_note = (
            f"检测到中等显存 GPU ({gpus[0]['name']}, {gpus[0]['vram_mb']}MB VRAM)："
            "推荐 Ollama 运行 7B 级 4-bit VLM + 开启云端 DeepSeek Flash 专家兜底，或直接使用纯云端 OpenAI 兼容 VLM。"
        )
    else:
        vlm_tier = "cloud_vlm_only"
        vlm_note = (
            "未检测到高显存本地加速环境：推荐直接将 OMLX_BASE_URL 指向任意 OpenAI 兼容云端 VLM "
            "（如 OpenRouter / 硅基流动 / 阿里云百炼 Qwen-VL / DeepSeek），并设 OMLX_SEND_THINKING_KWARG=false。"
        )

    return {
        "controller_mode": controller_mode,
        "controller_note": controller_note,
        "vlm_tier": vlm_tier,
        "vlm_note": vlm_note,
    }


def main() -> int:
    """收集环境快照并打印结构化 JSON，供 AI Agent 解析决策。"""
    system = platform.system()
    arch = platform.machine().lower()
    ram_gb = get_ram_gb()
    gpus = detect_nvidia_gpu()
    game_env = detect_mfabd2_and_playcover()

    # 探测 4 个最常见的本地 OpenAI 兼容视觉推理端口
    server_targets = [
        ("oMLX", "http://127.0.0.1:1109/v1"),
        ("Ollama", "http://127.0.0.1:11434/v1"),
        ("LM Studio", "http://127.0.0.1:1234/v1"),
        ("vLLM / LocalAI", "http://127.0.0.1:8000/v1"),
    ]
    local_servers = [probe_openai_endpoint(name, url) for name, url in server_targets]

    # 检查候选 Python 解释器及其已安装依赖
    py_paths: list[str] = []
    for mfa in game_env["mfabd2_installations"]:
        if mfa["embedded_python"]:
            py_paths.append(mfa["embedded_python"])
    if sys.executable and sys.executable not in py_paths:
        py_paths.append(sys.executable)
    which_py = shutil.which("python3")
    if which_py and which_py not in py_paths:
        py_paths.append(which_py)
    python_checks = [probe_python_packages(p) for p in py_paths]

    report = {
        "hardware": {
            "os": system,
            "os_release": platform.release(),
            "arch": arch,
            "is_apple_silicon": system == "Darwin" and arch in ("arm64", "aarch64"),
            "ram_gb": ram_gb,
            "nvidia_gpus": gpus,
        },
        "game_environment": game_env,
        "local_vlm_servers": local_servers,
        "python_runtimes": python_checks,
        "recommendation": build_recommendation(
            system=system,
            arch=arch,
            ram_gb=ram_gb,
            gpus=gpus,
            local_servers=local_servers,
            game_env=game_env,
        ),
    }

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
