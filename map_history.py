"""从 MFABD2 近期本地 OCR 日志提取值得复查的地图。历史提示不代表当前进度。"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path


# 采集后常接着执行数项日常，单个轮换日志可接近 100 MiB。
_MAX_BYTES = 384 * 1024 * 1024
_MAX_LOGS = 8
_MAX_LINE = 64 * 1024
_MAGIC = "魔法".encode()
_STAMP = re.compile(rb"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d{1,6})?)\]")
_NO_GATE = re.compile(r"[没沒]有已(?:激活|啟用|啓用)的魔法[阵陣][。.！!]?")
_AREA = re.compile(
    r"(?:[战戰][斗鬥](?:[IVX]+|[0-9]+)?|安全|狩[猎獵][场場])"
    r"([\u3400-\u9fff][\u3400-\u9fff0-9A-Za-z·-]{1,31})"
)


def _area_in_frame(items) -> str:
    # 同帧、同一传送面板。不能把上一张地图名与下一张的未激活提示拼在一起。
    if not isinstance(items, list):
        return ""
    panel = notice = False
    areas = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            continue
        score, box = item.get("score"), item.get("box")
        if type(score) not in (int, float) or not 0.8 <= score <= 1:
            continue
        if not isinstance(box, list) or len(box) != 4 or not all(type(n) is int for n in box):
            continue
        x, y, w, h = box
        if w <= 0 or h <= 0:
            continue
        x, y = x + w / 2, y + h / 2
        text = "".join(unicodedata.normalize("NFKC", item["text"]).split())
        if 128 <= x <= 457 and 13 <= y <= 68 and text in ("移动魔法阵", "移動魔法陣"):
            panel = True
        elif 511 <= x <= 773 and 577 <= y < 622 and _NO_GATE.fullmatch(text):
            notice = True
        elif 408 <= x <= 874 and 622 <= y <= 669:
            match = _AREA.fullmatch(text)
            if match and not match[1].startswith(("未知", "未命名", "不明", "地圖名", "地图名")):
                areas.add(match[1])
    return areas.pop() if panel and notice and len(areas) == 1 else ""


def missing_gates(mfabd2_root: Path) -> dict[str, str]:
    """返回区域名及最近一次明确未激活提示的日志时间。缺日志时返回空字典。"""
    logs = []
    try:
        for path in (mfabd2_root / "debug").glob("maafw*.log"):
            try:
                if path.is_file() and not path.is_symlink():
                    logs.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue  # MFABD2 可能正在轮换日志。
    except OSError:
        return {}

    remaining = _MAX_BYTES
    hints = {}
    for _, path in sorted(logs, reverse=True)[:_MAX_LOGS]:
        if not remaining:
            break
        try:
            with path.open("rb") as source:
                end = source.seek(0, 2)
                budget = min(end, remaining)
                source.seek(end - budget)
                remaining -= budget
                while budget:
                    line = source.readline(min(_MAX_LINE, budget))
                    if not line:
                        break
                    budget -= len(line)
                    if _MAGIC not in line or b"[all_results_=" not in line:
                        continue
                    stamp_match = _STAMP.match(line)
                    if not stamp_match:
                        continue
                    try:
                        stamp = stamp_match[1].decode("ascii")
                        datetime.fromisoformat(stamp)
                        raw = line.partition(b"[all_results_=")[2]
                        results, _ = json.JSONDecoder().raw_decode(raw.decode("utf-8"))
                    except (ValueError, RecursionError):
                        continue
                    area = _area_in_frame(results)
                    if area:
                        hints[area] = max(hints.get(area, ""), stamp)
        except OSError:
            continue
    return hints
