"""布伦城东侧步行街到下水道的单步识别，只返回本帧有证据支持的落点。"""

from functools import lru_cache

import numpy as np

from guide_alignment import _reference, extra_guides


# 前三点是可见石板路，后两点分别为金标及拱门。第一步缩短会误触传送阵。
# 这里只列出本路线核验过的五个点，不能用于扩大通用地面点击范围。
_PIXELS = ((1175, 289), (949, 234), (741, 122), (910, 276), (709, 299))
BRUN_EXIT_POINTS = tuple((round(x / 1.28, 1), round(y / .72, 1)) for x, y in _PIXELS)
_GATES = ((211, 183), (180, 194), (163, 210), (156, 242), (142, 252))


@lru_cache(maxsize=1)
def _road_patterns():
    # 从随程序附带的道路截线还原布伦城路面。以攻略上的传送阵 (378,299)
    # 对齐五个视角的小地图，不保存或依赖玩家的截图。剔除外圈和中心头像。
    record = extra_guides().get("布伦城")
    if not record:
        return ()
    roads = np.asarray(_reference(record))
    yy, xx = np.ogrid[92:275, 119:302]
    radius = (yy-183)**2 + (xx-211)**2
    usable = (radius < 89**2) & (radius > 12**2)
    patterns = []
    for gx, gy in _GATES:
        u = np.rint((xx-gx) / .86 + 378).astype(int)
        v = np.rint((yy-gy) / .86 + 299).astype(int)
        mask = roads[v.clip(0, roads.shape[0]-1), u.clip(0, roads.shape[1]-1)] > 0
        patterns.append((mask & usable, ~mask & usable))
    return patterns


def _gold_star(img, x, y):
    # 金色菱形内必须有亮白星心。只看指定的小地图或地面位置，不搜索右上任务栏。
    b, g, r = img[y-8:y+9, x-8:x+9].astype(np.int16).transpose(2, 0, 1)
    gold = (r > 165) & (g > 115) & (r-b > 65) & (g-b > 35)
    white = (r > 198) & (g > 178) & (b > 148)
    return gold.sum() >= 80 and white[3:14, 3:14].sum() >= 5


def _landmark(img, stage):
    # 阵心需要蓝绿光，街道途中必须能看到出口金标。到楼梯处再核对场景金标。
    if stage == 0:
        b, g, r = img[365:435, 510:731].astype(np.int16).transpose(2, 0, 1)
        return ((g > 159) & (b > 135) & (g-r > 25)).sum() > 750
    if stage < 4:
        x, y = _GATES[stage]
        return _gold_star(img, x+70, y-74) and (stage != 3 or _gold_star(img, 910, 276))
    # 站在入口时小地图金标被头像挡住，改查角色上方金标和前方阴暗的拱门。
    return _gold_star(img, 649, 291) and (img[286:310, 689:726].max(axis=2) < 104).mean() > .80


def brun_exit_step(img):
    """输入 1280×720 BGR 箱庭帧。每次独立识别位置，过场、遮挡和歧义均返回 None。"""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return None
    # 卡带键和小地图缩放键应同时可见，拒绝菜单和灰暗的弹窗背景。
    if ((img[632:676, 534:572].min(axis=2) > 190).sum() < 175
            or (img[265:285, 311:331].min(axis=2) > 190).sum() < 120):
        return None
    mini = img[92:275, 119:302].min(axis=2)
    bright = mini > 130
    matches = []
    for stage, (road, outside) in enumerate(_road_patterns()):
        # 同时校验道路重合度及内外亮度差，避免小地图透明背景干扰。
        hits = (bright & road).sum()
        if 2 * hits < .66 * (road.sum() + hits + (bright & outside).sum()):
            continue
        if mini[road].mean() - mini[outside].mean() < 35 or not _landmark(img, stage):
            continue
        if stage < 3:
            # 仅允许仍然露出的浅色石板地面，出现角色、屋檐或控件遮挡时不派发。
            x, y = _PIXELS[stage]
            b, g, r = img[y-11:y+12, x-14:x+15].astype(np.int16).transpose(2, 0, 1)
            if ((r > 194) & (g > 188) & (b > 154) & (r-b < 60)).mean() < .80:
                continue
        matches.append(stage)
    return list(BRUN_EXIT_POINTS[matches[0]]) if len(matches) == 1 else None
