"""在一张已定位的地图上预排寻宝路线，所有输入输出均为道路格 (x, y)。"""
from collections import defaultdict
from functools import lru_cache
from operator import index


# 常见区域有 1–6 个箱子和 1–2 个阵。限制精确求解的规模，避免异常长列表指数增长。
_EXACT_LIMIT = 9
_NEARBY = sorted((dx*dx+dy*dy, dx, dy) for dx in range(-4, 5) for dy in range(-4, 5)
                 if 0 < dx*dx+dy*dy <= 16)


def snap_to_road(grid, dist, point):
    """攻略的圈心可落在路边。已在另一条不连通道路上的点不能隔墙吸附。"""
    x, y = map(index, point)
    height, width = grid.shape
    if not (0 <= x < width and 0 <= y < height):
        return None
    if grid[y, x]:
        return (x, y) if (x, y) in dist else None
    # 同样近时优先选沿路可达且更近的格子。更近的路若被墙隔开，放弃该标记。
    best = None
    for radius2, dx, dy in _NEARBY:
        if best and radius2 > best[0]:
            break
        p = x+dx, y+dy
        if 0 <= p[0] < width and 0 <= p[1] < height and grid[p[1], p[0]]:
            candidate = radius2, dist.get(p, float("inf")), p
            if best is None or candidate < best:
                best = candidate
    return best[2] if best and best[2] in dist else None


def _branch_order(start, parents, dist, targets):
    """长列表按最短路树逐支巡视，最深的分支留到末尾，避免为每个点展开一遍全图。"""
    children = defaultdict(list)
    seen = set()
    for p in sorted(targets, key=lambda v: (-dist[v], v)):
        while p not in seen and parents[p] is not None:
            seen.add(p)
            children[parents[p]].append(p)
            p = parents[p]
    # 后进先出，先走较短分支。用栈支持很长的走廊。
    stack = [start]
    while stack:
        p = stack.pop()
        yield p
        stack.extend(children.get(p, ()))


def _short_route(cost, chest_count):
    """固定下一只箱，再允许顺路阵插队。最后一只箱以后只优化剩余阵的路程。"""
    # cost 的末行是起点，其余各行与“宝箱在前，阵在后”的下标一致。
    @lru_cache(maxsize=None)
    def solve(current, remaining, goal=None):
        if not remaining:
            return 0, 0, 0, ()
        chests = [i for i in remaining if i < chest_count]
        if chests and goal is None:
            return min(solve(current, remaining, i) for i in chests)
        best = None
        for i in remaining:
            steps = cost[current][i]
            if goal is not None and i != goal:
                # 一般只取直达箱子途中最多多绕两格的阵，近距离则必须完全顺路。
                direct = cost[current][goal]
                onward = cost[i][goal]
                on_way = steps == 0 or (onward < direct and steps + onward - direct <= min(2, direct // 6))
                # 刚查完一个箱且下个箱很远时，也比较近邻阵的代价。否则走出长支路后
                # 可能还要为旁边的阵原路返回。限制在一小段路内，且不连串绕去其他阵。
                nearby = 0 <= current < chest_count and steps <= 12 and steps*6 <= direct
                if i < chest_count or not (on_way or nearby):
                    continue
            rest = tuple(j for j in remaining if j != i)
            weight, chest_time, all_time, order = solve(i, rest, None if i == goal else goal)
            # 开完最后一箱前的路径双倍计费，同时考虑整程。等价时优先早到各箱和各阵。
            option = (weight + steps*(2 if chests else 1), chest_time + steps*len(chests),
                      all_time + steps*len(remaining), (i,) + order)
            if best is None or option < best:
                best = option
        return best

    result = solve(-1, tuple(range(len(cost)-1)))[-1]
    solve.cache_clear()
    return result


def order_stops(grid, start, chests, gates):
    """返回 [('chest' 或 'gate', (x,y)), ...]。仅规划观察点，不能据此认定开箱或点亮。"""
    # 局部导入，允许路径模块在运行时调用本函数并复用相同的斜角通行规则。
    from map_path import reachable

    start = tuple(map(index, start))
    parents, dist = reachable(grid, start)
    if not dist:
        return []
    boxes = {p for marker in chests if (p := snap_to_road(grid, dist, marker)) is not None}
    circles = {p for marker in gates if (p := snap_to_road(grid, dist, marker)) is not None}
    # 同格有两种目标时，先观察箱体，再核查阵，不需要走两次。
    points = sorted(boxes) + sorted(circles - boxes)
    stops = []
    if len(points) > _EXACT_LIMIT:
        # 在通向宝箱的树枝上顺带经过阵。其余阵从最后一个宝箱出发重新排序。
        for p in _branch_order(start, parents, dist, boxes):
            if p in boxes:
                stops.append(("chest", p))
            if p in circles:
                stops.append(("gate", p))
                circles.remove(p)
        if circles:
            if stops:
                start = stops[-1][1]
                parents, dist = reachable(grid, start)
            stops.extend(("gate", p) for p in _branch_order(start, parents, dist, circles) if p in circles)
        return stops

    # 地图无向，每组点之间只查一次道路距离。不在原网格中填墙或写回状态。
    n = len(points)
    cost = [[0]*n for _ in range(n)] + [[dist[p] for p in points]]
    for i, point in enumerate(points[:-1]):
        _, distances = reachable(grid, point)
        for j in range(i+1, n):
            cost[i][j] = cost[j][i] = distances[points[j]]
    for i in _short_route(cost, len(boxes)):
        p = points[i]
        if p in boxes:
            stops.append(("chest", p))
        if p in circles:
            stops.append(("gate", p))
    return stops
