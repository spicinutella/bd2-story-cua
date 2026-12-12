"""只读复用 MFABD2 原生导航识别节点。不给日常任务图派发操作或写入标记。"""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from pathlib import Path
import json
import re

_FOOT = "Collect_TeleporCircle_OnFoot_"
_SOURCES = {
    "Collect_TeleportRecall": {
        "gate": _FOOT + "TPIco", "gate_menu": _FOOT + "TPIcoCk_IntSubMenu",
        "left": "Rec_NavMap_Lift", "right": "Rec_NavMap_Right",
        "moving": "Rec_SandBox_Moveing_Tpl", "moving_text": "Rec_SandBox_Moveing_Ocr",
        "title": _FOOT + "NviMap_IsSafeArea", "footer": _FOOT + "NviMap",
        "waypoint": "Collect_WayPoint_Open_Tpl", "board": "Collect_WayPoint_Board",
        "travel": "Collect_IM_Move_MGS",
    },
    "Global": {"field": "Rec_SandBox_Run_Tpl", "loading_transition": "Rec_<Global_WaitingForLoading>_01",
               "loading_full": "Rec_<Global_WaitingForLoading>_02", "loading_dark": "Rec_<Global_WaitingForLoading>_03"},
    "Battle": {"large_minimap": "QuickHunt_MIniMap_locErr"},
    "Collect_Navigation": {"hand": "Collect_TeleporCircle_Ico_Enter", "ground": "Collect_FindTeleporCircle"},
    "Collect_Launcher": {"tab": "Collect_QuickCart_SelectType_StoryPack", "frames": "Rec_Collect_PackFrames_Tpl"},
}
_DELAYS = {"collect_minimap": _FOOT + "ToNavMap", "collect_gate": _FOOT + "TPIco_Click",
           "collect_gate_menu": _FOOT + "TPIcoCk_IntSubMenu",
           "collect_waypoint": "Collect_WayPoint_Open_Tpl", "collect_board": "Collect_WayPoint_Board",
           "collect_travel": "Collect_IM_Move_MGS"}
_FIELDS = ("recognition", "roi", "template", "expected", "green_mask", "threshold", "count", "ratio")


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def _roi(value):
    if not isinstance(value, list) or len(value) != 4 or not all(type(i) is int and i >= 0 for i in value):
        return False
    x, y, w, h = value
    return 0 < w <= 1280-x and 0 < h <= 720-y


@lru_cache(maxsize=4)
def navigation(image_dir: Path):
    """Maa 自己解析默认值和参数类型。仅保留识别字段，忽略动作、锚点和后继任务。"""
    if not isinstance(image_dir, Path):
        return {}, {}
    pipeline = image_dir.parent / "pipeline"
    rules, delays = {}, {}
    for filename, names in _SOURCES.items():
        nodes = _read(pipeline / (filename + ".json"))
        if filename == "Collect_TeleportRecall":
            for key, name in _DELAYS.items():
                node = nodes.get(name)
                ms = node.get("post_delay") if isinstance(node, dict) else None
                if type(ms) is int and 0 <= ms <= 5000:
                    delays[key] = ms / 1000
            arrived = nodes.get("Collect_WayPoint_Arrived")
            settle = arrived.get("pre_delay") if isinstance(arrived, dict) else None
            if "collect_board" in delays and type(settle) is int and 0 < settle <= 3000:
                delays["collect_board"] += settle / 1000
        if filename == "Collect_Launcher":
            names = dict(names)
            # 原日常脚本通过动态锚点选择卡框。这里在卡带栏搜索封面，排除未识别的卡种。
            for name in nodes:
                if match := re.fullmatch(r"Collect_Pack_Story_([1-9]|1[0-9]|20)", name):
                    names["pack" + match[1]] = name
        for key, name in names.items():
            node = nodes.get(name)
            if not isinstance(node, dict) or node.get("recognition") not in ("TemplateMatch", "FeatureMatch", "OCR"):
                continue
            params = {k: node[k] for k in _FIELDS if k in node}
            if key.startswith("pack"):
                params["roi"] = rules.get("frames", {}).get("roi")
            if key != "ground" and not _roi(params.get("roi")):
                continue
            templates = params.get("template", [])
            # MFABD2 同时使用单文件名和文件名列表，转换后仍逐个检查路径。
            if isinstance(templates, str):
                templates = params["template"] = [templates]
            if not isinstance(templates, list) or not all(isinstance(t, str) and t.endswith(".png")
                    and not Path(t).is_absolute() and ".." not in Path(t).parts for t in templates):
                continue
            rules[key] = params
    if not rules:
        return {}, delays
    try:
        from maa.resource import Resource
        resource = Resource()
        if resource.override_pipeline(rules):
            return {k: resource.get_node_object(k).recognition for k in rules}, delays
    except (ImportError, AttributeError, TypeError, ValueError, RuntimeError):
        pass
    return {}, delays


def recognition(fast, key, minimum=0.0):
    """返回调用方可安全调整的副本，保留 MFABD2 更严格的阈值。"""
    rule = navigation(fast.image_dir)[0].get(key)
    if not rule:
        return None
    param = rule.param
    if isinstance(getattr(param, "threshold", None), list):
        param = replace(param, threshold=[max(t, minimum) for t in param.threshold], order_by="Score")
    elif hasattr(param, "threshold"):
        param = replace(param, threshold=max(param.threshold, minimum))
    return replace(rule, param=param)


def match_node(fast, img, key, minimum=0.0):
    rule = recognition(fast, key, minimum)
    return fast._recognize(img, rule.type, rule.param) if rule else None
