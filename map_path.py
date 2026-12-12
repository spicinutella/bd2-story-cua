"""根据已确认的导航地图规划一步。仅依赖 NumPy，输出方向，不派发输入。"""
from __future__ import annotations

from collections import deque
import math
import re

import numpy as np

from map_exits import _quest_diamonds

# 网格取自 1280×720 导航面板，和场景点击坐标分开。
# 贫民区的斜巷只有十来个像素宽。6 像素格会在相邻斜线之间漏掉转角。
STEP = 3
LEFT, TOP = 192, 72
DIRECTIONS = ((-1, 0), (0, -1), (1, 0), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1))
COMPASS = {"西北": (-1, -1), "东北": (1, -1), "东南": (1, 1), "西南": (-1, 1),
           "东": (1, 0), "南": (0, 1), "西": (-1, 0), "北": (0, -1)}


def cell(xy):
    """将地图上的归一坐标换成可通行网格的列、行。"""
    return int((xy[0]*1.28 - LEFT)//STEP), int((xy[1]*.72 - TOP)//STEP)


def _road_grids(img, player, gates, exits, lit_gates, road_cache):
    """返回可见道路和完全位于路面内的格子。后者优先用于尽量远离墙边的实际走位。"""
    roi = img[TOP:606, LEFT:642].astype(np.int16)
    b, g, r = roi.transpose(2, 0, 1)
    pale = (g > 144) & (g < 245) & (r-b >= 1) & (r-b < 52) & (abs(r-g) < 22)
    tiles = pale.reshape(roi.shape[0]//STEP, STEP, roi.shape[1]//STEP, STEP).sum(axis=(1, 3), dtype=np.int8)
    yy, xx = np.indices(tiles.shape)
    # 凯洛山入口的金色主线标记恰好盖住唯一的窄路。只有星心两侧都有路面才补齐
    # 菱形覆盖的几格。标记本身绝不成为目标，下面的已知出口禁行圈仍优先。
    for cx, cy in _quest_diamonds(*img[:610, :640].astype(np.int16).transpose(2, 0, 1)):
        x, y = (cx-LEFT)//STEP, (cy-TOP)//STEP
        if not (5 <= x < tiles.shape[1]-5 and 5 <= y < tiles.shape[0]-5):
            continue
        def road(dx, dy):
            return np.count_nonzero(tiles[y+dy-1:y+dy+2, x+dx-1:x+dx+2] >= 5) >= 4

        if any(road(dx, dy) and road(-dx, -dy) for dx, dy in ((4, 0), (0, 4), (3, 3), (3, -3))):
            tiles[abs(xx-x) + abs(yy-y) <= 4] = STEP**2
    # 已亮的白环也会完全挡住一条窄道。它是通行证据，不是新的导航目标。
    for p, size in [(g, 10) for g in gates] + [(g, 18) for g in lit_gates]:
        x, y = cell(p)
        if not (0 <= y < tiles.shape[0] and 0 <= x < tiles.shape[1]):
            continue
        # 已露出道路的旧阵点不覆盖周围墙体。仅有中心的几个亮像素不算露出路面。
        if tiles[max(0,y-1):y+2, max(0,x-1):x+2].sum() < 45:
            tiles[(xx-x)**2 + (yy-y)**2 <= (size/STEP)**2] = STEP**2
    px, py = cell(player)
    radius_sq = (xx-px)**2 + (yy-py)**2
    avatar = radius_sq <= (14/STEP)**2
    if road_cache is not None:
        # 只在本区静态道路形状匹配时沿用头像下方的地形，不缓存截图或上一帧的点击。
        old = road_cache.get("tiles")
        tiles[avatar] = -1
        if old is not None and old.shape == tiles.shape:
            known = (tiles >= 0) & (old >= 0)
            changed = np.count_nonzero(known & ((old >= 5) != (tiles >= 5)))
            if changed <= max(50, np.count_nonzero(tiles >= 5) * .12):
                # 布伦城的头像外沿会挡住紧邻的一格斜路，使内侧路线绕到街区另一边。
                # 外沿只复用先前真实看清的地形，不扩大下方给未知路面补路的范围。
                known_rim = (radius_sq <= (14/STEP + 1)**2) & (old >= 0)
                tiles[known_rim] = old[known_rim]
        road_cache["tiles"] = tiles.copy()
        # 从未看到过的遮挡区域才允许局部补路。已看清的斜墙不可被头像抹去。
        tiles[tiles < 0] = STEP**2
        if 0 <= py < tiles.shape[0] and 0 <= px < tiles.shape[1]:
            tiles[py, px] = STEP**2
    elif 0 <= py < tiles.shape[0] and 0 <= px < tiles.shape[1] and tiles[py, px] < 5:
        tiles[avatar] = STEP**2
    if road_cache and road_cache.get("market_lane"):
        # “燃烧的市场街”会盖住西北长巷。仅恢复实机从阵心走向楼梯的这段路面。
        x, y = LEFT + xx*STEP + STEP//2, TOP + yy*STEP + STEP//2
        tiles[(y >= 382) & (y <= 410) & (abs(x-y+72) <= 5)] = STEP**2
    if road_cache and road_cache.get("mountain_bridges"):
        # 两条吊桥在总览上缩成细线，头像挡住后会被当成断路。只补实机走通过的桥面。
        x, y = LEFT + xx*STEP + STEP//2, TOP + yy*STEP + STEP//2
        west = (x >= 322) & (x <= 343) & (abs(x+y-724) <= 5)
        north = (x >= 438) & (x <= 461) & (abs(x+y-621) <= 5)
        tiles[west | north] = STEP**2
    if road_cache and road_cache.get("temple_bridge"):
        # 第十九章石桥从西北拐角通往蓝树尽头。只恢复已走过的桥，右侧红门仍禁行。
        x, y = LEFT + xx*STEP + STEP//2, TOP + yy*STEP + STEP//2
        tiles[(x >= 514) & (x <= 567) & (abs(x+y-760) <= 6)] = STEP**2
    if road_cache and road_cache.get("inn_lane"):
        # 旅馆西侧有月亮图标，北面仍有一排房间。沿其下的过道接通两侧实测路面。
        x, y = LEFT + xx*STEP + STEP//2, TOP + yy*STEP + STEP//2
        tiles[(x-343)**2 + (y-182)**2 <= 18**2] = STEP**2
    for p in exits:
        x, y = cell(p)
        tiles[(xx-x)**2 + (yy-y)**2 <= (18/STEP)**2] = 0
    if road_cache and road_cache.get("mansion_doors"):
        # 两道东北门和传送阵西北侧的隔墙。遮挡补全不能把关闭的门重新涂成路。
        # 西侧牢房仍可从西南角的走廊绕到，按实机道路重算路径。
        x, y = LEFT + xx*STEP + STEP//2, TOP + yy*STEP + STEP//2
        tiles[(x-y >= 149) | ((abs(x+y-746) < 5) & (x > 377) & (x < 445))] = 0
    return tiles >= 5, tiles == STEP**2


def floor_grid(img, player, gates, exits, *, lit_gates=(), road_cache=None):
    """保留窄通道以便排序，规划实际步伐时再检查墙边的余量。"""
    return _road_grids(img, player, gates, exits, lit_gates, road_cache)[0]


def reachable(grid, start, visited=()):
    """广度优先遍历同一条连通路，斜向不可切过墙角。"""
    x, y = start
    h, w = grid.shape
    if not (0 <= y < h and 0 <= x < w and grid[y, x]):
        return {}, {}
    # 传入此前走过的道路时，多源搜索计算沿道路到最近已巡视位置的距离。
    prev = {start: None}
    prev.update({(a, b): None for a, b in visited if 0 <= a < w and 0 <= b < h and grid[b, a]})
    dist = dict.fromkeys(prev, 0)
    queue = deque(prev)
    while queue:
        x, y = queue.popleft()
        for dx, dy in DIRECTIONS:
            nx, ny = x+dx, y+dy
            if (not 0 <= nx < w or not 0 <= ny < h or (nx, ny) in prev
                    or not grid[ny, nx] or not grid[y, nx] or not grid[ny, x]):
                continue
            prev[nx, ny] = (x, y)
            dist[nx, ny] = dist[x, y]+1
            queue.append((nx, ny))
    return prev, dist


def _line_open(grid, start, end):
    """直线路段也要遵守与广度优先搜索相同的禁止斜穿墙角规则。"""
    x, y = start
    dx, dy = end[0]-x, end[1]-y
    length = max(abs(dx), abs(dy))
    for i in range(1, length+1):
        nx = round(start[0] + dx*i/length)
        ny = round(start[1] + dy*i/length)
        if not (grid[ny, nx] and grid[ny, x] and grid[y, nx]):
            return False
        x, y = nx, ny
    return True


def _delta(a, b):
    """以地图原始像素表示 a 到 b 的位移，避免短距离靠近时损失格内精度。"""
    return (b[0]-a[0])*1.28, (b[1]-a[1])*.72


def _movement(player, track, last_heading, *, guided=False):
    """对照前一次场景点击和地图实测位移，估计每个地图像素对应的场景位移。"""
    # 寻宝模式的小步以领队脚下为原点。矿山里点在画面 y=353 时实测会向北偏移。
    scale = 20. if guided else 14.
    if not track or not last_heading:
        return scale, None
    # 地面点击原点与投影须和 _heading 一致，竖直方向在画面上约压缩一半。
    vx, vy = last_heading[0]*1.28 - 640, (last_heading[1]*.72 - (382 if guided else 353))*2
    dx, dy = _delta(track[-1], player)
    moved, requested = math.hypot(dx, dy), math.hypot(vx, vy)
    if requested < 45:
        return scale, None
    # 被障碍挡住、碰撞滑动或跨区时不采纳比例。
    if 5 <= moved <= 78 and vx*dx+vy*dy >= .88*requested*moved:
        measured = requested/moved
        if 5 <= measured <= (34 if guided else 24):
            scale = measured
    return scale, (vx/requested, vy/requested)


def _heading(dx, dy, scale, *, guided=False):
    """限制在中央可点击的地面，越界时按同一比例缩短两轴。"""
    origin = 382 if guided else 353
    # 沿用已验证的地面范围 187..519，尤其避免南行时点到技能栏。
    vertical = (519-origin if dy > 0 else origin-187)*2
    length = min(scale, 265/max(.01, abs(dx)), vertical/max(.01, abs(dy)))
    return [round((640+dx*length)/1.28, 1), round((origin+dy*length*.5)/.72, 1)]


def _leave_entrance(img, player, exits):
    """换区出生点被出口保护圈覆盖时，沿反方向可见的路面只走一步，然后重新定位。"""
    start = cell(player)
    nearby = [cell(p) for p in exits if math.dist(cell(p), start) <= 18/STEP]
    if not nearby:
        return None
    # 保留其他出口的禁行区域。起点周围至少要有一段超出头像遮挡的连续路面。
    grid = floor_grid(img, player, [], [p for p in exits if cell(p) not in nearby])
    paths = []
    for dx in range(-8, 9):
        for dy in range(-8, 9):
            x, y = start[0]+dx, start[1]+dy
            if not (7 <= math.hypot(dx, dy) <= 9 and 0 < x < grid.shape[1]-1 and 0 < y < grid.shape[0]-1):
                continue
            alignment = min(dx*(start[0]-u)+dy*(start[1]-v) for u, v in nearby)
            if alignment < 0 or not _line_open(grid, start, (x,y)):
                continue
            width = int(grid[y-1:y+2, x-1:x+2].sum())
            if width >= 6:
                paths.append((width, alignment, dx, dy))
    if paths:
        _, _, dx, dy = max(paths)
        return {"heading": _heading(dx*STEP, dy*STEP, 14., guided=True), "toward_gate": False}
    return None


def _unseen(grid, start, trace, dist, hint, scale):
    """以道路距离衡量覆盖，隔墙相邻的平行巷道需要分别巡视。"""
    _, clearance = reachable(grid, start, (p for p in trace if p in dist))
    # 避免把整幅画面都算作可见，边缘可能被按钮、灯柱或墙体遮挡。
    radius = max(6, min(17, round(390/(scale*STEP))))
    directions = re.findall("西北|东北|东南|西南|东|南|西|北", hint or "")
    dx, dy = COMPASS[directions[0]] if directions else (0, 0)
    best = None
    for (x, y), distance in dist.items():
        gap = clearance[x, y]
        if gap < radius or not (1 <= x < grid.shape[1]-1 and 1 <= y < grid.shape[0]-1):
            continue
        # 近处分支优先。攻略方位做有限加权，避免一条方向提示永久压过剩下的死角。
        bias = max(-radius, min(radius, dx*(x-start[0])+dy*(y-start[1])))
        score = min(2*radius, gap) - .44*distance + .32*bias
        if (not best or score > best[0]) and grid[y-1:y+2, x-1:x+2].sum() >= 6:
            best = score, (x, y)
    return best[1] if best else None


def _detour(grid, start, dist, trace, blocked, target=None, *, intercepted=()):
    """改走同一区域可见的岔路。放弃原地连点及两点之间的来回折返。"""
    # 已经折返过的路口仍可走斜向支路，原地碰墙则继续排除整个受阻扇区。
    max_alignment = .85 if target and math.dist(trace[-1], start) > 1.5 else .58
    remaining = reachable(grid, target)[1] if target else {}
    candidates = []
    for (x, y), distance in dist.items():
        if not 5 <= distance <= 10:
            continue
        vx, vy = x-start[0], y-start[1]
        length = math.hypot(vx, vy)
        if length < 5 or not _line_open(grid, start, (x, y)):
            continue
        alignment = (vx*blocked[0] + vy*blocked[1])/length
        if alignment > max_alignment or any((vx*dx + vy*dy)/length > .58 for dx, dy in intercepted):
            continue
        # 优先选择可直达且尚未经过的侧路；狭窄死胡同可短暂退回上一个路口。
        gap = min(math.dist((x, y), p) for p in trace[-8:])
        score = min(8, gap) + 3*alignment - .25*abs(length-7)
        # 有指定攻略点时按真实道路距离奖励前进，避免只因死胡同没去过就向南折返。
        if remaining:
            score += remaining[start] - remaining[x, y]
        candidates.append((score, (x, y)))
    return max(candidates)[1] if candidates else None


def guide_views(grid, dist, hint):
    """将攻略中多个方位分别投到可达道路。用于观察，不能直接当作箱体坐标。"""
    if not hint or "陷阱" in hint or "机关" in hint:
        return []
    # 以道路实际范围归一化，避免细长地图把方向全部偏向长边。
    xs, ys = zip(*dist)
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    direction = dict(COMPASS, 左上=(-1,-1), 左下=(-1,1), 右上=(1,-1), 右下=(1,1),
                     上部=(0,-1), 下部=(0,1), 中部=(0,0), 中间=(0,0), 左侧=(-1,0), 右侧=(1,0))
    words = re.findall("|".join(sorted(direction, key=len, reverse=True)), hint)
    # 靠近道路中线选能站稳的位置，绕开遮住窄路的边缘按钮。
    cells = [(x,y) for x,y in dist if x>0 and y>0 and grid[y-1:y+2,x-1:x+2].sum() >= 6]
    targets = []
    for word in dict.fromkeys(words):
        if not cells:
            break
        dx, dy = direction[word]
        tx, ty = (x0+x1+dx*(x1-x0))/2, (y0+y1+dy*(y1-y0))/2
        target = min(cells, key=lambda p: ((p[0]-tx)/max(1,x1-x0))**2 + ((p[1]-ty)/max(1,y1-y0))**2)
        if target not in targets:
            targets.append(target)
    return targets


def plan_walk(img, player, dim, exits, track, hint, seek_chests, *, last_heading=None,
              chest_views=(), guided=False, stop=None, lit_gates=(), road_cache=None):
    """规划一次行走。target_gate 始终为地图坐标，heading 才是场景落点。"""
    if player is None or not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3):
        return None
    start = cell(player)
    trace = [cell(p) for p in track]
    exits = tuple(exits)
    grid, interior = _road_grids(img, player, dim, exits, lit_gates, road_cache)
    prev, dist = reachable(grid, start)
    if guided and not prev and not trace and 0 <= start[0] < grid.shape[1] and 0 <= start[1] < grid.shape[0]:
        return _leave_entrance(img, player, exits)
    if len(prev) < 120 and start in prev and road_cache is None:
        # 偶尔头像中心恰好有一个浅色像素块，看似路面实则四周不通。
        # 仅重建头像本身的遮挡范围，仍不能穿过明确的分区出口。
        yy, xx = np.indices(grid.shape)
        grid[(xx-start[0])**2 + (yy-start[1])**2 <= (14/STEP)**2] = True
        for p in exits:
            x, y = cell(p)
            grid[(xx-x)**2 + (yy-y)**2 <= (18/STEP)**2] = False
        prev, dist = reachable(grid, start)
    if len(prev) < 120:
        return None
    scale, last = _movement(player, track, last_heading, guided=guided)
    gates = [g for g in dim if cell(g) in dist]
    gate = min(gates, key=lambda g: dist[cell(g)]) if gates else None
    result = {}
    # 只有攻略中的观察位置落在当前可达道路上才采用。走近后仍须识别真实箱体。
    views = [cell(p) for p in chest_views if cell(p) in dist
             and all(math.dist(cell(p), old) > 2 for old in trace+[start])] if seek_chests else []
    if guided and seek_chests and not views:
        # 没有精确图点时才使用攻略方位，巡视过的方向不再反复抢占路线。
        views = [p for p in guide_views(grid, dist, hint)
                 if all(math.dist(p, old) > 7 for old in trace+[start])]
    view = min(views, key=dist.get) if views else None
    if stop and cell(stop["point"]) in dist:
        # 已经按整张图的沿路距离排好序，只重新计算当前路段。
        if stop["kind"] == "gate":
            gate, view = stop["point"], None
        else:
            gate, view = None, cell(stop["point"])
    elif guided and seek_chests and gate:
        # 只为同路的灰阵稍作偏移。按可达的道路距离比较，避免隔墙直线看似顺路。
        via = cell(gate)
        on_way = False
        if view and dist[via] <= 12 and dist[via] < dist[view]:
            _, from_gate = reachable(grid, via)
            on_way = dist[via] + from_gate[view] <= dist[view] + 3
        if not on_way:
            gate = None
    elif view and gate and dist[view] <= dist[cell(gate)]:
        gate = None
    if gate is not None:
        target = cell(gate)
        result["target_gate"] = list(gate)
        dx, dy = _delta(player, gate)
        # 仅到达小范围才交给现场识别，避免在阵外因地图像素接近误判抵达。
        if target == start or (math.hypot(dx, dy)*scale <= 54 and _line_open(grid, start, target)):
            return {**result, "near_gate": True}
    elif view:
        target = view
        result["chest_view"] = True
    elif seek_chests:
        target = _unseen(grid, start, trace, dist, hint, scale)
    else:
        return None
    if target is None:
        return None

    # 保留完整路面用于核实头像边缘的短路段，绕墙的长路线仍由内侧路网决定。
    floor = grid
    if guided:
        # 官邸地下两间房的隔墙只有几像素，中间存在单格漏点。若有完整道路绕过去，
        # 即使多走几步，也不沿贴墙的最短路线撞墙；狭巷无替代路线时仍取原网格。
        interior[start[1], start[0]] = interior[target[1], target[0]] = True
        safe_prev, safe_dist = reachable(interior, start)
        if target in safe_dist:
            grid, prev, dist = interior, safe_prev, safe_dist

    # 识别原地受阻与 A→B→A 往返。未知上次点击时，不凭空猜测脱困方向。
    stalled = sum(math.dist(start, p) <= 1.5 for p in trace[-6:])
    if guided and stalled == 1 and last and math.dist(trace[-1], start) <= 1.5:
        # 地图每格三像素。小步确实沿点击方向前进时，不能刚走过一格就反向绕行。
        dx, dy = _delta(track[-1], player)
        if dx*last[0] + dy*last[1] >= 2:
            stalled = 0
    # 走位弹出传送面板时，必须避开已知会点中阵心的方向。仅在当前攻略路线内绕行。
    intercepted = []
    if guided and stop and road_cache and result.get("chest_view"):
        for origin, heading in road_cache.get("panel_hits", ()):
            if math.hypot(*_delta(origin, player)) <= 9:
                _, direction = _movement(player, [origin], heading, guided=True)
                if direction:
                    intercepted.append(direction)
    if intercepted:
        waypoint = _detour(grid, start, dist, trace or [start], intercepted[-1], target,
                           intercepted=intercepted)
        if waypoint is None:
            return None
    elif stalled >= 4 or (stalled >= 2 and last is None):
        return None
    elif stalled and last is not None:
        # 往返时应避开指向刚出发位置的方向；静止时则避开刚尝试的点击方向。
        blocked = last if math.dist(trace[-1], start) <= 1.5 else (-last[0], -last[1])
        waypoint = _detour(grid, start, dist, trace, blocked, target if guided and stop else None)
        if waypoint is None:
            return None
    else:
        # 只考虑最短路径首段的可直达点。转弯时宁可走短一点也不跨墙。
        path = []
        pos = target
        while pos != start:
            path.append(pos)
            pos = prev[pos]
        waypoint = next((p for p in path[-18:] if _line_open(grid, start, p)), None)
        if (guided and waypoint and len(path) >= 5 and math.dist(start, waypoint) < 4):
            # 矿山尽头的头像边缘会使内侧路网缺一格，导致只朝墙走三个像素。
            # 在同一路线上向前看几格，仍须逐格通过路面和出口禁行检查。
            waypoint = next((p for p in path[-9:] if math.dist(start, p) >= 4
                             and _line_open(floor, start, p)), waypoint)
            if math.dist(start, waypoint) < 3:
                # 斜坡拐角时，最短路的第一步侧移可能只有一格。找一处仍在
                # 这条通道内、可从起点直达的落脚点，不跨过拐角或禁行出口。
                bends = path[-6:]
                nearby = ((x+dx, y+dy) for x,y in bends for dx in range(-2, 3) for dy in range(-2, 3))
                options = (p for p in nearby if p in dist and 3 <= math.dist(start, p) <= 7
                           and _line_open(floor, start, p) and _line_open(floor, p, bends[0]))
                waypoint = min(options, key=lambda p: math.dist(p, bends[0]), default=waypoint)
        if waypoint is None:
            return None
    if gate is not None and waypoint == target:
        vx, vy = _delta(player, gate)
    else:
        vx, vy = (waypoint[0]-start[0])*STEP, (waypoint[1]-start[1])*STEP
    result.update(heading=_heading(vx, vy, scale, guided=guided), toward_gate=gate is not None)
    if guided:
        # 直路的终点为下个拐角或观察点。跟踪阶段只能在这个距离内补点。
        result["segment"] = [float(vx), float(vy)]
    return result


def continue_segment(segment, motion):
    """仅沿同一直路按实际移动量补点，反向、偏航或即将转弯时重新开图。"""
    if not segment or not motion:
        return None
    x, y = segment
    dx, dy = motion
    moved = math.hypot(dx, dy)
    if not 5 <= moved <= 35 or x*dx+y*dy < .83*math.hypot(x, y)*moved:
        return None
    remaining = [x-dx, y-dy]
    if math.hypot(*remaining) < 10 or (x-dx)*dx+(y-dy)*dy <= 0:
        return None
    return remaining, _heading(*remaining, 20., guided=True)
