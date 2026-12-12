"""接续同一次应用启动中的未完巡查。历史记录只充当台账，动作始终由新帧决定。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from copy import copy
from pathlib import Path
from uuid import UUID

_RUN = re.compile(r"[0-9]{8}_[0-9]{6}(?:_[0-9]{2,6})?")
_MAX_BYTES = 4 * 1024 * 1024  # 与 macOS 收集报告读取上限相同。


def _session():
    """App 为每次启动分配独立 UUID。普通命令行运行没有可供自动接续的会话。"""
    if os.environ.get("BD2_STORY_GUI") != "1":
        return None
    try:
        return UUID(os.environ.get("BD2_COLLECTION_SESSION", "")).hex
    except ValueError:
        return None


def progress_metadata(route, config):
    """供现有 collection.json 一同原子写入。不保存连接地址、密钥或原始会话标识。"""
    identity = [_session(), config.playcover_bundle_id, config.playcover_address,
                str(config.mfabd2_root), config.enable_knowledge_base, route.hunt_chests]
    # 沿用默认玩家的旧热修签名，其他玩家即使在同一次 App 启动内也不可混用。
    profile = getattr(route, "profile", "default")
    if profile != "default":
        identity.append(profile)
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    # 若在重新定位期间又到了步数上限，提示可以保留，但不能算作本轮已验证的章号。
    return {"progress_key": key if not config.dry_run else None, "done": route.done,
            "hunt_chests": route.hunt_chests, "atlas_profile": profile,
            "resume_pack": route.resume_pack if route.pack is None else None}


def _candidates(run_dir, hotfix):
    """热修只认指定的上一个进程。普通接续按 RunLogger 的时间和同秒序号倒序查找。"""
    if hotfix:
        if _RUN.fullmatch(hotfix) and hotfix != run_dir.name:
            yield run_dir.parent / hotfix
        return
    runs = [p for p in run_dir.parent.iterdir() if p != run_dir and _RUN.fullmatch(p.name)]
    yield from sorted(runs, key=lambda p: (p.name[:15], int(p.name[16:] or 0)), reverse=True)


def _read(directory):
    # 不跟随符号链接，不从运行目录之外导入记录。半写入和无效 JSON 不影响新任务。
    path = directory / "collection.json"
    try:
        if directory.is_symlink() or path.is_symlink() or not path.is_file():
            return {}
        with path.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) <= _MAX_BYTES:
            report = json.loads(data)
            if isinstance(report, dict):
                return report
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _pack(value):
    return type(value) is int and 1 <= value <= 20


def _records(route, report):
    # 延迟引用避免 map_collection 在导入该模块时产生循环依赖。
    from map_collection import area_name, valid_counter

    # 使用 Route 自身的默认值和攻略，避免把报告中新添的动作状态无意中带回运行时。
    previous = copy(route)
    previous.records = {}
    for saved in report["areas"]:
        if not isinstance(saved, dict):
            continue
        area, pack = saved.get("area"), saved.get("pack")
        if not area or area_name(area) != area:
            continue
        if route.scope == "current":
            if report.get("physical") and area != report["physical"]:
                continue
            previous.pack = None  # 当前地图以 current:地名作为键，攻略章号仅用于展示。
        else:
            if not _pack(pack) or route.chapter and pack != route.chapter:
                continue
            previous.pack = pack
        row = previous.record(area)
        row["visited"] = saved.get("visited") is True
        row["previewed"] = saved.get("previewed") is True
        if row["visited"] and saved.get("gate") == "lit_on_site":
            row["gate"] = "lit_on_site"
            # 接续仅继承实地确认的数量，不将上一轮坐标还原为可点击的目标。
            previous_count = saved.get("prior_activations", 0)
            activated = saved.get("activated_icons", [])
            if (type(previous_count) is int and 0 <= previous_count <= 32
                    and isinstance(activated, list) and len(activated) <= 32):
                row["prior_activations"] = previous_count + len(activated)
        if type(saved.get("safe_zone")) is bool:
            row["safe_zone"] = saved["safe_zone"]
        if valid_counter(saved.get("chests")):
            row["chests"] = saved["chests"]
            if valid_counter(saved.get("initial_chests")):
                row["initial_chests"] = saved["initial_chests"]
            delta = saved.get("count_increases")
            if type(delta) is int and 0 <= delta <= row["chests"][0]:
                row["count_increases"] = delta
                # 只记已确认开箱的攻略序号。投影缺点时顺序可能错位，宁可重新检查。
                projection = saved.get("guide_projection")
                views = projection.get("views") if isinstance(projection, dict) else None
                found = saved.get("collected_views")
                if (route.hunt_chests and delta and isinstance(views, list) and isinstance(found, list)
                        and len(views) == row["guide_chests"] == row["chests"][1]):
                    indices = [i for i, p in enumerate(views) if p in found]
                    if 0 < len(indices) <= delta:
                        row["prior_collected"] = indices
        # 只保留需要复核的事实。原始图标、头像、轨迹等坐标留在来源报告中。
        pending = saved.get("pending_reason")
        if isinstance(pending, str) and pending:
            row["pending_reason"] = pending[:160]
        elif saved.get("dim_gates"):
            row["pending_reason"] = "上次巡查仍有灰色阵点"
        elif not route.hunt_chests and isinstance(saved.get("map_icons"), list) and isinstance(saved.get("lit_icons"), list):
            confirmed = max(1, len(saved["lit_icons"])) if row["gate"] == "lit_on_site" else 0
            if len(saved["map_icons"]) > confirmed:
                row["pending_reason"] = "上次巡查有阵点未实地核实"
        missed = saved.get("unconfirmed_interactions")
        if type(missed) is int and missed > 0:
            row["unconfirmed_interactions"] = min(2, missed)
        elif row["count_increases"] and pending == "箱体未确认拾取，先复查其他位置":
            # 旧版计数已增加但未撤下木箱误报。
            row["pending_reason"] = ""
    return previous.records


def restore_progress(route, run_dir, config):
    """在新 Route 上恢复可核对的证据，返回来源目录名。缺少相同配置记录时从头开始。"""
    hotfix = os.environ.pop("_BD2_HOTFIX_FROM", "")
    if config.dry_run or not hotfix and (route.scope == "current" or not _session()):
        return None
    key = progress_metadata(route, config)["progress_key"]
    try:
        for directory in _candidates(Path(run_dir), hotfix):
            report = _read(directory)
            if (report.get("progress_key") != key or report.get("dry_run") is not False
                    or report.get("scope") != route.scope or report.get("chapter") != route.chapter
                    or type(report.get("chapter")) is not type(route.chapter)
                    or report.get("survey") is not route.survey or report.get("field_chests") is not route.chests):
                continue
            # 最近一次已结束就是新巡查的边界，不能继续向前找到更早的中断记录。
            scanned = report.get("scanned_packs")
            if (report.get("done") is not False or not isinstance(report.get("areas"), list)
                    or not isinstance(scanned, list) or not all(_pack(n) for n in scanned)
                    or len(set(scanned)) == 20 or route.scope != "all" and scanned):
                return None
            route.records = _records(route, report)
            route.scanned = set(scanned)
            if route.hunt_chests and route.scope == "all":
                # 旧报告的 scanned_packs 只代表翻完页面。重新排入缺箱章节，不能用翻页替代实地收集。
                missed = {n for n in route.scanned if route.missing_chests(n)}
                route.scanned.difference_update(missed)
                for field, group in (("deferred_packs", route.deferred), ("revisit_packs", route.revisit)):
                    values = report.get(field, [])
                    if isinstance(values, list):
                        group.update(n for n in values if _pack(n) and n not in route.scanned)
                route.revisit.update(missed)
                route.revisit.difference_update(route.deferred)
                # 初版没有检查总览外塔层，且可能漏读洞穴神殿的红剑。升级后只补排一次，
                # 后续热更新继续尊重实机已确认的暂缓，其他章节保持原状态。
                if hotfix and report.get("exit_revision") is None:
                    route.retry_exits = route.deferred.intersection({6, 7})
                elif hotfix and report.get("exit_revision") == 2 and 7 in route.deferred:
                    # 旧版在回城出口内出生时会跳过洞穴神殿。只补排未能走出第一步的缺箱记录。
                    cave = next((r for r in report["areas"] if isinstance(r, dict)
                                 and r.get("pack") == 7 and r.get("area") == "洞穴神殿"), {})
                    if cave.get("visited") and cave.get("track") == [] and route.missing_chests(7):
                        route.retry_exits.add(7)
                if hotfix and report.get("exit_revision") == 3 and 9 in route.deferred:
                    # 旧版把后段入口当成死路，且未核对北面矿山。本章结束后补查一次。
                    route.retry_exits.add(9)
                if hotfix and report.get("exit_revision") in (4, 5) and 11 in route.deferred:
                    # 旧版可能错过城门出口、隐藏控制室或城下镇东南角的遮挡箱位。升级后仅补排一次。
                    route.retry_exits.add(11)
                if hotfix and report.get("exit_revision") == 6 and 15 in route.deferred and route.missing_chests(15):
                    # 首次识别血刻印房间后，本章跑完再回去补查。后续重载不重复排队。
                    route.retry_exits.add(15)
                if hotfix and report.get("exit_revision") in (7, 8, 9, 10, 11) and 17 in route.deferred and route.missing_chests(17):
                    # 修复祭坛门口折返后，在当前章节完成时补查试炼之路。
                    route.retry_exits.add(17)
            # 章号只是供重新定位时核对的线索。绝不设置 pack、physical、phase 或确认凭据。
            hint = report.get("current_pack")
            if hint is None:
                hint = report.get("resume_pack")
            if (_pack(hint) and hint not in route.scanned
                    and (route.scope == "all" or route.chapter == hint)):
                route.resume_pack = hint
            return directory.name
    except OSError:
        # 日志目录不可枚举时，本次任务仍可按正常流程重新定位。
        pass
    return None
