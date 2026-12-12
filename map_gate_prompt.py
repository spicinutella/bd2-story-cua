"""从森林场景中的手形气泡和金色石盘估计阵心，只给出走位参考点。"""

import numpy as np


def _prompts(img, hand):
    """使用同帧右下角的手掌按钮比对场景小气泡，不需要保存游戏模板。"""
    if not isinstance(hand, (list, tuple)) or len(hand) != 2:
        return []
    if not all(type(v) in (int, float) and 0 < v < 1000 for v in hand):
        return []
    x, y = round(hand[0] * 1.28), round(hand[1] * .72)
    if abs(x - 873) > 9 or abs(y - 565) > 9:
        return []

    # 在约 18×12 像素半径的场景气泡上采样，对应按钮中约 21×14 的手形。
    green = img[:, :, 1]
    dy, dx = np.mgrid[-14:15:2, -21:22:2].reshape(2, -1)
    ref = green[y + np.rint(dy*14/12).astype(int), x + np.rint(dx*21/18).astype(int)]
    if (ref > 175).mean() < .22 or ref.std() < 45:
        return []

    # 先筛出暗心、浅色椭圆边缘的候选点，避开小地图、任务栏与下方控制按钮。
    def patch(i, j):
        return green[130+j:390+j, 390+i:890+i]

    ring = ((-13, 0), (13, 0), (-10, -7), (10, -7), (-10, 7), (10, 7), (0, -10), (0, 9))
    bright = sum((patch(i, j) > 140).astype(np.uint8) for i, j in ring)
    ys, xs = np.nonzero((patch(0, 0) < 105) & (bright >= 7))
    if not 0 < len(xs) <= 256:
        return []
    xs, ys = xs + 390, ys + 130

    # 归一化相关度排除普通感叹号、对话图标与金色光点。
    samples = green[ys[:, None] + dy, xs[:, None] + dx].astype(np.float32)
    samples -= samples.mean(axis=1, keepdims=True)
    template = ref.astype(np.float32) - ref.mean()
    score = (samples * template).mean(axis=1) / (np.maximum(samples.std(axis=1), 1) * ref.std())
    centers = []
    for idx in np.argsort(-score):
        if score[idx] < .76:
            break
        center = int(xs[idx]), int(ys[idx])
        if all(abs(center[0]-a) > 12 or abs(center[1]-b) > 9 for a, b in centers):
            centers.append(center)
    return centers


def _stone(img, x, y):
    """气泡下方约 90 像素处，沿多个同心椭圆核对盘面、亮边与暗背景。"""
    # 气泡会轻微浮动。局部搜索实际盘边，不能直接把气泡坐标当作落脚点。
    cy, cx = np.mgrid[y+80:y+101:2, x-10:x+11:2].reshape(2, -1, 1, 1)
    angles = np.arange(32) * (2*np.pi/32)
    radius = np.array([20, 36, 49, 60, 66, 72, 82, 90, 98])[:, None]
    sx = cx + np.rint(radius * np.cos(angles)).astype(int)
    sy = cy + np.rint(.5 * radius * np.sin(angles)).astype(int)
    blue, green, red = np.moveaxis(img[sy, sx].astype(np.float32), -1, 0)
    gold = (red - blue > 25) & (green - blue > 13) & (red >= green - 5)
    level = (red + green + blue) / 3
    face, rim, outer = (band.mean(axis=1) for band in np.split(level, 3, axis=1))
    contrast = rim - outer
    # 要求亮边分布在盘的多侧，防止把一条亮路、宝箱高光或已发蓝光的阵误当作石盘。
    valid = ((gold[:, :3].mean(axis=(1, 2)) > .55) & (gold[:, 3:6].mean(axis=(1, 2)) > .50)
             & (rim.mean(axis=1) > 105) & ((rim-face).mean(axis=1) > 4)
             & (contrast.mean(axis=1) > 26) & ((contrast > 18).mean(axis=1) >= .65))
    if not valid.any():
        return None
    idx = np.argmax(np.where(valid, contrast.mean(axis=1), -np.inf))
    return [round(int(cx[idx, 0, 0]) / 1.28, 1), round(int(cy[idx, 0, 0]) / .72, 1)]


def forest_circle(img, hand):
    """输入标准 BGR 帧与千分制手掌坐标。证据缺失或目标有歧义时返回 None。"""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return None
    targets = [_stone(img, x, y) for x, y in _prompts(img, hand)]
    found = [p for p in targets if p is not None]
    return found[0] if len(found) == 1 else None
