"""隐藏房间实测路线。地图坐标用于定位，实景中须另行认出白门。"""

import math
import numpy as np

from map_path import _heading


def mine_door(img):
    """仅在北桥对岸匹配白色拱门。须同时具备拱顶、两侧门柱、斜开的门板及暗色内侧。"""
    return _arch_ground(img, left=629, offset=-20)


def castle_door(img):
    """上台阶后白门位于人物左上方，落点取门右下的石板路，避开小地图。"""
    return _arch_ground(img, left=331, offset=53)


def _arch_ground(img, *, left, offset):
    # 两处入口共用同款拱门图标，实际扫描区域和通行方向不同。
    if getattr(img, "shape", None) != (720, 1280, 3):
        return None
    white = img[73:350, left:left+411].min(axis=2) > 185
    # 屏蔽右上角任务栏，也不把右下角的交互键作为落点。
    def sample(x, y):
        return white[y:y+250, x:x+380]
    candidates = (sample(10, 1) & sample(1, 12) & sample(17, 12) & ~sample(8, 9)
                  & sample(11, 20) & sample(1, 20) & sample(17, 20))
    if offset > 0:
        # 城墙是亮色的，拱门中心和外侧必须能看到暗色木门，不能只看两条白线。
        candidates &= (~sample(4, 9) & ~sample(13, 8) & ~sample(6, 15)
                       & ~sample(22, 13) & ~sample(11, 25) & sample(13, 17))
    ys, xs = np.nonzero(candidates)
    if not 0 < len(xs) < 120:
        return None
    found = []
    for y, x in zip(ys, xs):
        a = white[y:y+24, x:x+20]
        if offset > 0 and (a[7:23, :4].sum() > 53 or a[7:23, 15:].sum() > 53):
            continue
        if (a[7:23, :4].sum() >= 30 and a[7:23, 15:].sum() >= 30
                and a[:5, 4:16].sum() >= 20 and a[6:13, 5:13].sum() <= 7
                and a[17:23, 7:14].sum() >= 21):
            found.append((int(x)+left+9, int(y)+85))
    if not found or any(math.dist(p, found[0]) > 5 for p in found):
        return None
    # 实测点在门下约 40 像素的路面，不点白门附近的任务条。
    x, y = found[0]
    return [round((x+offset)/1.28, 1), round((y+40)/.72, 1)]


def mine_player(img):
    """矿山迷雾遮住头像的一侧。仅在有西南红剑的矿山页检查红帽，不以红剑为玩家。"""
    b, g, r = img[190:450, 310:537].astype(np.int16).transpose(2, 0, 1)
    red = (r > g+43) & (r > b+38) & (r > 105)
    if red[231:250, 10:30].sum() < 28:
        return None
    red[220:, :32] = False
    ys, xs = np.nonzero(red)
    if not 35 < len(xs) < 240 or np.ptp(xs) > 25 or np.ptp(ys) > 27:
        return None
    # 帽檐中心相对头像中心约偏左上四个像素。
    return [round((float(np.median(xs))+314)/1.28, 1), round((float(np.median(ys))+194)/.72, 1)]


def mine_step(player, track):
    """迷雾无法作全图对齐。仅沿本次实测从西南入口到东北梯子的已核实走廊移动。"""
    x, y = player[0]*1.28, player[1]*.72
    if (not 335 <= x <= 495 or not 216 <= y <= 432 or
            sum(math.hypot(x-p[0]*1.28, y-p[1]*.72) < 5 for p in track[-4:]) >= 2):
        return None
    for tx, ty in ((412, 345), (453, 287), (476, 231)):
        if y > ty + 8 or (ty == 231 and math.hypot(tx-x, ty-y) > 8):
            if abs(x + .7*(y-231) - 476) > 28:
                return None
            return dict(heading=_heading(tx-x, ty-y, 20, guided=True),
                        toward_gate=False, chest_view=True)
    return None
