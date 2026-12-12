"""补读已确认的导航地图中，整图 OCR 容易漏掉的主线分区出口。"""

from functools import lru_cache
import json
from pathlib import Path
import re

import numpy as np


@lru_cache(maxsize=1)
def _destinations():
    # 攻略仅列出有宝箱的楼层。往返相邻层还需经过中间楼层。
    names = {f"施塔因之塔第{i}{suffix}" for i in range(1, 14) for suffix in ("层", "層")}
    # 第 15 章三页总览都通往这个房间。它只作中转，不虚构一个有箱的分页。
    names.update(("血刻印房间", "血刻印房間"))
    path = Path(__file__).with_name("knowledge") / "map_collection.json"
    for pack in json.loads(path.read_text(encoding="utf-8"))["packs"]:
        for area in pack["areas"] + pack.get("towns", []):
            names.add(area["name"])
            names.update(area.get("aliases", []))
    return names


def _markers(mask, anchors, house):
    """由多个特征像素提名，再用整个图标判断。遮挡或缺少笔画时不猜位置。"""
    # 尺寸和中心范围沿用导航图的红剑入口，避开两侧翻页箭头。
    candidates = np.logical_and.reduce([mask[90+y:599+y, 208+x:626+x] for x, y in anchors])
    ys, xs = np.nonzero(candidates)
    if len(xs) > 128:
        return
    # 抗锯齿使同一图标周围有若干相邻坐标，只取一处中心。
    used = np.zeros(len(xs), dtype=bool)
    for index, (x, y) in enumerate(zip(xs, ys)):
        if used[index]:
            continue
        nearby = (np.abs(xs - x) <= 5) & (np.abs(ys - y) <= 5)
        used |= nearby
        if nearby.sum() < 2:
            continue
        cx = 208 + round(xs[nearby].mean())
        cy = 90 + round(ys[nearby].mean()) + (0 if house else 1)
        patch = mask[cy-11:cy+11, cx-11:cx+11]
        if house:
            # 绿屋顶、左右两侧墙、底部门洞和屋檐间隙均需清楚可见。
            if (140 <= patch.sum() <= 210 and patch[1:10, 8:14].sum() >= 20
                    and patch[13:19, 5:9].sum() >= 13 and patch[13:19, 14:18].sum() >= 13
                    and patch[14:18, 10:13].sum() <= 3 and patch[10:13, 6:16].sum(axis=1).min() <= 3):
                yield cx, cy
        else:
            # 上方剑尖比下方剑柄伸得更远。压缩后的短柄可能向内缩两像素，
            # 保留四端、中心交叉和左右留白的验证，排除角色头像和狩猎场栅栏。
            if (90 <= patch.sum() <= 165 and patch[8:14, 8:14].sum() >= 12
                    and min(patch[:6, :6].sum(), patch[:6, -6:].sum(),
                            patch[-8:, :8].sum(), patch[-8:, -8:].sum()) >= 3
                    and patch[9:13, :5].sum() + patch[9:13, -5:].sum() <= 3):
                yield cx, cy


def _label(fast, img, x, y):
    # 地名在图标正上方约 15 像素。先找出两侧白色笔画，再单独识别文字行，
    # 防止整图 OCR 把附近的房屋、山洞和地名合并为一枚大字。
    white = img[y-21:y-10, x-44:x+44].min(axis=2) > 205
    if min(white[:, 24:44].sum(), white[:, 44:64].sum()) < 9:
        return None
    # 四字地名约 40 像素宽。左右没有延伸的白色笔画时缩窄识别框，避开周边地形。
    short = max(white[:, :20].sum(), white[:, -20:].sum()) < 4
    previous = None
    for width, height in (((64, 14), (52, 14)) if short else ((128, 16), (96, 18))):
        roi = (x - width // 2, y - 15 - height // 2, width, height)
        hit = fast._match_ocr(img, [".+"], roi, only_rec=True, threshold=.84)
        # 拉勒凯镇左上入口旁的亮路会让“殿”误读为“股”。裁到文字边缘，
        # 要求两个独立高度都读出完整的洞穴神殿，不能仅靠误字授权点击。
        if short and hit and hit.text in ("洞穴神股", "洞穴神殿") and not previous:
            for h in (12, 14):
                tight = (x - 22, y - 15 - h // 2, 44, h)
                check = fast._match_ocr(img, [".+"], tight, only_rec=True, threshold=.92)
                if not check or check.score < .92 or check.text != "洞穴神殿":
                    return None
            return "洞穴神殿"
        if not hit or hit.score < .94:
            return None
        name = re.sub(r"\s+", "", hit.text)
        if previous and previous != name:
            return None
        previous = name
    # 城墙的底色会透进「门」中。仅修正已复现的完整地名，仍须两次原文一致并命中攻略。
    # 第 13 层头像遮挡地名中间的“塔”，两次读数仍须包含完全一致的楼层号。
    result = {"罗坦城间": "罗坦城门", "施塔因之第12层": "施塔因之塔第12层"}.get(previous, previous)
    return result if result in _destinations() else None


def _quest_diamonds(b, g, r):
    """在地图内找金色菱形出口。主线任务栏也有相似图标，绝不越过地图边界。"""
    gold = (r > 170) & (g > 118) & (r-b > 70) & (g-b > 40)
    white = (r > 200) & (g > 198) & (b > 172)
    # 白色星心的四周应当都是金色尖角。先合并同一颗星的相邻候选像素。
    centers = white[90:599, 208:626].copy()
    for dx, dy in ((0, 7), (0, -7), (7, 0), (-7, 0)):
        centers &= gold[90+dy:599+dy, 208+dx:626+dx]
    ys, xs = np.nonzero(centers)
    if len(xs) > 128:
        return
    dy, dx = np.ogrid[-10:11, -10:11]
    radius = abs(dx) + abs(dy)
    while len(xs):
        close = (abs(xs-xs[0]) <= 5) & (abs(ys-ys[0]) <= 5)
        cx, cy = 208 + round(xs[close].mean()), 90 + round(ys[close].mean())
        xs, ys = xs[~close], ys[~close]
        patch = gold[cy-10:cy+11, cx-10:cx+11]
        star = white[cy-3:cy+4, cx-3:cx+4]
        # 排除金色圆点、纯色方块和没有白星的空菱形。
        if (10 <= star.sum() <= 33 and patch[(radius >= 5) & (radius <= 8)].mean() > .9
                and patch[radius >= 12].sum() <= 6):
            yield cx, cy


def _field_sword(img, cx, cy):
    """核对石桥和台阶上的红剑交叉纹。只检查已经实测的视角。"""
    if getattr(img, "shape", None) != (720, 1280, 3):
        return None
    b,g,r = img[cy-24:cy+24, cx-24:cx+24].astype(np.int16).transpose(2,0,1)
    ys, xs = np.where((r > 145) & (r-g > 54) & (r-b > 40))
    if not (150 <= len(xs) <= 265 and 18 <= np.ptp(xs) <= 26 and 17 <= np.ptp(ys) <= 26):
        return None
    x, y = int(np.median(xs)), int(np.median(ys))
    if min((abs(xs-x + sign*(ys-y)) < 4).sum() for sign in (-1,1)) < 80:
        return None
    return cx+x-24, cy+y-24


def trial_door(img):
    # 总览剑不能触发换区。实景只认桥面尽头的红剑，且必须同时看到浅色石桥和左下断崖。
    for cx, cy in ((488,442), (137,606)):
        marker = _field_sword(img, cx, cy)
        if (marker and img[cy-23:cy+10, cx-28:cx+28].mean() > 145
                and img[cy+35:cy+53, cx-41:cx-11].mean() < 95):
            return [round(marker[0]/1.28, 1), round(marker[1]/.72, 1)]
    return None


def trial_skirt(img):
    # 台阶右侧有闭合箱体时，直走会触碰换区边界。每走一步重新识别台阶和箱体。
    from map_chests import _outline
    for sx, sy, x, y, ground in ((817,237,1170,333,[634,653]), (661,171,990,260,[652,492])):
        if _field_sword(img, sx, sy) and _outline(img, x, y):
            return ground
    return None


def covered_trial_exit(img, obs):
    """祭坛西南出生点压住红剑地名时，用已核实的桥、白环、剑柄和残余白字交叉确认。"""
    player = obs.get("player")
    if (obs.get("area") != "封印祭坛" or not player or obs.get("page") != 3 or obs.get("pages") != 3
            or obs.get("chest_count") != [4, 4] or getattr(img, "shape", None) != (720, 1280, 3)):
        return None
    # 退一步后头像仍遮住“路”字，剑和白环已经完整露出。只认实测桥面上的这段位置。
    dx, dy = player[0]*1.28-244, player[1]*.72-524
    on_bridge = 15 <= dx <= 28 and abs(dx+dy) <= 5
    if np.hypot(dx, dy) > 15 and not on_bridge:
        return None
    # 左下角剑柄在头像外面。角色的红帽以及其他分区的普通台阶无法同时通过检查。
    b,g,r = img[460:550, 220:310].astype(np.int16).transpose(2,0,1)
    red = (r > 130) & (r-g > 60) & (r-b > 40)
    white = (r > 144) & (b > 130) & (g > 144) & (abs(r-g) < 23) & (r-b < 50)
    if on_bridge and (white[42:55,18:34].sum() < 52 or red[54:73,15:34].sum() < 115):
        return None
    if (red[64:75,12:24].sum() < 10 or white[50:79,2:9].sum() < 21
            or white[74:87,13:39].sum() < 36 or white[42:55,:18].sum() < 38):
        return None
    # 确认东北侧连续的窄桥。只返回这张现有地图的入口，落地仍需重新读取标题。
    xs = np.arange(54,81)
    if np.count_nonzero(white[88-xs,xs]) >= 24:
        return [190.6,727.8]
    return None


def extra_exits(fast, img):
    """输入 1280×720 BGR 地图，返回名称唯一的邻区出口和全屏归一坐标。"""
    if not fast or not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return {}
    # 只在地图范围内转换为有符号整数，避免 uint8 减法溢出。
    b, g, r = img[:610, :640].astype(np.int16).transpose(2, 0, 1)
    red = (r > 155) & (r - g > 45) & (r - b > 45)
    green = (g > 135) & (g - r > 38) & (g - b > 24)
    swords = _markers(red, [(0, 0), (-6, -6), (6, -6), (-4, 4), (4, 4)], False)
    houses = _markers(green, [(-6, 4), (6, 4), (-6, 7), (6, 7), (-6, -5), (6, -5), (0, -8)], True)
    seen = {}
    # 布伦城剧情重玩时，金色主线标记会取代通向下水道的红剑。仅放行已核验的
    # 完整出口名，普通主线标记和邻近任务文字不得生成寻路目标。
    diamonds = list(_quest_diamonds(b, g, r))
    for x, y in (*swords, *houses, *diamonds):
        name = _label(fast, img, x, y)
        if (x, y) in diamonds and name not in ("布伦下水道", "布倫下水道"):
            continue
        if name:
            point = [round(x / 1.28, 1), round(y / .72, 1)]
            seen[name] = point if name not in seen else None
    return {name: point for name, point in seen.items() if point}
