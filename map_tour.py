"""按区域保留攻略顺序。路线坐标只用于选路，绝不直接发送给游戏。"""

import math

from guide_alignment import project_guide
from map_itinerary import order_stops, snap_to_road
from map_path import LEFT, TOP, STEP, cell, floor_grid, _heading, _line_open, plan_walk, reachable


def distance(a, b):
    # 归一化纵横尺度不同，判断抵达和去重均以大地图像素为准。
    return math.hypot(1.28*(a[0]-b[0]), .72*(a[1]-b[1]))


def merge_gates(points, skip=()):
    """实机位置优先，合并攻略和本次已见的阵，略过白环及已核实的目标。"""
    result = []
    for p in points:
        if not any(distance(p, q) <= 12 for q in [*skip, *result]):
            result.append(list(p))
    return result


def map_targets(img, info, obs, row):
    """同区首次读图时将攻略投影到游戏地图，后续沿用，重进任务从当前帧定位。"""
    projected = row.get("guide_projection")
    if not projected and info:
        views, gates = project_guide(img, info["name"])
        if views or gates:
            projected = dict(views=views, gates=gates)
            obs["guide_projection"] = projected
    projected = projected or {}
    # 已亮阵始终优先于攻略假设；头像短暂遮住的原灰阵也不会被忘掉。
    white = obs.get("gates") or ([obs["gate"]] if obs.get("gate") else [])
    known = [*white, *row.get("lit_icons", []), *row.get("activated_icons", [])]
    if obs.get("activated"):
        known.append(obs["activated"])
    if obs.get("dim_gates"):
        obs["seen_dim"] = list(obs["dim_gates"])
    obs["dim_gates"] = merge_gates([*obs.get("dim_gates", []), *row.get("dim_gates", []),
                                    *projected.get("gates", [])], known)
    return projected.get("views") or info.get("chest_views", [])


def departure_plan(img, obs, row, views, gates):
    """实机入口地名覆盖了出生点前的一小段窄路。只向已核对的连通路走一步。"""
    if (obs.get("area") not in ("洞穴神殿", "加尔顿山后段", "剑之神殿中央回廊")
            or row.get("track") or row.get("checked")
            or not views or getattr(img, "shape", None) != (720, 1280, 3)):
        return None
    player = obs["player"]
    if obs["area"] == "剑之神殿中央回廊":
        # 封印室出口的禁行圈盖住出生点。箱子在西侧拱窗下，先离开出口再检查实景。
        exits = obs.get("exits", {})
        door = exits.get("封印指定室")
        if (not door or distance(player, [602/1.28, 163/.72]) > 5
                or distance(door, [610/1.28, 149/.72]) > 4 or distance(player, door) > 18
                or len(views) != 1 or distance(views[0], [572/1.28, 164/.72]) > 5):
            return None
        # 只解除脚下入口的覆盖，要求到箱子前方的水平通道可见。其他出口仍不可穿行。
        others = [p for label, p in exits.items() if label != "封印指定室"]
        grid = floor_grid(img, player, gates, others, road_cache={})
        if not _line_open(grid, cell(player), cell(views[0])):
            return None
        return {"heading": _heading(-24, 0, 14., guided=True), "toward_gate": False, "chest_view": True}
    if obs["area"] == "加尔顿山后段":
        # 角色从南侧红剑上方出生。前段出口名称盖住通向东北的第一格，先核实上方窄道。
        if distance(player, [390 / 1.28, 509 / .72]) > 5:
            return None
        grid = floor_grid(img, player, gates, obs.get("exits", {}).values(), lit_gates=obs.get("gates", ()))
        entry = cell([403 / 1.28, 490 / .72])
        if not _line_open(grid, entry, cell([403 / 1.28, 475 / .72])):
            return None
        _, dist = reachable(grid, entry)
        if not any(snap_to_road(grid, dist, cell(view)) is not None for view in views):
            return None
        return {"heading": _heading(13, -19, 16., guided=True), "toward_gate": False, "chest_view": True}
    if distance(player, [301 / 1.28, 439 / .72]) > 5:
        return None
    # 角色挡住了地名，OCR 不一定能读出出口。必须另见绿色回城图标和白色地名。
    b, g, r = img[420:459, 278:325].astype("int16").transpose(2, 0, 1)
    green = (g > 106) & (g - r > 30) & (g - b > 8)
    white = (r > 182) & (g > 182) & (b > 182) & (abs(r - b) < 14)
    if green[20:35, 15:37].sum() < 12 or white[5:15].sum() < 60:
        return None
    # 在地名外沿选取已经看清的路面，必须沿此路可达至少一个未收集的攻略点。
    grid = floor_grid(img, player, gates, obs.get("exits", {}).values(), lit_gates=obs.get("gates", ()))
    entry = cell([276 / 1.28, 416 / .72])
    if not _line_open(grid, entry, cell([270 / 1.28, 410 / .72])):
        return None
    _, dist = reachable(grid, entry)
    if not any(snap_to_road(grid, dist, cell(view)) is not None for view in views):
        return None
    # 角色出生地始终在门的西北侧。不能向城门方向走，也不允许连点。
    return {"heading": _heading(-15, -15, 16., guided=True), "toward_gate": False, "chest_view": True}


def mine_approach(img, obs, row, *, road_cache=None):
    """北桥已实地核实，先走到对岸，再切回实景核实白门。"""
    if obs.get("area") != "加尔顿山后段" or not obs.get("player"):
        return None
    # 实机白门有两根门柱、拱顶及暗色内侧。红剑标的是狩猎场，不通往矿山。
    white = img[139:156, 463:476].min(axis=2) > 185
    if (white[4:16, :2].sum() < 17 or white[4:16, 10:].sum() < 17
            or white[:4, 3:9].sum() < 6 or white[4:10, 3:9].sum() > 6):
        return None
    # 保留道路形状匹配要求，避免把其他分区的拱门当作矿山入口。
    approach = [459 / 1.28, 164 / .72]
    if road_cache is None:
        road_cache = {}
    road_cache["mountain_bridges"] = True
    stop = {"kind": "passage", "point": approach}
    track = row.get("track", [])
    plan = plan_walk(img, obs["player"], [], obs.get("exits", {}).values(),
                     track[row.get("mine_start", len(track)):],
                     "", False, guided=True, stop=stop, lit_gates=obs.get("gates", ()),
                     road_cache=road_cache)
    if plan and plan.pop("chest_view", False):
        return {**plan, "mine_approach": True}
    return None


def castle_approach(img, obs, row, *, road_cache=None):
    """南面有两扇门。远端门作定位标志，只前往楼梯顶端的第一扇门。"""
    if (obs.get("area") != "城门" or not obs.get("player")
            or getattr(img, "shape", None) != (720, 1280, 3)):
        return None
    # 头像可能盖住第一扇门。验证另一扇白拱门及其内侧阴影，不能把头顶白字当作门。
    icon = img[499:516, 328:341].min(axis=2) > 185
    if (icon[5:15, :3].sum() < 15 or icon[5:15, 10:].sum() < 14
            or icon[:5, 3:10].sum() < 6 or icon[5:11, 3:8].sum() > 6):
        return None
    # 实测返回城门时人物位于 (409,451)。沿图上可达道路上楼，保留栏杆间的空隙。
    approach = [409 / 1.28, 451 / .72]
    if distance(obs["player"], approach) <= 11:
        return {"at_castle_door": True}
    track = row.get("track", [])
    plan = plan_walk(img, obs["player"], [], obs.get("exits", {}).values(),
                     track[row.get("castle_start", len(track)):], "", False, guided=True,
                     stop={"kind":"passage", "point":approach}, lit_gates=obs.get("gates", ()),
                     road_cache=road_cache)
    if plan and plan.pop("chest_view", False):
        return {**plan, "castle_approach": True}
    return None


def itinerary(img, obs, row, views, gates, *, road_cache=None):
    """沿用可达的原路线。擦过箱位、隔墙经过都不应当成已经走到箱子旁。"""
    player = obs["player"]
    trace = row.get("track", []) + [player]
    grid = floor_grid(img, player, gates, obs.get("exits", {}).values(),
                      lit_gates=obs.get("gates", ()), road_cache=road_cache)
    _, dist = reachable(grid, cell(player))
    # 只排除同一条道路上确实靠近过的观察点，不能据此推断箱子已打开。
    def visited(p):
        marker = snap_to_road(grid, dist, cell(p))
        return marker is not None and any(cell(old) in dist and math.dist(marker, cell(old)) <= 2
                                          and _line_open(grid, cell(old), marker) for old in trace)

    chests = [p for p in views if not visited(p)]
    candidates = {"gate": list(gates), "chest": chests.copy()}
    remaining = []
    # 若本次没有新目标，只需从原顺序中删除已到达的站点。
    for stop in row.get("itinerary", []):
        pool = candidates[stop["kind"]]
        match = min(pool, key=lambda p: distance(p, stop["point"]), default=None)
        if match and distance(match, stop["point"]) <= 14 and cell(stop["point"]) in dist:
            remaining.append(stop)
            pool.remove(match)
    if not any(candidates.values()):
        return remaining
    # 新区域、新发现的阵或原来不连通的路线需要根据最新路面重排。
    ordered = order_stops(grid, cell(player), [cell(p) for p in chests], [cell(p) for p in gates])
    result = []
    for kind, (x, y) in ordered:
        # 吸附路面仅用于走到箱子附近。传送阵仍须走到图标中心。
        target = [round((LEFT+(x+.5)*STEP)/1.28, 1), round((TOP+(y+.5)*STEP)/.72, 1)]
        if kind == "gate":
            target = min(gates, key=lambda p: distance(p, target))
        result.append({"kind": kind, "point": list(target)})
    return result
