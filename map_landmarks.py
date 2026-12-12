"""在已确认的 1280×720 导航地图上定位灰色小阵和红帽头像。只报告位置。"""

import numpy as np
from PIL import Image


# 排除左右翻页按钮、上方标题和底部计数栏。切片留出验证图案的边距。
_LEFT, _TOP = 190, 70
_MARGIN = 12


def _at(mask, x, y):
    """对齐各个候选中心，读取相对偏移 (x, y) 处的像素。"""
    h, w = mask.shape
    return mask[_MARGIN+y:h-_MARGIN+y, _MARGIN+x:w-_MARGIN+x]


def _point(x, y):
    return [round(float(x + _LEFT) / 1.28, 1), round(float(y + _TOP) / .72, 1)]


def _player(b, g, r):
    # 红帽尖、左下帽沿、左侧白花和右下脸颊应一起出现，红色交叉剑不够。
    red = (r > 140) & (r - g > 65) & (r - b > 60)
    white = (g > 173) & (b > 177) & (r > 174) & (np.abs(g - r) < 24)
    face = (r > 170) & (g > 150) & (r - b > 15) & (r - b < 70)
    ys, xs = np.nonzero(_at(red, -3, -6) & _at(red, -8, 5)
                        & _at(white, -10, -3) & _at(face, 3, 8))
    # 边缘平滑会产生相邻的多个中心。不同地点同时命中时不能任选一个。
    if len(xs) < 8 or np.ptp(xs) > 7 or np.ptp(ys) > 7:
        return None
    x = int(xs.mean()) + _MARGIN
    y = round(ys.mean()) + _MARGIN
    if red[y-11:y+11, x-12:x+9].sum() < 65 or red[y-5:y+8, x+3:x+10].sum() > 9:
        return None
    return _point(x, y)


# 灰阵中心是倒三角细线。使用三条边的有符号距离生成几何参照，
# 不依赖截图素材。兼顾图标中心落在像素上和两像素之间的情况。
def _triangle(dx, dy):
    y, x = np.mgrid[-9:10, -9:10]
    x, y = x - dx, y - dy
    radius = np.hypot(x, y)
    core = radius < 6.5
    rim = (radius >= 7.2) & (radius <= 8.6)
    distance = np.maximum(-y, np.sqrt(3) / 2 * np.abs(x) + y / 2) - 3
    lines = np.exp(-distance[core] ** 2 / 1.2)
    lines -= lines.mean()
    return core, rim, lines / np.linalg.norm(lines)


_SHAPES = [_triangle(dx, dy) for dx in (0, .5) for dy in (0, .5)]


def _dim_gates(b, g, r):
    # 18 像素灰阵外围一圈比中心亮。先排除大片地面、黑雾和大型亮阵。
    dark = (g > 52) & (g < 94) & (np.abs(r - b) < 18)
    grey = (g > 100) & (g < 163)
    ring = sum(_at(grey, x, y).astype(np.int8) for x, y in
               ((8, 0), (-8, 0), (0, 8), (0, -8)))
    ys, xs = np.nonzero(_at(dark, 0, 0) & (ring >= 3))
    if not len(xs) or len(xs) > 512:
        return []
    xs, ys = xs + _MARGIN, ys + _MARGIN
    patches = np.lib.stride_tricks.sliding_window_view(g, (19, 19))[ys-9, xs-9]
    found = []
    for core, rim, lines in _SHAPES:
        # 灰色圆环里需有方向正确的三条亮边，排除地图黑洞、普通圆点和其他图标。
        pixels = patches[:, core].astype(float)
        pixels -= pixels.mean(axis=1, keepdims=True)
        contrast = np.linalg.norm(pixels, axis=1)
        match = (pixels * lines).sum(axis=1) > .65 * contrast
        border = patches[:, rim]
        match &= (contrast > 110) & (((border > 93) & (border < 161)).mean(axis=1) > .88)
        for x, y in zip(xs[match], ys[match]):
            if not any(abs(x - u) < 5 and abs(y - v) < 5 for u, v in found):
                found.append((x, y))
    return [_point(x, y) for x, y in found]


def landmarks(img):
    """输入 BGR 图，返回确认的 player 和 dim_gates，坐标按全屏归一至 0–1000。"""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return {}
    # 有符号减法避免蓝色和灰色在 uint8 相减时被错认成红色。
    channels = img[_TOP:610, _LEFT:650].astype(np.int16).transpose(2, 0, 1)
    result = {}
    if player := _player(*channels):
        result["player"] = player
    if gates := _dim_gates(*channels):
        result["dim_gates"] = gates
    return result


def activated_near_player(img, player, target_gate):
    """核对同一分区先前已知灰阵的位置是否出现大白环，调用方须先确认分区与目标来源。"""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8:
        return False
    for point in (player, target_gate):
        if (not isinstance(point, (tuple, list)) or len(point) != 2
                or not all(type(n) in (int, float) and 0 <= n <= 1000 for n in point)):
            return False
    x, y = round(target_gate[0] * 1.28), round(target_gate[1] * .72)
    if not (200 <= x <= 635 and 80 <= y <= 600):
        return False
    if np.hypot(player[0] * 1.28 - x, player[1] * .72 - y) > 12:
        return False

    # 重点检查原阵心。头像盖住了倒三角，仍需看到足够的彩色头像和浅色细节。
    patch = img[y-22:y+23, x-22:x+23].astype(np.int16)
    light = patch.min(axis=2)
    dy, dx = np.mgrid[-22:23, -22:23]
    radius = np.hypot(dx, dy)
    if ((radius < 10) & (np.ptp(patch, axis=2) > 40)).sum() < 36:
        return False
    if ((radius < 11) & (light > 148)).sum() < 35:
        return False

    # 红剑和绿屋入口也有白环。排除外圈附近的地名文字和中心的绿色屋顶。
    labels = (radius > 19) & (dy <= -10) & (np.abs(dx) >= 10) & (light > 204)
    b, g, r = patch.transpose(2, 0, 1)
    green = (radius < 12) & (g > 135) & (g - r > 38) & (g - b > 24)
    if labels.sum() >= 14 or green.sum() >= 20:
        return False

    # 从原灰阵中心沿 64 个方向检查白环和内侧暗底。允许头像遮住局部圆弧。
    angle = np.linspace(0, 2 * np.pi, 64, endpoint=False)
    rays = np.arange(13, 20)[:, None]
    rows = 22 + np.rint(rays * np.sin(angle)).astype(int)
    cols = 22 + np.rint(rays * np.cos(angle)).astype(int)
    values = light[rows, cols]
    ring = values[3:].max(axis=0) > 165
    dark = values[:3].min(axis=0) < 117
    return bool(ring.sum() >= 46 and (ring & dark).sum() >= 37)


def _correlation(template, patches):
    # 分别去掉各通道的平均值。几乎恒色的图块不能用作匹配依据。
    ref = template - template.mean(axis=0)
    samples = patches - patches.mean(axis=1, keepdims=True)
    length = np.linalg.norm(samples, axis=(1, 2)) * np.linalg.norm(ref)
    return (samples * ref).sum(axis=(1, 2)) / np.maximum(length, 1.)


def locate_player(img, field, minimap):
    """用打开地图前的小地图中心头像交叉定位。两张输入均为 1280×720 BGR。"""
    if any(not isinstance(frame, np.ndarray) or frame.shape != (720, 1280, 3)
           or frame.dtype != np.uint8 for frame in (field, img)):
        return None
    if (not isinstance(minimap, (tuple, list)) or len(minimap) != 2
            or not all(type(n) in (int, float) and 0 < n < 1000 for n in minimap)):
        return None
    cx, cy = round(minimap[0] * 1.28), round(minimap[1] * .72)
    if not (100 <= cx <= 270 and 70 <= cy <= 230):
        return None

    # 18 像素小图放大到 28 像素。只采圆心附近，避免把旁边地形认成头像的一部分。
    chip = Image.fromarray(field[cy-9:cy+9, cx-9:cx+9])
    zoom = np.asarray(chip.resize((28, 28), Image.Resampling.BILINEAR), dtype=np.float32)
    dy, dx = np.mgrid[-10:11:2, -10:11:2]
    inside = (dy + .5) ** 2 + (dx + .5) ** 2 < 11 ** 2
    dy, dx = dy[inside], dx[inside]
    ref = zoom[14+dy, 14+dx]
    light = ref.mean(axis=1, keepdims=True)
    if light.std() < 18 or (ref - light).std() < 12:
        return None

    # 先用积分图找彩色像素集中的位置。对每个可能中心再比对亮度和色差图案。
    panel = img[_TOP:610, _LEFT:650]
    color = np.ptp(panel, axis=2) > 40
    sums = color.cumsum(axis=0).cumsum(axis=1)
    density = sums[22:, 22:] + sums[:-22, :-22] - sums[:-22, 22:] - sums[22:, :-22]
    ys, xs = np.nonzero(density > 80)
    if not len(xs) or len(xs) > 12000:
        return None
    ys, xs = ys + 12, xs + 12
    samples = panel[ys[:, None] + dy, xs[:, None] + dx].astype(np.float32)
    brightness = samples.mean(axis=2, keepdims=True)
    tone = _correlation(light, brightness)
    chroma = _correlation(ref - light, samples - brightness)
    score = (tone + chroma) / 2
    best = np.argmax(score)
    if tone[best] < .72 or chroma[best] < .75 or score[best] < .81:
        return None
    # 同一头像的相邻命中可合并。两个不同目标难分高下时不返回坐标。
    far = np.hypot(xs - xs[best], ys - ys[best]) > 12
    if np.any(score[far] >= score[best] - .10):
        return None
    return _point(xs[best], ys[best])
