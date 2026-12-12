"""按剧情卡实际编号核验封面。仅在调用方已确认“剧情游戏卡”标签时使用。"""

from collections import Counter
import re

import numpy as np


def _centers(img):
    # 卡框上沿宽约 111px，置顶、难度和播放标记均不会挡住这条边。
    # 独立定位每张完整卡片，滑动后卡框可以偏移，且 3、7 等置顶卡可排在 1 之前。
    edge = img[563].min(axis=1) > 78
    spans = np.flatnonzero(np.diff(np.r_[False, edge, False])).reshape(-1, 2)
    for left, right in spans:
        if 106 <= right - left <= 114 and left > 2 and right < len(edge) - 2:
            yield int(round((left + right) / 2))


def _number(fast, img, x, size):
    # 只读左上圆形编号，不能将旁边的罗马数字难度或上方标签当作章号。
    pattern = r"^(?:[1-9]|1[0-9]|20)$"
    roi = (x - 46 - size // 2, 573 - size // 2, size, size)
    hit = fast._match_ocr(img, [pattern], roi, only_rec=True, threshold=.95)
    if hit and re.fullmatch(pattern, hit.text):
        return int(hit.text)
    return None


def shelf_still(before, after):
    """只比对剧情标签和整排卡。雪景动画可以继续，卡框、编号和封面必须静止。"""
    if any(getattr(im, "shape", None) != (720, 1280, 3) for im in (before, after)):
        return False
    xs, fresh = list(_centers(before)), list(_centers(after))
    if not xs or len(xs) != len(fresh) or any(abs(a-b) > 1 for a, b in zip(xs, fresh)):
        return False
    # 正好滑过一张卡宽时，卡框会重合。逐张核对内容以免错章。
    for left, top, right, bottom in [(554, 504, 689, 543)] + [
            (x-54, 565, x+54, 637) for x in xs]:
        delta = before[top:bottom, left:right].astype(np.int16) - after[top:bottom, left:right]
        if np.abs(delta).mean() > 5:
            return False
    return True


def _gold(patch):
    b, g, r = patch.astype(np.int16).transpose(2, 0, 1)
    return ((r > 170) & (g > 118) & (r - b > 80)).sum()


def verified_packs(fast, img, candidates):
    """返回可选章节坐标和当前章节编号，输入为 1280×720 BGR 及已去歧义的封面坐标。"""
    cards = [(x, _number(fast, img, x, 20)) for x in _centers(img)]
    numbers = Counter(n for _, n in cards)
    targets = {}
    playing = []
    for x, number in cards:
        if not number or numbers[number] > 1:
            continue
        # 普通卡需同时满足封面、编号和位置一致。不能仅凭徽标点击锁定或未解锁卡。
        matches = [n for n, xy in candidates.items() if abs(xy[0] * 1.28 - x) < 40]
        if matches and matches != [number]:
            continue
        # 当前卡的播放层会盖住原封面。额外要求金色底线、中央金色播放标记、
        # 另一裁切范围的编号三项同时成立。右上置顶图钉不能代替播放标记。
        if _gold(img[633:640, x-30:x+30]) >= 85:
            if (_gold(img[589:607, x-9:x+10]) >= 60
                    and _number(fast, img, x, 18) == number):
                playing.append((number, (round(x / 1.28, 1), round(598 / .72, 1))))
        elif matches:
            targets[number] = candidates[number]
    if len(playing) == 1:
        number, position = playing[0]
        targets[number] = position
        return targets, number
    return targets, None
