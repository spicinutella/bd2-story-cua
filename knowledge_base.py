"""
knowledge_base.py — 《棕色尘埃2》本地主线解谜攻略资料库检索与自动沉淀模块。

设计目标：
1. 零外部数据库依赖：直接加载开源友好的 `knowledge/story_puzzles.json`（随 Git 分享）
   以及个人运行期自动积累的 `knowledge/learned_puzzles.json`（被 .gitignore 忽略）；
2. 毫秒级关键词匹配：根据本地 OCR 识别到的右上角主线任务文字，或模型思考内容，
   在开始试错前就将对应的机关解法、密码或卡点排查步骤注入上下文；
3. 自动沉淀（Self-Growing）：当 DeepSeek 联网查到新关卡攻略时自动写入 `learned_puzzles.json`，
   方便后续复用或人工审核后提 PR 合并到主库。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional


@dataclass
class PuzzleEntry:
    """单条本地攻略记录。"""

    id: str
    pack: str
    puzzle_type: str
    keywords: list[str]
    solution: str
    verified: bool = True
    source: str = "builtin"  # "builtin" | "learned"


class StoryKnowledgeBase:
    """
    BD2 全章节主线解谜与密码知识库管理器。
    """

    def __init__(
        self,
        builtin_path: Path,
        learned_path: Optional[Path] = None,
    ) -> None:
        self.builtin_path = builtin_path
        self.learned_path = learned_path or (builtin_path.parent / "learned_puzzles.json")
        self.entries: list[PuzzleEntry] = []
        self.reload()

    def _load_file(self, path: Path, source: str) -> list[PuzzleEntry]:
        """从单个 JSON 文件安全加载条目列表。"""
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return []

        items = raw.get("entries", []) if isinstance(raw, dict) else []
        loaded: list[PuzzleEntry] = []
        for obj in items:
            if not isinstance(obj, dict):
                continue
            keywords = [str(k).strip() for k in (obj.get("keywords") or []) if str(k).strip()]
            solution = str(obj.get("solution", "")).strip()
            if not keywords or not solution:
                continue
            loaded.append(
                PuzzleEntry(
                    id=str(obj.get("id", f"{source}_{len(loaded)+1}")),
                    pack=str(obj.get("pack", "未分类")),
                    puzzle_type=str(obj.get("puzzle_type", "general")),
                    keywords=keywords,
                    solution=solution,
                    verified=bool(obj.get("verified", source == "builtin")),
                    source=source,
                )
            )
        return loaded

    def reload(self) -> int:
        """重新加载内置攻略库与本地沉淀库，返回总条目数。"""
        builtin = self._load_file(self.builtin_path, source="builtin")
        learned = self._load_file(self.learned_path, source="learned")
        self.entries = builtin + learned
        return len(self.entries)

    @property
    def stats(self) -> tuple[int, int]:
        """返回 (内置条目数, 本地沉淀条目数)。"""
        n_builtin = sum(1 for e in self.entries if e.source == "builtin")
        n_learned = sum(1 for e in self.entries if e.source == "learned")
        return n_builtin, n_learned

    def lookup(
        self,
        quest_text: str,
        extra_text: str = "",
        max_results: int = 2,
    ) -> list[PuzzleEntry]:
        """
        根据右上角主线任务文字（及可选的模型描述文本）检索最相关的攻略条目。

        评分规则：
        - 命中关键词长度越长、命中数量越多，得分越高；
        - 命中来自 `quest_text`（右上角主线标题）权重高于 `extra_text`；
        - 已验证条目（verified=True）略微优先于未审核条目。
        """
        q_norm = (quest_text or "").strip().lower()
        e_norm = (extra_text or "").strip().lower()
        if not q_norm and not e_norm:
            return []

        scored: list[tuple[float, PuzzleEntry]] = []
        for entry in self.entries:
            # 旧版会把战斗按钮坐标存成攻略。保留本地原文供审核，实时识别时不沿用旧坐标。
            if entry.source == "learned" and not entry.verified and (
                entry.puzzle_type in ("battle_prep", "battle_running", "battle_result")
                or (entry.puzzle_type == "popup" and "领取探索" in entry.solution)
            ):
                continue
            score = 0.0
            for kw in entry.keywords:
                kw_l = kw.lower()
                if not kw_l:
                    continue
                # 主线任务名直接命中给高分；忽略过短单字防止误匹配
                if len(kw_l) >= 2 and kw_l in q_norm:
                    score += 3.0 + min(len(kw_l), 8) * 0.4
                elif len(kw_l) >= 2 and kw_l in e_norm:
                    score += 1.5 + min(len(kw_l), 8) * 0.2

            if score > 0:
                if entry.verified:
                    score += 0.5
                scored.append((score, entry))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [entry for _, entry in scored[:max_results]]

    @staticmethod
    def format_entries(entries: Iterable[PuzzleEntry], max_chars: int = 800) -> str:
        """将命中的攻略条目格式化为简洁文本，直接喂入视觉模型的 guide_notes。"""
        lines = []
        for entry in entries:
            tag = "内置攻略" if entry.source == "builtin" else "历史沉淀"
            lines.append(f"[{tag} · {entry.pack}] {entry.solution}")
        text = "\n".join(lines).strip()
        return text[:max_chars]

    def record_learned(
        self,
        quest_title: str,
        solution: str,
        puzzle_type: str = "puzzle",
    ) -> bool:
        """
        将 DeepSeek 新查到的有效攻略自动沉淀到 `knowledge/learned_puzzles.json`，
        去重避免重复写入同一条任务记录。返回 True 表示新增成功。
        """
        clean_title = (quest_title or "").strip()
        clean_sol = (solution or "").strip()[:500]
        if len(clean_title) < 2 or len(clean_sol) < 12:
            return False

        # 若相同任务关键词已存在且内容重复，不重复追加
        for existing in self.entries:
            if clean_title in existing.keywords and existing.solution == clean_sol:
                return False

        # 读取已有 learned 文件
        data = {
            "schema_version": 1,
            "description": "运行期通过 DeepSeek 联网自动沉淀的本地攻略草稿（已 gitignore，可审核后合入 story_puzzles.json）",
            "entries": [],
        }
        if self.learned_path.exists():
            try:
                loaded = json.loads(self.learned_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("entries"), list):
                    data = loaded
            except Exception:  # noqa: BLE001
                pass

        ts_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        new_obj = {
            "id": f"learned_{ts_id}",
            "pack": f"自动沉淀 · {clean_title[:24]}",
            "puzzle_type": puzzle_type,
            "keywords": [clean_title[:32]],
            "solution": clean_sol,
            "verified": False,
        }
        data["entries"].append(new_obj)
        self.learned_path.parent.mkdir(parents=True, exist_ok=True)
        self.learned_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        self.reload()
        return True
