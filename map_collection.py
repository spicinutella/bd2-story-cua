"""地图补收。识别器提供当前帧证据，只有这里的白名单能产生动作。"""
from __future__ import annotations

import json
import math
import os
import re
import time
import unicodedata
from copy import deepcopy
from datetime import datetime
from pathlib import Path

import numpy as np

from config import ActionDecision
from guardrails import compute_frame_mse, _minimap_roads, minimap_displacement
from map_history import missing_gates
from map_path import plan_walk, continue_segment
from map_chests import field_targets, lock_action, market_rim, model_chest_supported, snow_lock, tavern_paving
from brun_exit import BRUN_EXIT_POINTS, brun_exit_step
from map_encounter import encounter
from map_exits import covered_trial_exit, extra_exits, trial_door, trial_skirt
from map_landmarks import activated_near_player, locate_player
from guide_alignment import extra_guides
from map_progress import progress_metadata, restore_progress
from map_survey import AtlasSession, map_fingerprint
from map_shelf_vision import shelf_still, verified_packs
from treasure_atlas import TITLE_FIXES, TreasureAtlas
from map_tour import castle_approach, departure_plan, map_targets, itinerary, merge_gates, mine_approach
from map_gate_prompt import forest_circle
from map_mine import castle_door, mine_door, mine_player, mine_step
from map_vision import observe, _center, _nearby_glow, travel_dialog, auto_move_dialog, route_banner
from mfabd2_navigation import navigation, match_node

GUIDE = Path(__file__).resolve().parent / "knowledge" / "map_collection.json"
# 整幅画面归一化坐标。地图图标与箱庭落点使用不同坐标系，绝不相互套用。
REGIONS = {
    "minimap": (80, 95, 212, 320), "pack_button": (391, 863, 475, 955),
    "story_tab": (360, 663, 570, 767), "pack": (39, 798, 961, 878),
    "left": (103, 411, 197, 557), "right": (470, 408, 575, 558),
    "back": (63, 22, 131, 92), "gate": (150, 100, 500, 840),
    "gate_menu": (106, 121, 506, 803), "hand": (644, 735, 715, 835),
    "put_down": (679, 781, 686, 789),
    "mine_door": (470, 110, 790, 550),
    "castle_door": (300, 175, 602, 528),
    "trial_door": (94, 590, 395, 860),
    "walk": (270, 245, 716, 725), "chest": (32, 150, 927, 839),
    "reward": (885, 785, 915, 815),
    "waypoint": (129, 69, 278, 153), "board": (193, 83, 363, 693),
    "circle": (270, 150, 719, 725),
    "travel": (540, 606, 615, 649),
    "edge_chest": (9, 470, 15, 805),
    "leave": (864, 902, 895, 940),
}
FIELD_PROMPT = (
    "field只报：minimap左上圆地图中心，pack_button底部卡带播放图标，moving自动移动中，"
    "hand右下亮起的手掌(不是脚、感叹号)，lit_gate脚下发蓝绿光的固定魔法阵，"
    "dark_gate脚下未亮的固定魔法阵，gate_ground视野内未亮传送阵中心，"
    "chest只找闭合、有锁和白色高亮轮廓的可互动宝箱(排除装饰和已开箱)，"
    "near_chest人物正贴此箱。带坐标字段外均为布尔值。仅在请求走位时给walk，"
    "参考小地图与攻略选择靠近目标方向的一小步可通行空地，避开NPC、敌人、出口、控件。"
)
MAP_PROMPT = (
    "map只报：area顶部确切地区名(不含战斗编号、怪物属性)。"
)
BACK = (107, 56)


def area_name(value):
    if not isinstance(value, str):
        return ""
    s = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))
    s = re.split(r"出现|出現|推薦|推荐|\|", s)[0]
    s = re.sub(r"^([战戰][斗鬥][IΙVX0-9]*|安全[区區]?|狩[猎獵][场場])", "", s)
    # 标题可能被拆成多个框，遗留在中文地名之前的战斗编号不属于地名。
    s = re.sub(r"^[IΙVX]{1,4}(?=[\u3400-\u9fff])", "", s)
    s = re.sub(r"(第\d+[层層])[层層]+", r"\1", s)
    return s if 2 <= len(s) <= 32 and re.search(r"[\u3400-\u9fff]", s) else ""


def guide_for(packs, pack_id, area):
    """长名称优先，避免将森林深处与森林的路线混用。"""
    found = []
    for pack in packs:
        if pack_id and pack["id"] != pack_id:
            continue
        for entry in pack.get("areas", []) + pack.get("towns", []):
            for label in [entry["name"], *entry.get("aliases", [])]:
                label = area_name(label)
                if label and (label == area or pack_id and (area.endswith(label) or area.startswith(label))):
                    found.append(((label == area, len(label)), pack, entry))
    if not found:
        if area in extra_guides():
            source = extra_guides()[area]
            pack = next((p for p in packs if p["id"] == source["pack"] and pack_id in (None, p["id"])), None)
            if pack:
                return pack, {"name": area, "source": source["source"], "chests": len(source["views"])}
        return None, {}
    found.sort(key=lambda x: x[0], reverse=True)
    if len(found) > 1 and found[0][0] == found[1][0] and found[0][2] != found[1][2]:
        return None, {}
    return found[0][1:]


def stable_title(route, obs):
    """给已知标题去掉紧跟的难度或表情误字。楼层、深处等真分区保留原名。"""
    name = area_name(obs.get("area"))
    pack = route.pack or route.resume_pack
    if not (route.atlas_mode and name):
        return name
    name = TITLE_FIXES.get((pack, name), name)
    _, guide = guide_for(route.packs, pack, name)
    labels = [guide.get("name", ""), *guide.get("aliases", [])]
    if name in labels:
        return guide["name"]
    for label in labels:
        if label and re.fullmatch(re.escape(label) + r"(?:音|普|通|良好|成|普通|晋通)", name):
            return guide["name"]
    # 无攻略地区也能通过同章同页核对，不能仅按名称的前几个字合并标题。
    for row in route.records.values():
        if (row["pack"] == pack and obs.get("page") and row.get("page") == obs["page"]
                and row.get("pages") == obs.get("pages")
                and re.fullmatch(re.escape(row["area"]) + r"(?:音|普|通|良好|成)", name)):
            return row["area"]
    return name


def point(value, region):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    if not all(type(n) in (int, float) and math.isfinite(n) for n in value):
        return None
    x, y = value
    x1, y1, x2, y2 = REGIONS[region]
    if x1 <= x <= x2 and y1 <= y <= y2:
        if region == "chest" and ((x < 270 and y < 460) or (x > 739 and y < 510)
                                  or (x > 626 and y > 536)):
            return None
        return x, y
    return None


def valid_counter(pair):
    return (isinstance(pair, (tuple, list)) and len(pair) == 2
            and all(type(i) is int for i in pair) and 0 < pair[1] <= 99 and 0 <= pair[0] <= pair[1])


def map_distance(a, b):
    """地图图标的大小以标准画面的像素为准。"""
    return math.hypot(1.28*(a[0]-b[0]), .72*(a[1]-b[1]))


def leg_track(row, obs):
    """走出死胡同时会沿来路折返。防卡死只比较前往同一目标的移动，覆盖率仍看全程。"""
    track = row.get("track", [])
    if not obs.get("itinerary"):
        return track
    current = obs["itinerary"][0]
    previous = row.get("leg_target")
    same = (previous and previous["kind"] == current["kind"]
            and map_distance(previous["point"], current["point"]) <= 6)
    obs["leg_target"] = current
    obs["leg_start"] = row.get("leg_start", 0) if same else len(track)
    return track[obs["leg_start"]:]


def pending_gates(obs, row, lit=False):
    """头像会遮住灰阵。在同一张地图、同一角色附近临时保留被挡住的目标。"""
    player = obs.get("player")
    gates = list(obs.get("dim_gates", []))
    visible = obs.get("gates") or ([obs["gate"]] if obs.get("gate") else [])
    if player and not lit:
        for old in row.get("dim_gates", []):
            if map_distance(player, old) <= 31 and all(map_distance(old, g) > 12 for g in gates + list(visible)):
                gates.append(old)
    return gates


def pack_targets(fast, img):
    """按封面匹配，不能假定排序固定。剔除灰暗卡、裁切卡和同位置的歧义匹配。"""
    if not fast._templates_ready:
        return {}
    candidates = {}
    for n in range(1, 21):
        hit = match_node(fast, img, f"pack{n}", .83)
        if hit:
            x, y, w, h = hit.box
            center = ((x+w/2)*1000/1280, (y+h/2)*1000/720)
            if point(center, "pack") and np.percentile(img[y:y+h, x:x+w].max(axis=2), 95) > 160:
                candidates[n] = center
    return {n: xy for n, xy in candidates.items()
            if all(m == n or abs(xy[0] - other[0]) > 65 for m, other in candidates.items())}


def mfabd2_active(root):
    """近期仍有另一套 Maa 在向游戏派发输入时，暂停本轮，避免双控。"""
    now = time.time()
    log = root / "debug" / "maafw.log"
    try:
        recent = log.exists() and now - log.stat().st_mtime <= 20
        # 日常任务在盘点或加载时可能好几秒没有点击，不能仅靠触控间隔认定空闲。
        today = datetime.now().strftime("log-%Y%m%d.log")
        app_log = root / "logs" / today
        if app_log.is_file() and (recent or now - app_log.stat().st_mtime <= 300):
            with app_log.open("rb") as fp:
                fp.seek(max(0, fp.seek(0, 2) - 2_097_152))
                data = fp.read()
            start = data.rfind(">>> 任务 启动任务开始".encode())
            end = data.rfind(">>> 任务 启动任务完成".encode())
            if start > end:
                return True
        if not recent:
            return False
        with log.open("rb") as fp:
            fp.seek(max(0, fp.seek(0, 2) - 1_048_576))
            for line in reversed(fp.read().splitlines()):
                if b"[msg=Node.Action.Succeeded]" not in line:
                    continue
                if re.search(rb'"action":"(?:Click|Swipe|LongPress)"', line):
                    return now - datetime.fromisoformat(line[1:24].decode("ascii")).timestamp() <= 10
    except (OSError, ValueError):
        pass
    return False


def pause(message):
    return ActionDecision(scene="collection", source="guardrail", action="pause_for_human",
                          thought=message, pause_reason=message)


def wait(message, rule="collection_wait"):
    return ActionDecision(scene="collection", source="fast_path", action="wait", confidence=1,
                          thought=message, fast_path_rule=rule, wait_sec=.65)


def local_board(fast, img, minimap):
    """沿用 MFABD2 的告示板标签与范围，适配大号地图右移的菜单。"""
    node = navigation(fast.image_dir)[0].get("board")
    if not node:
        return None
    x, y, w, h = node.param.roi
    if minimap and minimap[0] > 150:
        w += 100
    lines = fast._ocr_lines(img, (x, y, w, h))
    boards = [i for i in lines if i.score >= .92 and i.text.strip() in node.param.expected
              and i.text.strip() in ("探索告示板", "任務布告欄")]
    siblings = [i for i in lines if i.score >= .9 and i.text.strip() in
                ("旅馆", "旅館", "酒馆", "酒館", "商店", "狩猎场", "狩獵場")]
    if len(boards) == 1 and len({i.text for i in siblings}) >= 2:
        return _center(boards[0])
    return None


def _confirmed_scene(model, scene):
    """模型须和本地场景一致。空回复和布尔类型的置信度均不算证据。"""
    confidence = model.get("confidence") if isinstance(model, dict) else None
    return (type(confidence) in (float, int) and .84 <= confidence <= 1
            and scene in ("field", "map") and model.get("scene") == scene)


def _inspect_target(client, expert, pil, prompt, scene, route, timings, *, check_chest=None):
    """只在主模型认不准当前场景或寻宝目标时，才让专家独立观察这一帧。"""
    started = time.perf_counter()
    try:
        model = client.inspect_map(pil, prompt)
    except Exception:
        model = None
    if timings is not None:
        timings["local_vlm_sec"] = time.perf_counter() - started
    if not isinstance(model, dict):
        model = {}
    confirmed = _confirmed_scene(model, scene)
    # 不能用第二次推理推翻明确的战斗、遮挡、消费或其他场景判定。
    if (not route.hunt_chests or expert is None or scene not in ("field", "map")
            or model.get("scene") not in (None, "", "unknown", scene)
            or model.get("action") == "pause_for_human"):
        return model, False
    if confirmed:
        if scene == "map" and area_name(model.get("area")):
            return model, False
        if check_chest is not None:
            # 攻略点只核实箱体。主模型给出的地面走位或普通木箱不能当成找到目标。
            if point(model.get("chest"), "chest") and model_chest_supported(check_chest, model["chest"]):
                return model, False
        elif scene == "field" and (route.phase != "search" or point(model.get("chest"), "chest")
                                   or point(model.get("walk"), "walk")):
            return model, False
    # 客户端自行检查冷却与额度。只有实际发出请求时才在回放中计入专家参与。
    before = expert.expert_calls
    started = time.perf_counter()
    review = expert.inspect_map(pil, prompt)
    consulted = expert.expert_calls > before
    if timings is not None and consulted:
        timings["expert_sec"] = time.perf_counter() - started
    if review is None and not consulted:
        return model, False
    # 如果已送审却未得到可用的观察结果，交回暂停分支，不能继续用有疑问的坐标。
    return review, True


def inspect_frame(fast, client, pil, bgr, route, *, expert=None, timings=None):
    obs = observe(fast, bgr)
    scene = obs["scene"]
    if scene == "map" and obs.get("area") and route.atlas_mode:
        obs["area"] = stable_title(route, obs)
    review = False
    if scene == "unknown" and fast and fast._ready:
        img = fast._template_frame(bgr)
        travel = travel_dialog(fast, img) or auto_move_dialog(fast, img)
        if travel:
            return {"scene": "travel", "confirm": travel}
        # 只接续已经在自动进行的战斗，绝不发起战斗、复活或购买。
        if not route.survey and route.scan is None:
            result = encounter(fast, img)
            if result:
                return result
            # 仅借用双图标识别结果。寻宝途中被剧情打断时不派发跳过、选项或自动播放按键。
            if (route.hunt_chests and route.physical and route.phase in
                    ("verify", "survey_walk", "search", "approach", "navigate", "cross")
                    and fast._story_skip(img) is not None):
                return {"scene": "story_interruption"}
    if scene == "field" and not route.hunt_chests and not obs.get("moving") and (route.phase == "list" or route.scope == "current"
                                                       and route.needs_relocation()):
        # 技术暂停时列表可能已展开。只接受本区告示板，不点商店、旅馆或狩猎场。
        board = local_board(fast, fast._template_frame(bgr), obs.get("minimap"))
        if board:
            return {"scene": "list", "board": board}
        if route.phase == "list":
            return {"scene": "blocked", "reason": "寻路列表中未确认本区探索告示板，不选择其他目的地。"}
    if scene == "unknown" and (route.phase == "approach" or route.phase == "verify" and route.verify_chest):
        reward = fast.reward_action(bgr)
        if reward and reward.fast_path_rule == "reward_dismiss":
            return {"scene": "chest_reward", "reward": [reward.x, reward.y]}
    if scene in ("loading", "blocked", "teleport", "unknown", "home", "carrying"):
        return obs
    img = fast._template_frame(bgr)
    if scene == "packs":
        if obs.get("story_selected"):
            obs["targets"] = pack_targets(fast, img)
            if route.atlas_mode:
                obs["targets"], obs["active_pack"] = verified_packs(fast, img, obs["targets"])
        return obs
    if scene == "field":
        if route.scan is not None:
            # 盘点时只依赖本地识别的开图和卡带按钮，禁止场景交互与寻路。
            return obs
        if route.phase in ("mine_door", "castle_door", "trial_door"):
            # 白门点击必须由当前实景授权，不能把大地图坐标直接传给控制器。
            if obs.get("minimap") and not obs.get("moving"):
                detector = {"mine_door": mine_door, "castle_door": castle_door, "trial_door": trial_door}[route.phase]
                obs[route.phase] = detector(img)
            return obs
        if route.phase == "sewer_entry":
            # 仅在布伦城实景中重新辨认路口。没有地标时返回地图核验，模型不能填入点击坐标。
            if obs.get("minimap") and not obs.get("moving"):
                obs["exit_step"] = brun_exit_step(img)
            return obs
        if route.phase == "waypoint":
            hit = match_node(fast, img, "waypoint", .82)
            if hit:
                obs["waypoint"] = _center(hit)
            return obs
        if route.phase in ("search", "navigate", "approach", "survey_walk", "inspect_gate") or route.after_walk:
            # 只有本地图案识别能授权窄边缘的箱体落点。模型始终使用原有区域。
            clues = field_targets(fast, img)
            if (route.pack == 17 and route.physical == "试炼之路" and route.atlas_mode and route.hunt_chests
                    and route.phase in ("search", "survey_walk", "verify") and "试炼之路" in route.pending_areas
                    and obs.get("minimap") and not obs.get("moving") and not obs.get("hand")):
                row = route.record(route.physical)
                if (row.get("last_player") and map_distance(row["last_player"], [362.5,511.1]) <= 22
                        and 2 not in row.get("prior_collected", []) and row.get("skirt_steps", 0) < 2
                        and route.needs_search(row) and (ground := trial_skirt(img))):
                    obs["trial_ground"] = ground
                    return obs
            if (route.hunt_chests and route.atlas_mode and route.chests and route.physical
                    and obs.get("minimap") and not obs.get("moving")
                    # 阵旁可能就是攻略箱位。去阵途中只允许明确锁孔，仍排除手掌和阵心。
                    and (not route.walking_to_gate or lock_action(img))
                    and not any(obs.get(k) or clues.get(k) for k in ("lit_gate", "dark_gate", "hand", "possible_gate"))):
                row = route.record(route.physical)
                count, player = row.get("chests"), row.get("last_player")
                views = (row.get("guide_projection") or {}).get("views", [])
                if (valid_counter(count) and count[0] < count[1] and player and views
                        and row.get("unconfirmed_interactions", 0) < 2):
                    # 刚走近已确认缺箱的攻略点。箱体被队员遮住时，仅允许实际的锁孔按钮。
                    if any(map_distance(player, v) <= 22 for v in views if v not in row.get("collected_views", [])):
                        button = lock_action(img)
                        if button:
                            obs["chest_lock"] = button
                            return obs
                    if (route.pack == 11 and route.physical == "城下镇" and len(views) == 3
                            and map_distance(player, views[0]) <= 11 and not clues.get("chest")
                            and views[0] not in row.get("collected_views", [])):
                        # 屋檐挡住半边箱体。只在这条巷道尽头、仍缺该箱时使用近景轮廓。
                        rim = market_rim(img)
                        if rim:
                            clues["chest"] = rim
                    if (route.pack == 13 and route.physical == "雪山" and len(views) == 4
                            and map_distance(player, views[2]) <= 12 and not clues.get("chest")
                            and views[2] not in row.get("collected_views", [])):
                        # 只在实测的西侧围栏尽头放行。取得奖励仍须重读同一分区计数。
                        lock = snow_lock(img)
                        if lock:
                            clues["chest"] = lock
            if (route.atlas_mode and route.hunt_chests and route.pack == 3 and route.physical == "布伦城"
                    and route.phase in ("search", "survey_walk", "verify") and not obs.get("moving")
                    and obs.get("minimap") and not obs.get("hand") and not clues.get("chest")):
                # 先核实分区、缺箱和实测站位，避免用固定方向反复绕圈。
                row = route.record(route.physical)
                views = (row.get("guide_projection") or {}).get("views", [])
                if (row["chests"] == [0, 1] and not row.get("terrace_checked") and row.get("last_player")
                        and any(map_distance(row["last_player"], v) <= 12 for v in views)):
                    ground = tavern_paving(img)
                    if ground:
                        obs["terrace_ground"] = ground
                        return obs
            if route.hunt_chests and clues.get("chest_direction"):
                # 边缘箱体可能被控件遮挡，只保留本地识别的方向。
                obs["chest_direction"] = clues["chest_direction"]
                if (route.phase == "search" and route.atlas_mode and route.physical
                        and route.edge_steps < 3 and obs.get("minimap") and not obs.get("moving")):
                    # 角色已走到缺箱攻略点，模型不能将技能区域当作可点击的箱体。
                    row = route.record(route.physical)
                    views = (row.get("guide_projection") or {}).get("views", [])
                    if (route.needs_search(row) and row.get("last_player") and
                            any(map_distance(row["last_player"], v) <= 22 for v in views
                                if v not in row.get("collected_views", []))):
                        obs["edge_at_view"] = True
                        return obs
            if route.chests and point(clues.get("chest"), "edge_chest"):
                obs["edge_chest"] = clues.pop("chest")
            for name, value in clues.items():
                if name in ("gate_ground", "dark_gate") or (route.chests and name in ("chest", "near_chest")):
                    obs[name] = value
            if (route.hunt_chests and route.walking_to_gate and obs.get("hand") and not obs.get("moving")
                    and _nearby_glow(img, known_gate=True)):
                obs["gate_glow"] = True
            if (route.hunt_chests and route.walking_to_gate and obs.get("hand")
                    and not (obs.get("lit_gate") or obs.get("gate_glow") or obs.get("moving"))):
                # 森林的浅色阵心与贫民区石刻不同，只在已知阵点附近核对同帧手掌气泡和石盘。
                disk = forest_circle(img, obs["hand"])
                if disk and point(disk, "walk"):
                    obs["gate_ground"] = disk
                    obs["dark_gate"] = map_distance(disk, (500,500)) <= 38
        if route.chests and not obs.get("chest_direction") and (
                route.after_walk or route.phase not in ("choose", "enter", "audit", "verify", "exit", "cross")):
            hit = fast.field_chest_action(img, "", field_confirmed=True)
            if hit and point([hit.x, hit.y], "chest"):
                obs.setdefault("chest", [hit.x, hit.y])
        # 普通阵模板也会命中身后已经亮起的阵。离开阵点时仅使用未点亮阵的独立证据。
        if (not route.hunt_chests or route.walking_to_gate) and route.phase in ("navigate", "search", "inspect_gate") and not obs.get("moving") and not obs.get("lit_gate"):
            hit = match_node(fast, img, "ground")
            if hit and 125 <= hit.box[2] <= 285 and 65 <= hit.box[3] <= 175:
                obs["circle"] = _center(hit)
                if (route.phase == "navigate" and point(obs["circle"], "circle")
                        and math.dist(obs["circle"], (500, 540)) > 80):
                    return obs
        needed = "pack_button" if route.phase in ("choose", "exit") else "minimap"
        # 已到攻略点但本地没找到箱体，离开前复核一次。其余走位仍走快速识别。
        if (expert is not None and route.hunt_chests and route.chests and route.phase == "survey_walk"
                and obs.get("minimap") and not route.walking_to_gate
                and not any(obs.get(k) for k in ("moving", "chest", "edge_chest", "chest_direction"))):
            review = route.take_view_review()
        if ((not review and route.phase in ("choose", "enter", "audit", "verify", "exit", "cross", "survey_walk") and obs.get(needed))
                or route.phase == "approach" and obs.get("near_chest") and obs.get("hand")
                or (route.hunt_chests and route.phase == "approach" and obs.get("minimap")
                    and not obs.get("chest") and not obs.get("edge_chest"))
                or route.phase in ("inspect_gate", "navigate") and (obs.get("dark_gate") or obs.get("lit_gate") or obs.get("gate_glow"))
                or route.hunt_chests and route.phase in ("inspect_gate", "navigate") and obs.get("minimap")
                or route.from_board and route.phase == "navigate" and obs.get("minimap")
                or obs.get("moving") or obs.get("lit_gate") and route.phase == "navigate"
                or (obs.get("chest") or obs.get("edge_chest")) and route.phase != "approach"):
            return obs
    if scene == "map" and (obs.get("area") or route.needs_relocation()):
        if route.atlas_mode and route.hunt_chests and route.scan is None and route_banner(img):
            # 复用有超时的等待流程。遮挡时不消耗开箱凭据，也不以断路为由结束搜索。
            return {"scene": "loading"}
        if route.scan is not None:
            obs["fingerprint"] = map_fingerprint(img)
            route.last_field = None
            return obs
        if route.last_field is not None and not obs.get("player") and not route.needs_relocation():
            player = locate_player(img, *route.last_field)
            if player:
                obs["player"] = player
        route.last_field = None
        if (route.atlas_mode and route.pack == 9 and obs.get("area") == "坍塌的矿山"
                and route.phase in ("audit", "verify", "enter") and not obs.get("player")):
            obs["player"] = mine_player(img)
        if (route.packs and route.scope != "current" and not route.survey
                and (route.phase in ("audit", "verify", "enter", "resume")
                     or route.hunt_chests and route.phase == "browse") and not route.needs_relocation()):
            # 先核对图案，再二次读取独立的地名行。相同地名不同位置时放弃两者。
            exits = obs.setdefault("exits", {})
            for name, xy in extra_exits(fast, img).items():
                if name in exits and math.dist(exits[name], xy) > 12:
                    del exits[name]
                else:
                    exits.setdefault(name, xy)
        # 预览页只审计。每次实际走位后重开地图，从新头像计算下一步。
        if (not route.survey and obs.get("player") and obs.get("area")
                and route.phase in ("audit", "verify", "enter", "resume") and not route.needs_relocation()):
            area = area_name(obs["area"])
            pack_id = route.resume_pack if route.phase == "resume" else route.pack
            if (route.atlas_mode and route.hunt_chests and route.scope != "current" and pack_id == 17
                    and "试炼之路" in route.pending_areas and not obs.get("exits")):
                # 已收齐的祭坛只作中转，确认头像实际压在门上才允许补识别。
                door = covered_trial_exit(img, obs)
                if door:
                    obs["exits"] = {"试炼之路": door}
                    obs["covered_trial"] = map_distance(door, obs["player"]) <= 15
            # 只允许同一分区的地图互相补全遮挡的路面。切区、接管或重启后重新读图。
            if (pack_id, area) != route.road_area:
                route.road_cache.clear()
                route.road_area = pack_id, area
            if pack_id == 10 and area == "官邸地下" and obs.get("mansion_doors"):
                # 只在当前任务的门外使用绕行路线。换区、接管或重启后重新识别。
                px, py = obs["player"]
                route.road_cache["mansion_doors"] = px*1.28 - py*.72 < 149
            _, info = guide_for(route.packs, pack_id, area)
            row = route.records.get(f"{pack_id or 'current'}:{area}", {})
            count = obs.get("chest_count") or row.get("chests")
            hunt = route.chests and (bool(info) if not count else count[0] < count[1])
            if route.atlas_mode:
                # 有新读数才允许走位。缺少坐标时保留缺口，不用默认道路遍历替代攻略。
                hunt = route.chests and valid_counter(count) and count[0] < count[1]
                if (pack_id == 11 and area == "城门" and "第二城门控制室" in route.pending_areas
                        and route.scope != "current" and route.hunt_chests and not row.get("checked")
                        and obs.get("chest_count") == [2, 2]):
                    # 先核实城门两箱。控制室的临时分页只能实地入门后确认。
                    obs["castle_check"] = True
                    obs["plan"] = castle_approach(img, obs, row, road_cache=route.road_cache)
                    return obs
                if (hunt and pack_id == 9 and area == "坍塌的矿山" and obs.get("chest_count") == [0, 1]
                        and obs.get("player") and mine_player(img)):
                    # 迷雾下每步重新确认头像，不让模型从未知区域猜测走向。
                    obs["guide_projection"] = {"views": [[371.9, 320.8]], "gates": []}
                    obs["plan"] = mine_step(obs["player"], row.get("track", []))
                    obs["itinerary"] = []
                    return obs
                # 后段收齐后，借已核实的白门路线补查未分页的矿山。只能从角色所在页规划。
                if (pack_id == 9 and area == "加尔顿山后段" and "坍塌的矿山" in route.pending_areas
                        and route.scope != "current" and route.hunt_chests and not row.get("checked")
                        and valid_counter(obs.get("chest_count")) and count[0] == count[1]):
                    obs["mine_check"] = True
                    if map_distance(obs["player"], [459/1.28, 164/.72]) <= 9:
                        obs["at_mine_door"] = True
                    else:
                        obs["plan"] = mine_approach(img, obs, row, road_cache=route.road_cache)
                # 满箱的最后一次增长也要关联攻略点，之后才停止规划。
                if not hunt and not confirmed_gain(route.verify_chest or route.walk_origin, area,
                                                   obs.get("chest_count")):
                    return obs
            views = info.get("chest_views", ())
            if route.hunt_chests:
                views = map_targets(img, info, obs, row)
                if (pack_id == 11 and area == "城下镇" and len(views) == 3
                        and map_distance(views[0], [383.4, 583.3]) < 10
                        and map_distance(views[1], [231.3, 501.4]) < 10):
                    route.road_cache["market_lane"] = True
                if (pack_id == 9 and area == "加尔顿山后段" and len(views) == 3
                        and map_distance(views[0], [214.7, 484.2]) < 10
                        and map_distance(views[2], [358.8, 229.4]) < 10):
                    route.road_cache["mountain_bridges"] = True
                if (pack_id == 19 and area == "被遗忘的神殿" and count == [0, 1] and len(views) == 1
                        and map_distance(views[0], [448.8, 261.1]) < 6
                        and any(map_distance(p, [184.4, 630.6]) < 5 for p in obs.get("exits", {}).values())):
                    # 北段窄桥上的两行地名会把宝箱与角色分开。地图、出口、箱位均吻合才补路。
                    route.road_cache["temple_bridge"] = True
                if (pack_id == 20 and area == "塔洛斯深夜之境" and obs.get("safe_zone")
                        and len(views) == 2 and map_distance(views[1], [270.6, 218.1]) < 6
                        and any(map_distance(g, [398.4,533.3]) < 6 for g in obs.get("gates", []))):
                    # 只补这张安全区图被旅馆图标挡住的通道。旅馆不是已点亮的魔法阵。
                    route.road_cache["inn_lane"] = True
                if route.atlas_mode and views and not row.get("guide_projection") and not obs.get("guide_projection"):
                    obs["guide_projection"] = {"views": views, "gates": []}
                if route.atlas_mode and not views:
                    obs["missing_guide"] = True
                    return obs
                # 箱子可能放在观察点旁边的路沿。已核实的那只箱子不应让角色折返。
                collected = row.get("collected_views", [])
                if (row.get("prior_collected") and count and len(views) == row["guide_chests"] == count[1]
                        and (obs.get("guide_projection") or row.get("guide_projection"))):
                    # 接管期间图鉴可能新增了确认点。即使沿用已有投影，也要合入新序号。
                    known = [views[i] for i in row["prior_collected"] if type(i) is int and 0 <= i < len(views)]
                    if len(known) <= count[0]:
                        collected = [*collected, *(p for p in known if p not in collected)]
                        obs["collected_views"] = collected
                views = [p for p in views if p not in collected]
                previous = route.verify_chest or route.walk_origin
                if views and confirmed_gain(previous, area, obs.get("chest_count")):
                    nearest = min(views, key=lambda p: map_distance(p, obs["player"]))
                    if map_distance(nearest, obs["player"]) <= 38:
                        obs["collected_views"] = [*collected, nearest]
                        views.remove(nearest)
                if route.atlas_mode and not hunt:
                    return obs
            # 角色挡住白环时，也要排除已有亮阵。单看攻略位置不能证明本轮点亮。
            on_site = (route.glowing or route.lit_on_arrival) and route.physical == area
            if on_site or route.hunt_chests:
                if on_site and route.target_icon and activated_near_player(img, obs["player"], route.target_icon):
                    route.lit_on_arrival = True
                observed = row.get("dim_gates", [])
                nearby = merge_gates([*observed, *obs["dim_gates"]]) if route.hunt_chests else observed
                for gate in nearby:
                    if map_distance(obs["player"], gate) > 16:
                        continue
                    # 攻略投影可能偏两三个像素，只在人物身旁微调阵心寻找白环。
                    shifts = ((0,0),)
                    if route.hunt_chests and map_distance(obs["player"], gate) <= 14:
                        shifts = [(x,y) for x in (0,-2,2) for y in (0,-2,2)]
                    if any(activated_near_player(img, obs["player"], (gate[0]+x/1.28, gate[1]+y/.72))
                           for x,y in shifts):
                        if route.hunt_chests:
                            # 即使重启时脚下已经亮了，也不重复接近或再打开传送面板。
                            obs["gates"] = merge_gates([*obs.get("gates", []), gate])
                            obs["dim_gates"] = merge_gates(obs["dim_gates"], [gate])
                        # 连续短点时阵光可能晚于角色到达。仅当这一段确实走向此前读到的灰阵，
                        # 且当前头像与该阵的新白环重叠，才可在尚未看到光效时记录转换。
                        target = (row.get("last_plan") or {}).get("target_gate")
                        reached_dim = (route.hunt_chests and route.physical == area and route.walking_to_gate
                                       and route.walk_origin and target and map_distance(target, gate) <= 12
                                       and any(map_distance(gate, old) <= 12 for old in row.get("seen_dim", [])))
                        if on_site or reached_dim:
                            obs["activated"] = gate
                            route.lit_on_arrival = True
                        break
            gates = pending_gates(obs, row, route.lit_on_arrival)
            # 暂时绕开已实地复查但没有互动证据的单个目标，保留其缺口。
            gates = [g for g in gates if all(map_distance(g, t) > 12 for t in row.get("inspected", []))]
            if route.atlas_mode and route.hunt_chests and hunt:
                # 头像挡住阵心又没有手掌时，连续绕阵会耽误开箱。只过滤本轮的顺路目标，
                # 仍在图鉴保留灰阵，不能把反复靠近当成已激活。
                gates = [g for g in gates if sum(map_distance(g, p) <= 16 for p in row.get("track", [])) < 5]
            road_obs = obs
            if route.hunt_chests:
                # 黑市深处的阵心会被头像遮住，白环又把北侧窄路截断。仅为规划补回
                # 已实地激活且当前就在脚下的阵，不能把旧图标写成新的点亮证据。
                # 头像半径 14、亮阵半径 18。圣域走到环边时两个图标仍会互相遮挡。
                covered = [p for p in row.get("activated_icons", []) if map_distance(obs["player"], p) <= 32]
                if covered:
                    road_obs = dict(obs, gates=merge_gates([*obs.get("gates", []), *covered]))
                obs["itinerary"] = itinerary(img, road_obs, row, views if hunt else [], gates,
                                             road_cache=route.road_cache)
                # 在一个路口来回多次且没有接近目标，先绕向另一个观察点，保留原点待复查。
                stops = obs["itinerary"]
                if route.atlas_mode and not any(s["kind"] == "chest" for s in stops):
                    # 已到最后一个攻略点时只做现场复核，不能转为全图盲走或追灰阵。
                    obs["itinerary"] = []
                    if (hunt and route.road_cache.get("mansion_doors") and views
                            and all(x*1.28-y*.72 >= 149 for x, y in views)):
                        obs["behind_doors"] = True
                    if hunt and not stops:
                        obs["plan"] = departure_plan(img, obs, row, views, gates)
                        if obs["plan"]:
                            # 出生帧的回城地名不是墙体。离开后用下一帧重新读取被挡住的窄路。
                            route.road_cache.clear()
                    return obs
                recent = row.get("track", [])[-14:]
                if (len(stops) >= 2 and len(recent) == 14 and stops[0]["kind"] == "chest"
                        and sum(map_distance(obs["player"], p) < 24 for p in recent) >= 8
                        and min(map_distance(p, stops[0]["point"]) for p in recent)
                        <= map_distance(obs["player"], stops[0]["point"]) + 4
                        and len(row["track"]) - row.get("rotated_at", 0) >= 12):
                    # 灰阵只顺路经过。优先换另一个宝箱点，避免在两个阵点间来回切换。
                    other = next((s for s in stops[1:] if s["kind"] == "chest"), None)
                    if other:
                        stops.remove(other)
                        stops.insert(0, other)
                        obs["rotated_at"] = len(row["track"])
            if (hunt or gates) and not row.get("checked"):
                obs["plan"] = plan_walk(img, obs["player"], gates,
                                        obs.get("exits", {}).values(), leg_track(row, obs),
                                        info.get("hint"), hunt, last_heading=route.last_heading,
                                        chest_views=views, guided=route.hunt_chests,
                                        lit_gates=road_obs.get("gates", ()), road_cache=route.road_cache,
                                        stop=obs["itinerary"][0] if obs.get("itinerary") else None)
            route.last_heading = None
        return obs
    # 只接受数据；不让视觉回复下发任意 click、确认、技能、主线或滑动。
    prompt = FIELD_PROMPT if scene == "field" else MAP_PROMPT
    if route.atlas_summary:
        prompt += "图鉴核实记录：" + route.atlas_summary + "只检查当前未满分区，不能重搜已满地图或已核实攻略点。"
    if review:
        prompt += "只检查本帧是否有闭合的可交互宝箱，不给走位。排除普通木箱、木架和告示牌。"
    elif route.phase == "search" and route.has_chest_route():
        prompt += route.walk_hint()
    elif route.phase == "search":
        prompt += "本区没有剩余的已知路线。只核实当前画面中的锁箱，不建议移动。"
    model, reviewed = _inspect_target(client, expert, pil, prompt, scene, route, timings,
                                      check_chest=img if review else None)
    if not _confirmed_scene(model, scene) or model.get("action") == "pause_for_human":
        return {"scene": "blocked", "reason": "无法确认行走画面或区域地图，请检查是否有战斗、弹窗或遮挡。"}
    obs["model"] = True
    obs["expert"] = reviewed
    obs["possible_gate"] = model.get("lit_gate") is True
    if (route.hunt_chests and scene == "field" and not obs.get("chest")
            and not model_chest_supported(img, model.get("chest"))):
        # 矿山的装饰木箱也会被视觉模型选中，需用本帧可交互描边独立复核。
        model = {k: v for k, v in model.items() if k not in ("chest", "near_chest")}
    # 手掌、卡带、阵图标和翻页只能由本地模板定位。
    keys = ("chest", "near_chest") if review else (
        "area", "minimap", "chest", "near_chest", "walk", "gate_ground", "dark_gate")
    for key in keys:
        if key in model and obs.get(key) is None:
            obs[key] = model[key]
    return obs


def confirmed_gain(previous, area, count):
    """只比较实地同区、同总数的前后读数，历史进度和预览页不算新增。"""
    if not previous or previous[0] != area or not valid_counter(previous[1]) or not valid_counter(count):
        return 0
    before = previous[1]
    return max(0, count[0] - before[0]) if before[1] == count[1] else 0


class Route:
    """每次只根据当前画面发一个有界动作。地图翻页不等于人物已经到达。"""

    def __init__(self, scope, chests, packs, hints, chapter=None, *, survey=False, hunt_chests=False):
        if scope == "chapter":
            if type(chapter) is not int or not 1 <= chapter <= 20:
                raise ValueError("请指定第 1–20 章")
        elif chapter is not None or scope not in ("all", "current"):
            raise ValueError("章节与收集模式不匹配")
        self.chapter = chapter
        self.survey = survey
        self.hunt_chests = hunt_chests
        self.scope, self.chests, self.packs, self.hints = scope, chests, packs, hints
        self.records = {}
        self.scanned = set()
        # 已经翻完页面、有缺口留待复查、已核实收齐三者分开记录。
        self.deferred = set()
        self.retry_exits = set()
        self.revisit = set()
        self.pack = None
        self.resume_pack = None
        self.glowing = False
        self.panel_area = ""
        self.phase = "audit" if scope == "current" else "choose"
        self.area = self.physical = self.destination = ""
        self.last_views = []
        self.paging_right = False
        self.travel_started = None
        self.attempts = 0
        self.unknown_frames = 0
        self.road_cache = {}
        self.road_area = None
        self.lit_on_arrival = self.gate_hand_sent = self.going_left = False
        self.map_views = set()
        self.verify_chest = None
        self.refresh_chest = False
        self.walk_origin = None
        self.target_icon = None
        self.visits = 0
        self.done = False
        self.opened_map = False
        self.menu_sent = False
        self.overlap = None
        self.approached_circle = False
        self.requested_travel = False
        self.walk_map_area = ""
        self.from_board = False
        self.heading = None
        self.after_walk = False
        self.returned_object = False
        self.last_heading = None
        self.segment = self.previous_roads = None
        self.segment_steps = 0
        self.edge_steps = 0
        self.walking_to_gate = False
        self.battle_started = None
        self.dialogue_started = None
        self.last_field = None
        self.profile = "default"
        self.atlas_mode = False
        self.atlas_summary = ""
        self.known_names, self.prior_views = set(), {}
        self.pending_areas = set()
        self.scan = self.shelf = self.wanted = None
        self.count_retries = 0

    def needs_relocation(self):
        # 开始时可能正预览另一楼层，先退出再从角色位置打开地图。
        return not self.opened_map and self.phase in ("choose", "audit") and not self.physical

    def key(self, area):
        return f"{self.pack or 'current'}:{area}"

    def walk_hint(self):
        pack, info = guide_for(self.packs, self.pack, self.physical)
        record = self.records.get(self.key(self.physical), {})
        return (f"请求走位。地图{self.physical}。具体攻略方位：{info.get('hint','')}。"
                f"{(pack or {}).get('hint','')}地图箱数记录{record.get('chests','未知')}；已尝试{record.get('walks',[])}。"
                + ("优先寻找未打开的宝箱，传送阵由本地地图规划。" if self.hunt_chests else "优先找传送阵和未开箱。")
                + "无参考方向且未见目标就省略walk。")

    def has_chest_route(self):
        # 阵点不授予模型额外走位权限。旧模式保留原有的搜索逻辑。
        if not self.atlas_mode:
            return True
        row = self.records.get(self.key(self.physical))
        return bool(row and self.needs_search(row) and
                    any(stop.get("kind") == "chest" for stop in row.get("itinerary", [])))

    def take_view_review(self):
        """实地读到缺箱时，每个攻略点最多复核一次。复核和开箱分别记录。"""
        row = self.records.get(self.key(self.physical), {})
        count, player = row.get("chests"), row.get("last_player")
        if not player or not valid_counter(count) or count[0] >= count[1] or not row.get("visited"):
            return False
        for view in (row.get("guide_projection") or {}).get("views", []):
            if (map_distance(player, view) <= 8 and view not in row.get("collected_views", [])
                    and view not in row.get("reviewed_views", [])):
                row.setdefault("reviewed_views", []).append(view)
                return True
        return False

    def click(self, kind, xy, label):
        xy = point(xy, kind)
        if xy is None:
            return pause(f"没有确认{label}的安全落点。")
        if kind == "pack":
            # 选封面下半部，远离右上收藏图钉和下方的难度条。横坐标仍来自当前封面。
            xy = (xy[0], round(619/.72, 1))
        if kind == "walk" and self.hunt_chests and self.physical:
            # 走到箱体旁游戏也会自动拾取，保留走路前的地图读数以便复查。
            self.walk_origin = (self.physical, self.record(self.physical)["chests"])
        # 走近亮阵时，开小地图的下一帧可能实际出现移动魔法阵面板。
        if (kind == "minimap" and self.hunt_chests and self.phase == "verify"
                and self.walk_origin and self.walk_origin[0] == self.physical):
            self.walk_map_area = self.physical
        # 红剑出口和阵图标都会弹出免费寻路提示。凭据仅保留至下一帧。
        self.requested_travel = ((kind in ("board", "gate", "gate_menu") and self.phase == "navigate")
                                 or (kind == "gate" and self.phase == "cross" and bool(self.destination)))
        return ActionDecision(scene="collection", source="local" if self.model else "fast_path",
                              action="click", x=xy[0], y=xy[1], confidence=.90 if self.model else .99,
                              fast_path_rule=f"collect_{kind}", thought=label)

    def next(self, o):
        self.model = o.get("model", False)
        scene = o["scene"]
        if self.atlas_mode and self.scope != "current" and self.wanted is None:
            return self.finish()
        # 加快行走和截图频率后，40 次读图可能还不够一次穿镇。按真实秒数计时，
        # 自动移动、短暂黑屏、下一分区的加载动画共享上限，恢复操作后重置。
        travelling = scene == "loading" or (scene == "field" and o.get("moving") is True
                                           and (not o.get("chest") or self.phase == "approach"))
        if not travelling and scene != "unknown":
            self.travel_started = None
        # 仅统计连续未知画面。前一次转场、走路和交互的次数不占下一次动画的等待时间。
        self.unknown_frames = self.unknown_frames + 1 if scene == "unknown" else 0
        # 只在本任务刚选过导航目的地的下一帧处理。接管、重启、载入和重复弹窗均无此凭据。
        requested, self.requested_travel = self.requested_travel, False
        # 仅允许紧接走位开图的同区面板退回一次，不沿用到后续画面。
        walk_area, self.walk_map_area = self.walk_map_area, ""
        if scene == "carrying":
            # 只撤销本轮刚才误触的搬运，不移动物品、不解谜、不接管玩家原有的搬运状态。
            if self.hunt_chests and not self.survey and self.scan is None and not self.returned_object and (
                    self.after_walk and self.walk_origin or o.get("interrupted_walk")):
                self.after_walk = False
                self.heading = self.segment = self.last_heading = None
                self.returned_object = True
                return self.click("put_down", o.get("put_down"), "走位误触搬运，原地放下并重新定位")
            return pause("检测到搬运状态，未确认是本轮走位误触，暂停移动。")
        if scene == "field":
            self.returned_object = False
        if scene == "story_interruption" and self.hunt_chests and not self.survey and self.scan is None:
            # 剧情期间可能移动人物。清除分段走位，保留原区开箱前读数供回到地图后复核。
            now = time.monotonic()
            if self.dialogue_started is None:
                self.dialogue_started = now
                self.last_heading = self.heading = self.segment = self.last_field = None
                self.after_walk = self.walking_to_gate = False
                self.phase = "verify"
            if now - self.dialogue_started >= 180:
                return pause("剧情持续超过三分钟，请检查是否需要选择或继续对话。")
            decision = wait("等待过场对话结束，恢复行走后重新开图定位", "collect_story_wait")
            decision.wait_sec = 2.0
            return decision
        if scene in ("field", "map", "auto_battle", "victory"):
            self.dialogue_started = None
        if not self.survey and scene == "auto_battle":
            if self.battle_started is None:
                self.battle_started = time.monotonic()
            if time.monotonic() - self.battle_started > 180:
                return pause("自动遭遇战长时间未结束，保持当前状态。")
            decision = wait("等待游戏内已经开始的自动战斗结束", "collect_battle_wait")
            decision.wait_sec = 3.0
            return decision
        if not self.survey and self.scan is None and scene == "victory":
            # 战斗可能使角色和镜头移动，清除未执行的路线与导航授权。
            self.battle_started = self.last_field = self.last_heading = self.heading = None
            self.attempts = 0
            self.destination, self.target_icon = "", None
            self.after_walk = self.gate_hand_sent = self.lit_on_arrival = self.from_board = False
            self.phase = "verify" if self.physical else ("audit" if self.scope == "current" else "choose")
            return self.click("leave", o.get("leave"), "确认战斗胜利，免费离开结算后重新定位")
        if scene in ("field", "map"):
            self.battle_started = None
        if scene == "travel":
            if requested and self.phase in ("navigate", "cross"):
                return self.click("travel", o.get("confirm"), "前往刚选择的寻路目标，保留提示偏好")
            return pause("游戏正在询问是否立即前往。未确认是本轮刚选的目的地，请由玩家处理。")
        if (scene == "teleport" and point(o.get("back"), "back") and not self.panel_area
                and (self.phase == "navigate" and (self.gate_hand_sent or self.approached_circle) or self.after_walk
                     or walk_area and walk_area == area_name(o.get("area"))
                     or self.needs_relocation() and area_name(o.get("area")))):
            # 点击亮阵也会进入移动面板。只退回一层，不选择目的地。
            self.panel_area = area_name(o.get("area"))
            if (self.atlas_mode and self.after_walk and self.last_heading and self.physical
                    and not self.walking_to_gate and self.panel_area == self.physical):
                # 只记下本区走位触发的面板。正常的点亮和跨区不算走位受阻。
                player = self.record(self.physical).get("last_player")
                if player:
                    hits = self.road_cache.setdefault("panel_hits", [])
                    hits.append((player, self.last_heading))
                    del hits[:-3]
            self.gate_hand_sent = False
            self.after_walk = False
            if self.physical:
                self.phase = "verify"
            return self.click("back", o["back"], "退出刚打开的魔法阵面板，复核脚下和所在区域")
        if travelling:
            now = time.monotonic()
            if self.travel_started is None:
                self.travel_started = now
            timeout = 180 if self.phase in ("cross", "navigate", "enter") else 90
            if now - self.travel_started >= timeout:
                return pause("自动寻路或转场超时，未判定已抵达。")
            return wait("等待自动移动或转场，继续检查沿途宝箱", "auto_moving")
        if scene == "home" and self.phase in ("audit", "choose") and not self.physical:
            return self.click("back", o.get("back"), "从主菜单返回当前场域")
        if scene == "unknown" and (self.battle_started is not None or self.after_walk
                or self.phase in ("approach", "navigate", "cross", "enter", "verify", "survey_walk", "search", "resume")):
            # 卡带切换和跨层还会出现全屏插画或场景淡入，期间只等待。
            if self.phase == "cross":
                # 已等过跨区动画，首张稳定场景就可以开图核实到达，不再多等一帧。
                self.attempts = max(self.attempts, 1)
            if self.unknown_frames <= (12 if self.battle_started is not None or self.phase in ("enter", "cross", "navigate") else 6):
                return wait("等待转场或交互动画结束，不点击未确认的画面")
        if scene == "chest_reward" and self.phase == "approach":
            self.recheck_chest()
        if scene == "chest_reward" and self.phase == "verify" and self.verify_chest:
            return self.click("reward", o.get("reward"), "关闭开箱奖励，回地图核对计数")
        if scene == "packs" and self.scope != "current" and self.phase == "choose":
            return self.choose(o)
        if scene == "list" and not self.hunt_chests and (self.phase == "list" or self.scope == "current" and self.needs_relocation()):
            self.phase, self.attempts = "navigate", 0
            self.from_board = True
            return self.click("board", o.get("board"), "沿本区寻路列表走近传送阵旁的探索告示板")
        if scene == "map" and self.needs_relocation():
            # 在目标章节的地图上接续时，先关闭预览，重新读取人物所在分区。
            if not self.atlas_mode and self.chapter and guide_for(self.packs, self.chapter, area_name(o.get("area")))[1]:
                self.pack, self.phase = self.chapter, "audit"
            if self.board_near_gate(o):
                self.overlap = area_name(o.get("area")), o.get("gate")
            return self.click("back", o.get("back"), "退出地图预览，从角色实际位置重新定位")
        if scene == "map" and self.phase == "resume":
            # 跨进程时只相信本次从实景打开的地图，章号提示不能用作地点证据。
            location = stable_title(self, o)
            match, _ = guide_for(self.packs, None, location)
            # 塔内无宝箱的中间层也属于本章。城镇可由此前同章读到的完整标题重新定位。
            known = (self.resume_pack == 6 and re.fullmatch(r"施塔因之塔第(?:[1-9]|1[0-3])[层層]", location)
                     or location and (f"{self.resume_pack}:{location}" in self.records
                                      or location in self.known_names and location not in ("旅馆", "酒馆", "商店", "狩猎场")))
            if not (match and match["id"] == self.resume_pack or not match and known):
                self.phase, self.resume_pack = "choose", None
                return self.click("back", o.get("back"), "已切换区域，回到卡带栏核对本轮章节")
            self.pack, self.phase, self.resume_pack = self.resume_pack, "audit", None
        if scene == "map" and self.phase != "choose":
            return self.map(o)
        if scene == "field":
            return self.field(o)
        return pause(o.get("reason") or "当前不在可操作的地图上，请返回行走画面。")

    def choose(self, o):
        if o.get("story_selected") is not True:
            return self.click("story_tab", o.get("story_tab"), "切换到剧情游戏卡")
        targets = o.get("targets", {})
        if not targets:
            return pause("未确认任何剧情卡封面，请检查 OCR 模板、卡带栏或锁定状态。")
        ids = sorted(set(targets) - self.scanned - self.deferred)
        if self.atlas_mode:
            if self.wanted not in targets:
                self.paging_right = self.shelf.right
                return self.scroll_packs()
            ids = [self.wanted]
        if self.hunt_chests and self.revisit:
            # 恢复旧进程时先找被早先版本跳过的卡带。每个方向只扫一遍，锁住的卡不重复找。
            available = [n for n in ids if n in self.revisit]
            wanted = min(self.revisit)
            view = tuple(sorted(targets))
            if available:
                ids = available
            elif (wanted < min(view) or wanted > max(view)) and view not in self.last_views and len(self.last_views) < 6:
                self.paging_right = wanted > max(view)
                self.last_views.append(view)
                return self.scroll_packs()
            else:
                self.revisit.clear()
                self.last_views.clear()
        if self.chapter:
            ids = [n for n in ids if n == self.chapter]
        if ids:
            self.pack = ids[0]
            self.revisit.discard(self.pack)
            self.last_views.clear()
            self.paging_right = False
            self.resume_pack = None
            self.phase = "enter"
            self.opened_map = False
            self.area = self.physical = self.destination = ""
            self.attempts = 0
            self.map_views.clear()
            self.going_left = False
            self.visits = 0
            return self.click("pack", targets[self.pack], f"进入已识别的第 {self.pack} 张主线卡")
        view = tuple(sorted(targets))
        if self.chapter:
            if view in self.last_views or len(self.last_views) >= 6:
                return pause(f"没有找到第 {self.chapter} 章的可用封面，未选择其他章节。")
            # 按本帧可见章节定位，只在剧情栏单步滑动，不使用日常任务的批量动作。
            self.paging_right = self.chapter > max(view)
        if view in self.last_views or len(self.last_views) >= 6:
            if self.paging_right:
                return self.finish()
            self.paging_right = True
            self.last_views.clear()
        self.last_views.append(view)
        return self.scroll_packs()

    def scroll_packs(self):
        """仅在核实剧情封面后滚动卡带栏，每次滑动后都重新识别封面。"""
        a, b = (768, 244) if self.paging_right else (244, 768)
        return ActionDecision(scene="collection", action="swipe", source="fast_path",
                              fast_path_rule="collect_scroll", confidence=.99, thought="在剧情卡栏查找尚未巡查的卡带",
                              x=a, x2=b, y=833, y2=833, duration_ms=520)

    def finish(self):
        self.done = True
        if self.hunt_chests and self.deferred:
            chapters = "、".join(str(n) for n in sorted(self.deferred))
            return wait(f"本轮可用路线已走完。第 {chapters} 章尚有宝箱待复查，详见寻宝记录。", "collect_end")
        return wait("本轮巡查结束。未确认的传送阵和宝箱见收集记录。", "collect_end")

    def record(self, name):
        key = self.key(name)
        if key not in self.records:
            pack, info = guide_for(self.packs, self.pack, name)
            self.records[key] = dict(pack=self.pack or (pack or {}).get("id"), area=name,
                                     gate="unverified", historical_warning=self.hints.get(name),
                                     chests=None, guide_chests=info.get("chests"), guide=(pack or {}).get("url"),
                                     walks=[], track=[], checked=False, visited=False, previewed=False,
                                     map_icons=[], dim_gates=[], tried_icons=[], lit_icons=[], pending_reason="",
                                     unconfirmed_interactions=0, count_increases=0, tried_exits=[])
        return self.records[key]

    @staticmethod
    def board_near_gate(o):
        gate, board = point(o.get("gate_menu"), "gate_menu"), point(o.get("board_menu"), "gate_menu")
        return bool(o.get("safe_zone") and gate and board and abs(gate[0]-board[0]) < 62
                    and 45 < abs(gate[1]-board[1]) < 240 and point(o.get("gate"), "gate"))

    def via_board(self, o):
        self.phase = "waypoint"
        self.record(self.physical)["board_attempt"] = True
        return self.click("back", o.get("back"), "本区图标重叠，返回场景使用寻路列表")

    def map(self, o):
        if self.phase == "navigate" and o.get("gate_menu"):
            if self.destination and area_name(o.get("area")) != self.destination:
                return pause("魔法阵菜单与目标地图不一致，停止选择。")
            if self.menu_sent:
                if (self.board_near_gate(o) and self.destination == self.physical == area_name(o.get("area"))
                        and not self.record(self.physical).get("board_attempt")):
                    return self.via_board(o)
                return pause("魔法阵菜单仍在，停止重复选择，尚未确认抵达。")
            self.menu_sent = True
            return self.click("gate_menu", o["gate_menu"], "从重叠图标中选择魔法阵")
        if self.phase == "waypoint":
            return self.click("back", o.get("back"), "返回当前场景使用寻路列表")
        name = stable_title(self, o)
        if not name:
            return pause("无法确认地图标题，保留进度。")
        self.area = name
        # 第 6 章与第 14 章有同名房间，不能只用此地名判断入错卡。
        expected = self.pack if self.atlas_mode else self.chapter
        if expected and self.phase in ("enter", "audit") and name != "封印指定室":
            actual, _ = guide_for(self.packs, None, name)
            if actual and actual["id"] != expected:
                return pause(f"{name} 不属于第 {expected} 章，停止寻路。")
        if self.scan is not None:
            return self.inventory(o, name)
        row = self.record(name)
        if self.atlas_mode and self.phase in ("enter", "audit", "verify"):
            # 实地进入血刻印房间才会临时出现第四页。安全区也要记录，
            # 但须两次确认奖励栏为空，不能把它写到量产设施原本的第二页。
            if (self.pack == 15 and name == "血刻印房间" and o.get("player") and o.get("safe_zone")
                    and o.get("counter_status") == "none" and not o.get("chest_count") and not row["chests"]):
                if not row.pop("checking_empty", False):
                    row["checking_empty"] = True
                    return wait("血刻印房间 · 复核临时安全区奖励栏")
                row["counter_status"] = "none"
                o["atlas_event"] = name, row, "none"
            else:
                row.pop("checking_empty", None)
            # 开箱后的短暂空白不能提前消耗同区复核凭据。
            if not valid_counter(o.get("chest_count")) and (row["chests"] or o.get("counter_status") != "none"):
                self.count_retries += 1
                if self.count_retries <= 2:
                    return wait(f"{name} · 等待宝箱计数稳定")
                row.update(chests=None, counter_status="unknown", pending_reason="计数待核实")
                o["atlas_event"] = name, row, "unknown"
                o.pop("plan", None)
            self.count_retries = 0
        if (self.atlas_mode and self.verify_chest and self.phase == "verify" and not self.refresh_chest
                and self.verify_chest[0] == name and valid_counter(o.get("chest_count"))
                and o["chest_count"] == self.verify_chest[1] and point(o.get("back"), "back")):
            # 下水道实测先收到奖励，再更新宝箱数字。地图已打开时旧数可能一直不刷新。
            # 保留原始点击截图与开箱前读数，关图重开一次，期间不能走位或切区。
            self.refresh_chest = True
            return self.click("back", o["back"], f"{name} · 宝箱计数暂未变化，原地重新开图复核")
        row["previewed"] = True
        row["safe_zone"] = bool(o.get("safe_zone"))
        row["dim_gates"] = pending_gates(o, row, self.lit_on_arrival)
        # 预览中可读到计数与图标，但不能据此声称角色已到达或已开阵。
        row["map_icons"] = o.get("gates") or ([o["gate"]] if o.get("gate") else [])
        fresh = self.phase in ("audit", "verify", "enter")
        if fresh:
            if self.scope == "current" and self.physical and self.physical != name:
                return pause("分区已改变，当前地图模式停止跨区操作。")
            # 新地图已读清，跨区动画的等待次数不能带到下一次遭遇战。
            self.attempts = 0
            # 塔内换层会增减分页，例如从 6 层的 2/6 到 7 层的 3/7。
            # 从新楼层重算可见出口，仍保留旧楼层尝试过的出口以免循环。
            if self.atlas_mode and self.pack in (6, 9, 11, 15) and self.physical != name:
                self.map_views.clear()
                self.going_left = False
            if (self.atlas_mode and self.hunt_chests and self.pack == 17 and self.phase == "verify"
                    and self.physical == "试炼之路" and name == "封印祭坛"
                    and self.physical in self.pending_areas and self.physical in row["tried_exits"]
                    and not row.get("retried_trial") and o.get("player")):
                # 门口的箱子容易触发反向切区。只在新地图上看见本人后允许重试一次。
                row["tried_exits"].remove(self.physical)
                row["retried_trial"] = True
            self.physical = name
            self.walking_to_gate = False
            row["visited"] = True
            if self.hunt_chests:
                for key in ("guide_projection", "itinerary", "collected_views", "rotated_at",
                            "leg_target", "leg_start"):
                    if key in o:
                        row[key] = o[key]
                # 攻略的阵点默认为待查看，不可仅凭攻略把已经点亮的白环算作本轮新增。
                row["seen_dim"] = merge_gates([*row.get("seen_dim", []), *o.get("seen_dim", [])])
            if (o.get("player") and row.get("last_player")
                    and map_distance(o["player"], row["last_player"]) >= 6):
                # 大地图实测位移可消除旧的停滞告警，不影响其他按钮的防连点。
                o["map_progress"] = bool(self.phase == "verify" and self.walk_origin and
                                         self.walk_origin[0] == name)
                row["relocations"] = 0
                row.pop("model_stalled", None)
                if row["pending_reason"] == "多次重新定位后没有前进":
                    row["pending_reason"] = ""
            row["last_player"] = o.get("player")
            row["last_plan"] = o.get("plan")
            if self.from_board:
                row["board_attempt"] = True
                self.from_board = False
            if self.glowing and self.panel_area == name:
                self.lit_on_arrival = True
            if self.lit_on_arrival and (not self.destination or self.destination == name):
                row["gate"] = "lit_on_site"
                # 有多个传送阵时，按脚下实际位置去重，不能用抵达一个代替整区。
                confirmed = o.get("activated") or o.get("player") or self.target_icon
                if confirmed and all(map_distance(confirmed, p) > 15 for p in row["lit_icons"]):
                    row["lit_icons"].append(confirmed)
                if o.get("activated") and (not self.hunt_chests or any(
                        map_distance(confirmed, p) <= 12 for p in row.get("seen_dim", []))):
                    row["activated_icons"] = merge_gates([*row.get("activated_icons", []), confirmed])
            self.glowing, self.panel_area = False, ""
            self.lit_on_arrival = False
            self.destination = ""
            self.target_icon = None
            self.phase = "browse"
        count = o.get("chest_count")
        if valid_counter(count):
            row["chests"] = list(count)
            if self.atlas_mode and fresh:
                row["counter_status"] = "count"
                o["atlas_event"] = name, row, "count"
            if fresh and self.hunt_chests:
                row.setdefault("initial_chests", list(count))
            if fresh and count[0] == count[1]:
                row["unconfirmed_interactions"] = 0
            if fresh and not row["dim_gates"] and row["gate"] == "lit_on_site" and count[0] == count[1]:
                row["pending_reason"] = ""
        if fresh and (self.verify_chest or self.walk_origin):
            explicit = self.verify_chest is not None
            gain = confirmed_gain(self.verify_chest or self.walk_origin, name, count)
            self.verify_chest = self.walk_origin = None
            self.refresh_chest = False
            if gain:
                o["gain"] = gain
                row["count_increases"] += gain
                row["unconfirmed_interactions"] = 0
                row["search_rechecks"] = 0
                if self.hunt_chests:
                    # 已实际开箱，清除旧的误报提示。下一段路从本次进展开始计算空走上限。
                    row["last_gain_track"] = len(row["track"])
                    row.pop("ignore_chest_at", None)
                    if row["pending_reason"] == "箱体未确认拾取，先复查其他位置":
                        row["pending_reason"] = ""
            elif explicit:
                row["unconfirmed_interactions"] += 1
                if row["unconfirmed_interactions"] >= 2 and not self.hunt_chests:
                    return pause("连续两次开箱后未确认同区计数增加，请核对是否为可开启的宝箱。")
                if self.hunt_chests and row["unconfirmed_interactions"] >= 2:
                    # 疑似装饰箱不作开箱确认。先换路线，走出当前视野后才允许再次靠近。
                    row["ignore_chest_at"] = o.get("player")
                    row["pending_reason"] = "箱体未确认拾取，先复查其他位置"
        if self.phase == "navigate":
            if self.destination != name or not self.target_icon or not o.get("back"):
                return pause("点击魔法阵后仍在地图上，未确认寻路。")
            # 原生导航也会放弃不可用图标。保留缺口，换下一个图标或出口。
            row["pending_reason"] = "阵图标未触发寻路"
            self.phase, self.destination, self.target_icon = "browse", "", None
        return self.plan(o, row)

    def inventory(self, o, name):
        """仅接受经过确认的翻页。整章盘点结束前不执行任何箱庭或传送操作。"""
        scan = self.scan
        count = o.get("chest_count")
        _, guide = guide_for(self.packs, self.pack, name)
        status = "count" if valid_counter(count) else "unknown"
        if count is None and o.get("counter_status") == "none" and not guide.get("chests"):
            status = "none"
        action = scan.advance(name, o, status)
        if action == "wait":
            return wait(f"{name} · 等待地图标题、分页和宝箱计数稳定")
        if scan.accepted:
            row = self.record(name)
            row.update(counter_status=status, chests=list(count) if status == "count" else None,
                       previewed=True, safe_zone=bool(o.get("safe_zone")), page=o.get("page"), pages=o.get("pages"),
                       dim_gates=list(o.get("dim_gates", [])), map_icons=list(o.get("gates", [])),
                       pending_reason="宝箱计数待核实" if status == "unknown" else "")
            if self.phase in ("audit", "enter"):
                self.physical = name
                row["visited"] = True
            if name in self.prior_views:
                row["prior_collected"] = self.prior_views[name]
            self.phase = "browse"
            o["atlas_event"] = name, row, status
            o["scan"] = list(scan.names), action == "complete"
        if action in ("left", "right"):
            progress = f'{o["page"]}/{o["pages"]}' if o.get("page") else f'第 {len(scan.names)} 页'
            description = f"{count[0]}/{count[1]}" if status == "count" else "无箱" if status == "none" else "待核实"
            return self.click(action, o.get(action), f"第 {self.pack} 章盘点 {progress} · {name} {description}")
        if action != "complete":
            return pause(f"第 {self.pack} 章 · {name} 翻页未核实，保留已读页，未开始移动。")
        self.scan = None
        self.map_views.clear()
        self.going_left = self.lit_on_arrival = self.glowing = False
        self.pending_areas = {area for area in scan.names if self.needs_search(self.record(area))}
        if self.pack in (6, 9, 11) and self.hunt_chests and not self.survey:
            # 部分塔层、隐藏矿山及控制室可能不占总览页码。只补排待查目标，不凭攻略登记成功。
            for pack in self.packs:
                if pack["id"] != self.pack:
                    continue
                for entry in pack["areas"]:
                    target = entry["name"]
                    if target not in scan.names and entry.get("chests"):
                        count = self.record(target)["chests"]
                        if not valid_counter(count) or count[0] < count[1]:
                            self.pending_areas.add(target)
        if not self.survey and self.pending_areas:
            # 关掉最后一张预览，再从人物所在分区开图。绝不从预览页直接生成走位。
            self.phase = "audit"
            return self.click("back", o.get("back"),
                              f"第 {self.pack} 章已盘点 {len(scan.names)} 页，尚有 {len(self.pending_areas)} 个分区待处理")
        if "unknown" in scan.names.values() or self.missing_chests(self.pack):
            self.deferred.add(self.pack)
        else:
            self.scanned.add(self.pack)
        if self.chapter:
            return self.finish()
        self.phase = "exit"
        return self.click("back", o.get("back"), f"第 {self.pack} 章已盘点 {len(scan.names)} 页，继续下一章")

    def plan(self, o, row):
        name = row["area"]
        self.visits += 1
        if self.visits > max(360, 80 * len(self.records)):
            return pause("本章地图检查次数过多，请检查地图名称和寻路结果。")
        if self.survey:
            return self.next_page(o, name)
        if self.atlas_mode:
            if not self.needs_search(row):
                self.pending_areas.discard(name)
            # 若反复误触同一亮阵，先在地图页停下，不让模型再从相同位置连续点击。
            hits = self.road_cache.get("panel_hits", [])
            if name == self.physical and o.get("player") and hits:
                if any(map_distance(o["player"], p) > 9 for p, _ in hits):
                    hits.clear()
                elif len(hits) >= 3 and self.needs_search(row):
                    return pause(f"{name} · 同一亮阵反复拦截走位，请核实阵旁道路。")
            if self.scope != "current" and not self.pending_areas:
                # 最后一只箱子核实后直接离章，灰阵留在图鉴内。
                if self.missing_chests(self.pack):
                    self.deferred.add(self.pack)
                else:
                    self.scanned.add(self.pack)
                if self.chapter:
                    return self.finish()
                self.phase = "exit"
                return self.click("back", o.get("back"), f"第 {self.pack} 章已核实的寻宝目标已处理")
            if o.get("missing_guide") and self.needs_search(row):
                row["pending_reason"] = "攻略没有匹配本区道路，需要查证宝箱位置"
                return pause(f"{name} · {row['pending_reason']}，已暂停走位。")
        plan = o.get("plan")
        # 长地图常需原路返回。只有同区计数增加才延长路线，反复看地图不会续期。
        walk_limit = 96 + min(96, row.get("last_gain_track", 0))
        if (self.physical == name and o.get("player") and plan and not row["checked"]
                and len(row["track"]) < walk_limit and point(o.get("back"), "back")):
            target = plan.get("target_gate") or o["player"]
            inspected = row.setdefault("inspected", [])
            if plan.get("near_gate") and all(map_distance(target, p) > 12 for p in inspected):
                inspected.append(target)
                self.phase, self.destination = "inspect_gate", name
                self.walking_to_gate = True
                self.attempts, self.gate_hand_sent = 0, False
                self.approached_circle = False
                return self.click("back", o["back"], f"{name} · 靠近灰阵，核实阵心和手掌")
            heading = point(plan.get("heading"), "walk")
            if heading:
                # 入口处先沿已核实的道路离开红剑区域，防止边缘线索覆盖反向走位。
                row["leaving_exit"] = any(map_distance(o["player"], p) < 21 for p in o.get("exits", {}).values())
                if self.pack == 17 and name == "试炼之路" and map_distance(o["player"], [362.5,511.1]) < 21:
                    # 出生时红剑也可能被挡住。只限制反向边缘走位，不凭此推测出口可点击。
                    row["leaving_exit"] = True
                row["track"].append(o["player"])
                self.walking_to_gate = bool(plan.get("toward_gate"))
                if plan.get("target_gate"):
                    self.approached_circle = self.gate_hand_sent = False
                self.phase, self.heading = "survey_walk", heading
                self.segment, self.segment_steps = plan.get("segment"), 0
                label = "灰色魔法阵" if plan.get("toward_gate") else "未巡视的宝箱区域"
                if plan.get("castle_approach"):
                    row.setdefault("castle_start", len(row["track"]) - 1)
                    label = "城门南侧楼梯上方的控制室"
                elif plan.get("mine_approach"):
                    row.setdefault("mine_start", len(row["track"]) - 1)
                    label = "坍塌的矿山北侧入口"
                elif self.hunt_chests and not self.walking_to_gate:
                    _, guide = guide_for(self.packs, self.pack, name)
                    row["guide_hint"] = guide.get("hint", "")
                    label = "攻略宝箱点" if plan.get("chest_view") else "尚未查看的路段"
                    if row["guide_hint"]:
                        label += " · " + row["guide_hint"]
                return self.click("back", o["back"], f"{name} · 根据道路走向{label}")
        if o.get("castle_check"):
            if ((plan or {}).get("at_castle_door") and self.physical == name and not row.get("door_attempt")):
                self.phase = "castle_door"
                row["door_attempt"] = True
                return self.click("back", o["back"], "城门南侧 · 从楼梯顶核对控制室白门")
            return pause("罗坦城门 · 尚未确认控制室入口，保留已核实的城门计数。")
        if o.get("mine_check"):
            if (o.get("at_mine_door") and self.physical == name and not row.get("door_attempt")):
                self.phase = "mine_door"
                row["door_attempt"] = True
                return self.click("back", o["back"], "北桥对岸 · 从场景核对坍塌矿山入口")
            return pause("加尔顿山后段 · 尚未确认通往北侧白门的路，请核实吊桥及入口。")
        icons = o.get("gates") or ([o["gate"]] if o.get("gate") else [])
        if self.hunt_chests:
            # 当前地图不为已亮阵绕路。跨区仅允许使用已开放的图标去有缺口的地图。
            icons = [] if self.physical == name or not (self.needs_search(row) or
                     not self.atlas_mode and row["dim_gates"]) or row["checked"] else [
                xy for xy in icons if not any(map_distance(xy, dim) < 14 for dim in row["dim_gates"])]
        if self.physical == name and row["dim_gates"] and not row["checked"]:
            # 图标模板多为已亮的阵。路径短暂断开时先查漏，不回传到来时的阵。
            icons = []
        for icon in icons:
            xy = point(icon, "gate")
            if (not xy or any(math.dist(xy, prev) < 22 for prev in row["tried_icons"])
                    or any(map_distance(xy, prev) < 13 for prev in row["lit_icons"])):
                continue
            # 阵中心通常被头像覆盖，脚下亮阵不排除本区另有一个未亮的阵。
            self.phase, self.destination = "navigate", name
            self.attempts, self.gate_hand_sent = 0, False
            self.approached_circle = self.menu_sent = False
            self.target_icon = xy
            row["tried_icons"].append(xy)
            if (self.overlap and name == self.physical == self.overlap[0] and o.get("safe_zone")
                    and math.dist(xy, self.overlap[1]) < 12 and not row.get("board_attempt")):
                self.overlap = None
                return self.via_board(o)
            return self.click("gate", xy, f"{name} · 点击魔法阵图标自动寻路")
        if self.physical == name:
            # 剩余攻略点均在封锁区时留下缺口，不触发主线，也不把地图标成满箱。
            if o.get("behind_doors"):
                row["checked"] = True
                row["story_block"] = "追赶拉德尔期间东北两扇门关闭，门后宝箱待复查"
            if self.needs_search(row) and not row["checked"]:
                self.phase = "search"
                return self.click("back", BACK, f"{name} · 返回场景，按攻略查找遗漏")
            row["checked"] = True
            if self.hunt_chests:
                remaining = []
                if self.needs_search(row):
                    remaining.append(row.get("story_block") or "攻略宝箱尚待复查")
                if row["dim_gates"]:
                    remaining.append("仍有灰色阵点")
                row["pending_reason"] = "，".join(remaining)
            elif row["dim_gates"]:
                row["pending_reason"] = "仍有灰色阵点"
            elif self.chests and row["chests"] and row["chests"][0] < row["chests"][1]:
                row["pending_reason"] = "宝箱尚未收齐"
        # 重玩剧情时，布伦城东北角的金色标记只会选中任务。先沿已开启的城镇阵到达
        # 东侧，再逐帧核对实景道路。仅在游戏确实读出下水道标题后才算跨区。
        if (self.atlas_mode and self.hunt_chests and self.pack == 3 and name == self.physical == "布伦城"
                and self.pending_areas.intersection({"布伦下水道", "布伦下水道深处"})
                and "布伦下水道" in o.get("exits", {}) and o.get("player")):
            east = next((g for g in row["map_icons"] if map_distance(g, (408, 529)) < 12
                         and not any(map_distance(g, dim) < 12 for dim in row["dim_gates"])), None)
            if east and o["player"][0] < 380 and not row.get("east_gate_tried"):
                row["east_gate_tried"] = True
                self.phase, self.destination, self.target_icon = "navigate", name, east
                self.attempts, self.walking_to_gate = 0, False
                row["tried_icons"].append(east)
                return self.click("gate", east, "布伦城 · 前往下水道附近的已亮阵")
            self.phase = "sewer_entry"
            return self.click("back", o["back"], "布伦城 · 沿东北侧道路前往下水道入口")
        # 旅馆、酒馆没有战斗区出口。可在同章其他页面选择经图标和地名核实的入口，
        # 但必须由游戏确认寻路、从实景重开地图后才能登记到访。
        if self.scope != "current" and (self.physical == name or self.hunt_chests and self.physical):
            for label, xy in o.get("exits", {}).items():
                target = area_name(label)
                _, entry = guide_for(self.packs, self.pack, target)
                # 盘点用攻略主名，红剑显示完整地名。仅接受同章攻略中明确列出的别名。
                if self.atlas_mode and target in entry.get("aliases", []):
                    target = entry["name"]
                if (not target or target in (name, self.physical) or target in row["tried_exits"]
                        or not point(xy, "gate")):
                    continue
                tower = self.pack == 6 and re.fullmatch(r"施塔因之塔第(?:[1-9]|1[0-3])[层層]", target)
                # 研究设施、量产设施和保管区只有同一个绿屋入口。仅从角色实际
                # 所在页借道，进房后重新核对出口，绝不直接假定到达某个战斗区。
                lab = (self.atlas_mode and self.pack == 15 and self.physical == name
                       and target in ("血刻印房间", "血刻印房間")
                       and name in ("科库托斯研究设施", "科庫托斯研究設施", "血刻印量产设施", "重要保管区")
                       and bool((self.pending_areas - {name}) & {"血刻印量产设施", "重要保管区"}))
                if not (entry or tower or lab or self.physical == name and target in self.hints):
                    continue
                destination = self.record(target)
                # 12 层下行至 10 层时需经过 11 层。仅在实地图上识别到相邻出口时中转。
                transit = lab or (tower and self.physical == name and "施塔因之塔第10层" in self.pending_areas
                           and (name, target) in {("施塔因之塔第13层", "施塔因之塔第12层"),
                                                   ("施塔因之塔第12层", "施塔因之塔第11层")})
                if (self.pack == 9 and self.physical == name == "加尔顿山前段"
                        and target == "加尔顿山后段" and "坍塌的矿山" in self.pending_areas):
                    # 后段已满仍需借道，不重复搜索其已开箱位。
                    transit = True
                if (self.atlas_mode and self.pack == 11 and name in ("罗坦王城", "城下镇")
                        and target == "城门" and "第二城门控制室" in self.pending_areas):
                    # 控制室只能从城门南面进入，城门本身满箱也允许借道。
                    transit = True
                if self.atlas_mode and self.pack == 14 and self.physical == "剑之神殿左侧回廊":
                    # 从左廊预览页直接点右廊会在巡逻区反复被送回入口。先实际回到中央，
                    # 下一次开图确认所在地后才可点右廊。中转不重新搜索中央已开的箱子。
                    if target == "剑之神殿右侧回廊":
                        continue
                    if (name == self.physical and target == "剑之神殿中央回廊"
                            and "剑之神殿右侧回廊" in self.pending_areas):
                        transit = True
                if self.atlas_mode and target not in self.pending_areas and not transit:
                    continue
                if (destination["checked"] and not transit or
                        self.physical != name and destination["visited"] and not self.needs_search(destination)):
                    continue
                if ("covered_trial" in o and self.physical == name == "封印祭坛" and target == "试炼之路"):
                    # 在总览认出出口后，改从当前实景确认桥头红剑。点击后还须重新核对到达页。
                    self.phase = "trial_door"
                    return self.click("back", BACK, "封印祭坛 · 实地核对试炼之路的桥头红剑")
                row["tried_exits"].append(target)
                self.phase, self.destination = "cross", target
                self.attempts = 0
                return self.click("gate", xy, f"经已标明的地图出口前往{target}")
        return self.next_page(o, name)

    def missing_chests(self, pack):
        """按游戏读数核对整章。没有翻到的攻略区域也保留在缺口中。"""
        required = {a["name"] for p in self.packs if p["id"] == pack
                    for a in p.get("areas", []) + p.get("towns", [])}
        for record in self.records.values():
            if record["pack"] != pack:
                continue
            count = record["chests"]
            if self.atlas_mode and record.get("counter_status") == "unknown":
                return True
            if valid_counter(count):
                if count[0] < count[1]:
                    return True
                _, entry = guide_for(self.packs, pack, record["area"])
                required.discard(entry.get("name"))
        return bool(required)

    def next_page(self, o, name):
        """枚举可见页面。结束这一章只说明翻页结束，保留所有未实到标记。"""
        if self.scope == "current":
            return self.finish()
        # 从当前页向右，右端折返向左。两侧都能循环时用标题集合封顶。
        if not self.going_left and (not o.get("right") or name in self.map_views):
            self.going_left = True
            self.map_views.clear()
        direction = "left" if self.going_left else "right"
        if o.get(direction) and name not in self.map_views:
            self.map_views.add(name)
            return self.click(direction, o[direction], f"{name} · 查看相邻分区")
        incomplete = self.hunt_chests and self.missing_chests(self.pack)
        if incomplete:
            self.deferred.add(self.pack)
        else:
            self.scanned.add(self.pack)
        if self.chapter:
            return self.finish()
        self.phase = "exit"
        if incomplete:
            return self.click("back", BACK, f"第 {self.pack} 章仍有未确认的宝箱，记录缺口后尝试其他章节")
        return self.click("back", BACK, f"第 {self.pack} 章 · 结束本轮分区巡查")

    def needs_search(self, row):
        count = row["chests"]
        if self.atlas_mode:
            return valid_counter(count) and count[0] < count[1]
        if self.hunt_chests:
            return count[0] < count[1] if count else bool(row["guide_chests"])
        if row.get("safe_zone") and not count and not row["guide_chests"] and row["gate"] == "lit_on_site":
            return False
        return bool(row["dim_gates"] or (row["historical_warning"] and row["gate"] != "lit_on_site" and not row["tried_icons"])
                    or self.chests and (not count or count[0] < count[1]))

    def recheck_chest(self):
        self.phase, self.attempts = "verify", 0
        self.refresh_chest = False
        self.verify_chest = (self.physical, self.record(self.physical)["chests"])
        self.destination = ""

    def release_target(self):
        """改道后允许用下一张地图重新定位原目标，不能直接重放旧坐标。"""
        if self.destination and self.target_icon:
            self.record(self.destination)["tried_icons"].remove(self.target_icon)
            self.target_icon = None
            self.map_views.clear()

    def relocate(self, minimap):
        """长时间原地踏步时只重定位，重新读图后才能计划新动作。"""
        row = self.record(self.physical)
        self.phase, self.after_walk, self.last_heading = "verify", False, None
        row["relocations"] = row.get("relocations", 0) + 1
        if row["relocations"] >= 3:
            row["pending_reason"] = "多次重新定位后没有前进"
            row["model_stalled"] = True
        return self.click("minimap", minimap, "走位持续未推进，展开地图重新定位")

    def field(self, o):
        if self.phase == "trial_door":
            if (self.pack != 17 or self.physical != "封印祭坛" or self.survey or not self.atlas_mode
                    or "试炼之路" not in self.pending_areas or not point(o.get("trial_door"), "trial_door")):
                return pause("未确认封印祭坛桥头红剑，保留本章进度。")
            self.record(self.physical)["tried_exits"].append("试炼之路")
            self.phase, self.destination, self.attempts = "cross", "试炼之路", 0
            return self.click("trial_door", o["trial_door"], "从桥头红剑进入试炼之路，重新核对区域")
        if self.physical == "试炼之路" and self.pack == 17 and point(o.get("trial_ground"), "walk"):
            row = self.record(self.physical)
            row["skirt_steps"] = row.get("skirt_steps", 0) + 1
            self.phase, self.after_walk = "verify", True
            self.heading = self.segment = self.last_heading = None
            return self.click("walk", o["trial_ground"], "沿祭坛台阶南侧靠近石柱旁的箱子")
        if self.phase == "castle_door":
            # 只在第十一章实地核对过的楼梯顶端走进白门。
            if (self.pack != 11 or self.physical != "城门" or self.survey or not self.atlas_mode
                    or "第二城门控制室" not in self.pending_areas
                    or not point(o.get("castle_door"), "castle_door")):
                return pause("未确认城门南侧楼梯上方的白门，保留进度。")
            self.phase, self.destination, self.attempts = "cross", "第二城门控制室", 0
            return self.click("castle_door", o["castle_door"], "经城门南侧白门进入控制室，重新读图")
        if self.phase == "mine_door":
            if (self.pack != 9 or self.physical != "加尔顿山后段" or self.survey
                    or "坍塌的矿山" not in self.pending_areas or not point(o.get("mine_door"), "mine_door")):
                return pause("未确认北桥对岸的矿山白门，保留当前地图。")
            self.phase, self.destination, self.attempts = "cross", "坍塌的矿山", 0
            return self.click("mine_door", o["mine_door"], "沿白门下方地面进入坍塌矿山，重新读图")
        if self.phase == "sewer_entry":
            # 区域特有的远端路面只能由当前帧本地路标识别解锁，绝不放大通用走路范围。
            if (self.pack != 3 or self.physical != "布伦城" or self.survey or not self.atlas_mode
                    or not self.pending_areas.intersection({"布伦下水道", "布伦下水道深处"})):
                return pause("下水道入口与当前寻宝目标不符，停止移动")
            row = self.record(self.physical)
            step = tuple(o.get("exit_step") or ())
            if step not in BRUN_EXIT_POINTS:
                if row.get("entry_check"):
                    return pause("尚未辨认出布伦城东北侧街道，保留进度")
                row["entry_check"] = True
                self.phase = "verify"
                return self.click("minimap", o.get("minimap"), "核对是否已进入布伦下水道")
            history = row.setdefault("entry_steps", [])
            if len(history) >= 8 or history.count(step) >= 2:
                return pause("布伦城路标重复，未确认已通过拱门")
            history.append(step)
            row["entry_check"] = False
            if step == BRUN_EXIT_POINTS[-1]:
                self.phase, self.destination, self.attempts = "cross", "布伦下水道", 0
            return ActionDecision(scene="collection", source="fast_path", action="click",
                                  fast_path_rule="collect_sewer_entry", x=step[0], y=step[1],
                                  thought="按已确认的街道路标走向下水道拱门", confidence=.99)
        if (self.physical and self.hunt_chests and self.chests and self.atlas_mode
                and point(o.get("chest_lock"), "hand") and not o.get("moving")):
            # 与普通箱体一样，锁孔只代表可以交互。成功仍以同区复读计数为准。
            self.release_target()
            self.walking_to_gate = False
            self.heading = self.segment = self.last_heading = None
            self.after_walk = False
            self.recheck_chest()
            return self.click("hand", o["chest_lock"], "已贴近攻略箱位，点击锁孔后回图核数")
        if self.physical and point(o.get("terrace_ground"), "walk"):
            # 一次短移使白色锁链离开任务按钮，再用新帧独立检查箱体。
            self.record(self.physical)["terrace_checked"] = True
            self.heading = self.segment = self.last_heading = None
            self.phase, self.after_walk = "verify", True
            return self.click("walk", o["terrace_ground"], "酒馆露台金箱被遮挡，向东北短移避开快速探索")
        if self.phase == "choose" and self.resume_pack and point(o.get("minimap"), "minimap"):
            self.phase, self.opened_map = "resume", True
            return self.click("minimap", o["minimap"], "核对上次未完成的章节及当前真实位置")
        if self.phase == "waypoint":
            self.phase = "list"
            return self.click("waypoint", o.get("waypoint"), "打开小地图旁的寻路列表")
        if self.phase in ("choose", "exit"):
            self.phase = "choose"
            return self.click("pack_button", o.get("pack_button"), "打开快速卡带栏")
        # 箱子被边缘控件挡住时，只点角色和箱子之间的一小段地面，每次都重新识别。
        clue = o.get("chest_direction")
        if (clue and self.phase == "survey_walk" and self.heading and self.atlas_mode
                and self.records.get(self.key(self.physical), {}).get("leaving_exit")
                and (clue[0]-500)*(self.heading[0]-500) + (clue[1]-528)*(self.heading[1]-528) < 0):
            # 试炼之路门前的箱子位于画面右边，朝它短移会直接回到已清空的祭坛。
            clue = None
        if not clue:
            self.edge_steps = 0
        elif (self.hunt_chests and self.edge_steps < 3 and not o.get("chest") and not o.get("edge_chest")
              and (self.phase == "survey_walk" or self.phase == "verify" and self.after_walk
                   or self.phase == "search" and o.get("edge_at_view"))):
            dx, dy = clue[0]*1.28 - 640, clue[1]*.72 - 380
            scale = min(.55, 250/max(1, abs(dx)), 130/max(1, abs(dy)))
            ground = [(640+dx*scale)/1.28, (380+dy*scale)/.72]
            if math.hypot(dx, dy) > 100 and point(ground, "walk"):
                self.edge_steps += 1
                self.phase, self.after_walk = "verify", True
                self.heading = self.segment = self.last_heading = None
                return self.click("walk", ground, "朝画面边缘的宝箱靠近，避开界面按钮")
        # 走完一步的首帧就检查视野，避免重开地图时漏过边缘宝箱和阵心。
        if (self.walking_to_gate and self.physical and (o.get("gate_ground") or o.get("dark_gate"))
                and not o.get("chest") and not o.get("edge_chest")):
            # 只有身旁出现实地暗阵，才为被头像挡住的攻略标记补充未点亮证据。
            row = self.record(self.physical)
            target = (row.get("last_plan") or {}).get("target_gate")
            if target and row.get("last_player") and map_distance(target, row["last_player"]) <= 20:
                row["seen_dim"] = merge_gates([*row.get("seen_dim", []), target])
                if self.phase == "survey_walk":
                    self.phase, self.destination = "navigate", self.physical
                    self.heading = self.segment = None
                    self.attempts = 0
        if self.after_walk and self.phase == "verify":
            self.after_walk = False
            if self.hunt_chests and (point(o.get("chest"), "chest") or point(o.get("edge_chest"), "edge_chest")):
                self.phase = "search"
            elif o.get("lit_gate") is True:
                self.lit_on_arrival = True
            elif ((not self.hunt_chests or self.walking_to_gate or o.get("dark_gate"))
                  and (o.get("dark_gate") or point(o.get("gate_ground"), "walk"))):
                self.phase, self.destination = "navigate", self.physical
                self.walking_to_gate = True
                self.attempts, self.gate_hand_sent, self.approached_circle = 0, False, False
            elif self.chests and (point(o.get("chest"), "chest") or point(o.get("edge_chest"), "edge_chest")):
                self.phase = "search"
            elif self.hunt_chests and self.segment_steps < 3 and not o.get("hand"):
                follow = continue_segment(self.segment, o.get("motion"))
                if follow and point(follow[1], "walk"):
                    self.segment, heading = follow
                    self.segment_steps += 1
                    # 每次均按新帧修正方向。多次走位的合计位移不能用作单次投影比例。
                    self.after_walk, self.last_heading = True, None
                    return self.click("walk", heading, "小地图确认前进，继续沿攻略路线移动")
        if self.phase in ("enter", "audit", "verify"):
            self.opened_map = True
            self.glowing = bool(o.get("gate_glow") and o.get("hand"))
            if o.get("lit_gate") is True and (self.phase != "verify" or self.destination):
                self.lit_on_arrival = True
            if self.phase == "enter":
                self.phase = "audit"
            return self.click("minimap", o.get("minimap"), "展开小地图，核对分区、传送阵和宝箱数")
        if self.phase == "browse":
            return pause("地图意外关闭，等待重新定位。")
        chest = point(o.get("chest"), "chest") if self.chests else None
        edge = point(o.get("edge_chest"), "edge_chest") if self.chests else None
        if self.phase == "approach":
            if not chest and not edge and (o.get("model") or self.hunt_chests) and o.get("minimap"):
                # 有些箱子点一下就会拾取。附近的任务标志此时也可能亮起手掌。
                self.recheck_chest()
                return self.click("minimap", o["minimap"], "箱体已离开视野，先核对计数")
            if (chest and o.get("near_chest") is True and o.get("hand")
                    and not (o.get("lit_gate") or o.get("gate_glow") or o.get("possible_gate") or o.get("dark_gate"))
                    and math.dist(chest, (500, 515)) < 165):
                self.recheck_chest()
                return self.click("hand", o["hand"], "已贴近闭合宝箱，点手掌后回地图核数")
            self.attempts += 1
            if (self.hunt_chests and self.attempts == 1 and chest and not o.get("hand")
                    and not o.get("model") and not o.get("moving") and not o.get("near_chest")
                    and math.dist(chest, (500, 515)) > 85):
                return self.click("chest", chest, "箱体仍在远处，从稳定画面重新定位一次")
            if self.attempts <= 2:
                return wait("等待走近宝箱，核对箱体和交互手掌")
            if self.hunt_chests and o.get("minimap"):
                self.recheck_chest()
                return self.click("minimap", o["minimap"], "未确认交互手掌，回图复核计数和后续路线")
            return pause("无法同时确认近处箱体与手掌，未开箱。")
        if self.phase == "inspect_gate":
            self.phase = "navigate"
        if self.phase == "navigate" and o.get("gate_glow") and o.get("hand"):
            self.phase, self.glowing = "verify", True
            return self.click("minimap", o.get("minimap"), "阵心发光且可交互，回图复核阵点")
        if self.phase == "navigate" and o.get("lit_gate") is True:
            self.phase = "verify"
            self.lit_on_arrival = True
            return self.click("minimap", o.get("minimap"), "已看到脚下亮阵，回地图核对区域")
        if self.hunt_chests and self.physical and (chest or edge):
            row = self.record(self.physical)
            last = row.get("ignore_chest_at")
            if last and row.get("last_player") and map_distance(last, row["last_player"]) < 20:
                chest = edge = None
        if chest or edge:
            self.release_target()
            self.heading = None
            self.phase = "approach"
            self.attempts = 0
            # 点箱后可能马上触发自动战斗，来不及等手掌出现。此刻缓存开箱前的读数，
            # 战斗胜利本身不算开箱，仍须从同区地图读出相同总数和更高的实收数。
            if self.hunt_chests and self.physical and valid_counter(self.record(self.physical)["chests"]):
                self.verify_chest = (self.physical, list(self.record(self.physical)["chests"]))
                self.refresh_chest = False
            return self.click("chest" if chest else "edge_chest", chest or edge, "发现沿途的闭合宝箱，走近核对")
        if self.phase == "survey_walk":
            # 每个方向仅用一次，下一步先查沿途宝箱并重新定位。
            heading, self.heading = self.heading, None
            if (self.hunt_chests and heading and o.get("hand") and 435 <= heading[0] <= 565
                    and heading[1] < 415):
                # 上方的手掌气泡及其物件会截获走路点击。改点侧前方地面后立刻重读地图。
                heading = [415 if heading[0] <= 500 else 585, max(350, heading[1])]
                self.segment = None
            self.phase = "verify"
            self.after_walk, self.last_heading = True, heading
            return self.click("walk", heading, "沿当前可见道路短步移动，再开图核对位置")
        if self.phase == "navigate":
            if self.hunt_chests and not self.walking_to_gate:
                # 从其他地图传来后立刻读取新区域，避免反复操作传送阵。
                self.phase = "verify"
                return self.click("minimap", o.get("minimap"), "核对寻宝目的地及宝箱进度")
            circle = point(o.get("circle"), "circle") or point(o.get("gate_ground"), "walk")
            if circle and math.dist(circle, (500, 540)) > 80 and not self.approached_circle:
                self.approached_circle = True
                return self.click("circle", circle, "已识别附近魔法阵，走近阵心核对")
            if self.from_board and not self.approached_circle:
                # 与 MFABD2 的 Collect_WayPoint_ExplorationBoard_Arrived_NavMap 一致。
                # 告示板只是中途落点。即使手掌亮起，也不能当作传送阵交互。
                self.release_target()
                self.phase = "verify"
                return self.click("minimap", o.get("minimap"), "告示板附近未见阵心，重新打开地图定位传送阵")
            if (o.get("dark_gate") is True and o.get("hand") and not o.get("possible_gate")
                    and not self.gate_hand_sent):
                self.gate_hand_sent = True
                self.attempts = 0
                return self.click("hand", o["hand"], "已到未点亮的魔法阵，点交互并复查")
            self.attempts += 1
            if self.attempts <= 3:
                return wait("等待传送阵到达或点亮反馈")
            self.phase = "verify"
            return self.click("minimap", o.get("minimap"), "没有点亮证据，重新核实所在区域")
        if self.phase == "cross":
            self.attempts += 1
            if self.attempts < 2:
                return wait("等待分区切换")
            self.phase = "verify"
            return self.click("minimap", o.get("minimap"), "核对实际到达的地图")
        row = self.record(self.physical)
        if not self.hunt_chests and o.get("gate_ground") and not row.get("ground_attempt") and row["gate"] != "lit_on_site":
            row["ground_attempt"] = True
            self.gate_hand_sent = False
            self.destination, self.phase = self.physical, "navigate"
            self.attempts = 0
            return self.click("walk", o["gate_ground"], "走近视野内未点亮的固定传送阵")
        _, info = guide_for(self.packs, self.pack, self.physical)
        walk = point(o.get("walk"), "walk")
        if (self.chests and info.get("hint") and walk and len(row["walks"]) < 8 and not row.get("model_stalled")
                and self.has_chest_route()):
            # 同一点往往意味着继续沿同一方向前进。由带时间和小地图证据的护栏识别停滞。
            row["walks"].append(walk)
            if self.hunt_chests and row.get("itinerary"):
                # 地图仍有明确的下一站，模型只负责一步脱困，及时交回道路规划。
                self.phase, self.after_walk = "verify", True
                self.segment = self.last_heading = None
                row["leg_start"] = len(row["track"])
            return self.click("walk", walk, f"{self.physical} · 按攻略短距离走位，沿途检查")
        if self.hunt_chests and self.needs_search(row) and row.get("search_rechecks", 0) < 2:
            # 一次看不见箱体，可能是开图时头像挡住路面。放弃本次方向，重新获取路网。
            row["search_rechecks"] = row.get("search_rechecks", 0) + 1
            self.phase = "verify"
            self.last_heading = self.segment = None
            if len(row.get("itinerary", [])) > 1:
                row["itinerary"].append(row["itinerary"].pop(0))
            return self.click("minimap", o.get("minimap"), "暂时看不到箱体，重读地图并尝试其他攻略点")
        row["checked"] = True
        self.phase = "verify"
        return self.click("minimap", o.get("minimap"), "本区暂无可确认的新落点，复查地图计数")


def interrupted_walk(directory, fast, img):
    """仅在定向热修首帧核对原进程最后一次走位，不能凭旧截图直接操作。"""
    from PIL import Image
    try:
        # 只接受最后一步技术停顿之前的一次走位，中间不得有其他点击。
        trace = directory / "trace.jsonl"
        if trace.is_symlink():
            return False
        with trace.open("rb") as stream:
            stream.seek(max(0, trace.stat().st_size - 65536))
            lines = stream.read().splitlines()
        last = json.loads(lines[-1])
        if last.get("action") != "pause_for_human" or last.get("thought") != "当前不在可操作的地图上，请返回行走画面。":
            return False
        for raw in reversed(lines[-10:-1]):
            row = json.loads(raw)
            if row.get("action") == "wait" and row.get("fast_path_rule") == "collection_wait":
                continue
            if row.get("action") != "click" or row.get("fast_path_rule") != "collect_walk":
                return False
            file = directory / f"step_{row['step']:03d}.jpg"
            if file.is_symlink():
                return False
            with Image.open(file) as before:
                if before.size != (1280,720):
                    return False
                prior = np.asarray(before.convert("RGB"))[:, :, ::-1].copy()
            # 原图需有手掌，且现在的小地图与走位前保持一致，证明没有换区或搬离原位。
            seen = observe(fast, prior)
            if not seen.get("hand") or not seen.get("minimap"):
                return False
            # 小地图背景半透明，待机镜头会改变亮度。只比较头像周围道路的重叠率。
            old = _minimap_roads(Image.fromarray(prior[:,:,::-1]), seen["minimap"])
            new = _minimap_roads(Image.fromarray(img[:,:,::-1]), seen["minimap"])
            if not old or not new or old[0] != 94:
                return False
            a, b = old[1], new[1]
            return bool(2*(a & b).sum() >= .95*(a.sum()+b.sum()))
    except (OSError, ValueError, IndexError, TypeError, KeyError, AttributeError):
        return False
    return False


class MapCollector:
    def __init__(self, config, scope, run_dir, chapter=None, *, survey=False, hunt_chests=False, atlas_profile=None):
        self.config = config
        self.path = run_dir / "collection.json"
        self.native, self.delays = navigation(config.mfabd2_root / "resource/base/image")
        packs = json.loads(GUIDE.read_text(encoding="utf-8"))["packs"] if config.enable_knowledge_base else []
        self.route = Route(scope, config.enable_field_chests, packs, missing_gates(config.mfabd2_root), chapter,
                           survey=survey, hunt_chests=hunt_chests)
        self.route.profile = atlas_profile or "default"
        self.atlas = self.session = None
        source = os.environ.get("_BD2_HOTFIX_FROM", "")
        self.resumed_from = restore_progress(self.route, run_dir, config)
        if atlas_profile is not None and (survey or hunt_chests):
            self.atlas = TreasureAtlas(run_dir.parent, atlas_profile, packs, read_only=config.dry_run)
            self.session = AtlasSession(self.atlas)
            # 仅本次运行指定的热更新可接续暂不可进入的章节清单。
            self.session.start(self.route, hotfix=bool(source and self.resumed_from == source))
        # 干跑可显式回放同一条中断记录。实机必须先通过会话、范围和配置匹配。
        self.interrupted_dir = (run_dir.parent / source if re.fullmatch(r"\d{8}_\d{6}(?:_\d{2,6})?", source)
                                and (config.dry_run or self.resumed_from == source) else None)
        self.previous_page = None
        self.changed_page = False
        self.minimap = None
        self.unstable = 0
        self.turns = 0

    def reset_after_takeover(self):
        old = self.route
        self.route = Route(old.scope, old.chests, old.packs, old.hints, old.chapter,
                           survey=old.survey, hunt_chests=old.hunt_chests)
        self.route.records, self.route.scanned = old.records, old.scanned
        self.route.deferred, self.route.revisit = old.deferred, old.revisit
        if old.hunt_chests and old.scope != "current" and old.phase != "exit":
            # 人工接管可能已经换区，只有重新读到同章地图才接续。不要直接选择下一张卡。
            self.route.resume_pack = old.pack or old.resume_pack
            row = old.records.get(old.key(old.physical))
            if row and row.get("checked") and old.needs_search(row):
                # 人工绕过障碍后，同一张缺箱地图可以重新规划。保留开箱证据与已满地图。
                row.update(checked=False, search_rechecks=0, itinerary=[], track=[], leg_start=0)
        if self.session:
            self.route.atlas_mode = True
            self.route.profile = old.profile
            if old.scope != "current":
                self.session.prepare(self.route, locate=True, taking_over=True)
        self.previous_page = None
        self.unstable = 0

    def decide(self, fast, client, pil, bgr, *, recapture=None, guard=None, expert=None, timings=None):
        if not self.config.dry_run and mfabd2_active(self.config.mfabd2_root):
            return pause("MFABD2 近期仍在发出点击，已暂停以免两个任务同时操作。")
        route = deepcopy(self.route) if self.config.dry_run else self.route
        if self.session and route.phase == "exit":
            self.session.prepare(route)
            route.phase, route.pack = "choose", None
            route.physical = route.area = ""
            route.opened_map = False
        obs = inspect_frame(fast, client, pil, bgr, route,
                            expert=expert if self.config.enable_expert else None, timings=timings)
        if (obs["scene"] == "packs" and route.phase == "choose" and obs.get("story_selected")
                and recapture and not self.config.dry_run):
            # 滑动惯性会在 OCR 期间把下一张卡移到准星下。移动中的帧不计入两端扫描。
            fresh, frame, _ = recapture()
            if (fresh.size != pil.size or frame is None
                    or not shelf_still(fast._template_frame(bgr), fast._template_frame(frame))):
                self.unstable += 1
                if self.unstable > 5:
                    return pause("剧情卡栏持续移动，已放弃旧坐标。")
                return wait("等待剧情卡栏停止滑动，再核对编号和封面", "collect_settle")
        # 目的地弹窗首帧偶有 OCR 漏字。只在同一静止画面补读一次，不跨转场延长授权。
        if (obs["scene"] == "unknown" and route.requested_travel and recapture and not self.config.dry_run
                and route.phase in ("cross", "navigate")):
            time.sleep(.2)
            fresh, frame, _ = recapture()
            if fresh.size == pil.size and compute_frame_mse(pil, fresh) < 10:
                checked = inspect_frame(fast, client, fresh, frame, route, timings=timings)
                if checked["scene"] == "travel":
                    obs = checked
        if self.interrupted_dir and obs["scene"] == "carrying" and route.hunt_chests:
            obs["interrupted_walk"] = interrupted_walk(self.interrupted_dir, fast, fast._template_frame(bgr))
        if not self.config.dry_run:
            self.interrupted_dir = None
        self.minimap = point(obs.get("minimap"), "minimap") if obs["scene"] == "field" else None
        roads = None
        if route.hunt_chests and self.minimap and pil is not None and not obs.get("moving"):
            # 已核对大号小地图和区域地图的比例。其他布局仍按每步定位。
            roads = _minimap_roads(pil, self.minimap)
            if roads and roads[0] == 94 and route.after_walk and route.phase == "verify":
                obs["motion"] = minimap_displacement(route.previous_roads, roads)
        route.previous_roads = None
        if obs.get("model") and not self.config.dry_run and recapture:
            # 任何模型推理期间，用户切页、人物移动或交互键变化时废弃旧坐标。
            settling = False
            try:
                fresh, frame, _ = recapture()
                check = observe(fast, frame)
                settling = (fresh.size == pil.size and check["scene"] == obs["scene"] == "field"
                            and check.get("minimap") and not check.get("moving") and not obs.get("moving"))
                changed = (fresh.size != pil.size or compute_frame_mse(pil, fresh) > 240
                           or check["scene"] != obs["scene"] or check.get("hand") != obs.get("hand")
                           or check.get("moving") != obs.get("moving") or check.get("lit_gate") != obs.get("lit_gate"))
            except Exception:
                changed = True
            if changed:
                # 移动结束的提示和镜头淡入可能晚一帧。保留状态重新截屏，绝不复用旧点击。
                self.unstable += 1
                if settling and self.unstable <= 3:
                    return wait("等待镜头稳定，重新识别当前位置", "collect_settle")
                return pause("模型识别期间画面或交互键发生变化，已放弃旧坐标。")
        self.unstable = 0
        if (self.session and route.wanted and route.phase == "choose" and obs["scene"] == "packs"
                and obs.get("story_selected") and obs.get("targets")):
            self.session.choose(route, obs, dry_run=self.config.dry_run)
        if self.session and route.scope == "current" and obs["scene"] == "map":
            # 单图模式只读取已明确匹配的章节，不能进入卡带栏或翻至邻区。
            match, _ = guide_for(route.packs, None, area_name(obs.get("area")))
            if match:
                route.atlas_summary = self.atlas.summary(match["id"])
        decision = route.next(obs)
        if obs.get("map_progress") and guard and not self.config.dry_run:
            # 直道上的小地图可能完全不变，只在走位后实测到头像位移才清理旧走位计时。
            guard.confirm_map_movement()
        if (self.session and not self.config.dry_run and pil is not None
                and decision.fast_path_rule in ("collect_chest", "collect_edge_chest")):
            # 只留下一次待复核点击的证据，不把临时截图放进路线报告。
            self.session.chest_frame = (route.pack, route.physical, pil.copy())
        if self.session and not self.config.dry_run and obs.get("atlas_event"):
            # 只将新截图的攻略投影用于展示。实际走位会在实景重开地图后重新定位。
            if "scan" in obs and fast is not None and isinstance(bgr, np.ndarray):
                _, info = guide_for(route.packs, route.pack, route.area)
                if info:
                    image = fast._template_frame(bgr)
                    display = dict(obs)
                    views = map_targets(image, info, display, {})
                    if views:
                        obs["guide_projection"] = display.get("guide_projection") or {"views": views, "gates": []}
            self.session.store(route, obs, pil)
        if obs.get("expert") and decision.source == "local":
            decision.source = "deepseek_expert"
        # 只替换长时间未移动的走位。其余按钮仍由主循环严格防连点。
        if (decision.fast_path_rule == "collect_walk" and guard and not self.config.dry_run
                and guard.check_repeated_click(decision, minimap=self.minimap)):
            decision = route.relocate(self.minimap)
        if (decision.fast_path_rule == "collect_minimap" and obs.get("minimap")
                and isinstance(bgr, np.ndarray) and not self.config.dry_run):
            # 只保留这个开图动作对应的上一帧，不缓存跨区坐标，不持久化人物图像。
            route.last_field = (fast._template_frame(bgr).copy(), obs["minimap"])
        if decision.action == "click":
            # 地面行走没有自动寻路的 HUD，需要给角色留足走近距离。
            settle = {"collect_chest": 3.6, "collect_edge_chest": 4.2, "collect_walk": 3.0,
                      "collect_sewer_entry": 3.2,
                      "collect_pack": 2.0, "collect_hand": 1.4, "collect_circle": 3.0, "collect_leave": 2.0}
            decision.wait_sec = max(self.delays.get(decision.fast_path_rule, 0), settle.get(decision.fast_path_rule, 0))
            if route.hunt_chests:
                # 限速只作用于确认为走路或开关地图的动作。开箱和确认仍等待交互反馈。
                decision.wait_sec = {"collect_walk": .7, "collect_minimap": .65,
                                     "collect_back": .6}.get(decision.fast_path_rule, decision.wait_sec)
                if decision.fast_path_rule == "collect_back" and route.refresh_chest:
                    decision.wait_sec = 1.8
                if decision.fast_path_rule == "collect_walk":
                    route.previous_roads = roads
        if (not self.config.dry_run and decision.action in ("click", "swipe")
                and mfabd2_active(self.config.mfabd2_root)):
            decision = pause("检测到另一个 MFABD2 任务，放弃本次点击。")
        self.turns += 1
        page = (route.pack, route.area) if obs["scene"] == "map" else None
        self.changed_page = bool(page and self.previous_page and page != self.previous_page)
        self.previous_page = page
        report = dict(dry_run=self.config.dry_run, scope=route.scope, chapter=route.chapter, field_chests=route.chests,
                      # 区分专家是否可用与实际调用次数，便于在接续后核实本轮设置。
                      hunt_expert=bool(route.hunt_chests and self.config.enable_expert and expert is not None),
                      expert_calls=expert.expert_calls if expert is not None and self.config.enable_expert else 0,
                      resumed_from=self.resumed_from, **progress_metadata(route, self.config),
                      survey=route.survey, current_pack=route.pack, physical=route.physical,
                      inventory=route.scan is not None, target_pack=route.wanted, exit_revision=12,
                      missing_areas=sorted(route.pending_areas),
                      unavailable_packs=sorted(self.session.unavailable) if self.session else [],
                      mfabd2_nodes=sorted(self.native),
                      step=self.turns, phase=route.phase, proposed=decision.thought,
                      scanned_packs=sorted(route.scanned), deferred_packs=sorted(route.deferred),
                      revisit_packs=sorted(route.revisit), historical_warnings=route.hints,
                      areas=list(route.records.values()))
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        return decision
