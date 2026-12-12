"""用已确认的分区地图校准攻略观察点。只返回走位目标，不负责点击或计数。"""

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


_GUIDES = Path(__file__).with_name("knowledge") / "map_guides.json"
_STRIDE = 4  # 粗匹配时每四个游戏像素取一个格子。


@lru_cache(maxsize=1)
def _guides():
    # 数据文件仅包含几何截线、攻略出处与观察点。运行时不联网。
    if not _GUIDES.is_file():
        return {}
    return json.loads(_GUIDES.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def extra_guides():
    # 补充攻略与 GameWith 分开保留来源。是否缺箱始终以游戏统计栏为准。
    records = {}
    for filename in ("town_guides.json", "extra_guides.json"):
        path = _GUIDES.with_name(filename)
        if path.is_file():
            records.update(json.loads(path.read_text(encoding="utf-8")))
    return records


def _reference(record):
    """按稀疏水平截线近似道路宽度，省去保存和加载攻略截图。"""
    step = record["interval"]
    lines = record["lines"]
    width, height = record["size"]
    shape = np.zeros((height, width), np.uint8)
    for y, *spans in lines:
        for start, end in zip(spans[::2], spans[1::2]):
            shape[max(0, y-step//2):y+step//2, start:end] = 255
    return Image.fromarray(shape)


def _align(road, record):
    # 游戏地图和攻略都朝北，差别是等比缩放和裁切偏移。用归一化互相关
    # 同时求最佳缩放与平移，匹配全图道路以排除仅局部相似的相邻区域。
    template = _reference(record)
    bounds = template.getbbox()
    if not bounds:
        return None
    template = template.crop(bounds)
    actual = road.reshape(120, _STRIDE, 120, _STRIDE).mean((1, 3))
    norm = np.sqrt((actual * actual).sum())
    if norm < 10:
        return None
    fft_shape = (240, 240)
    freq = np.fft.rfft2(actual, s=fft_shape, axes=(0, 1))
    best = (0., 0., 0., 0.)
    for scale in np.arange(.60, 1.66, .02):
        w, h = (round(v * scale / _STRIDE) for v in template.size)
        if max(w, h) > fft_shape[0]:
            continue
        reduced = np.asarray(template.resize((w, h), Image.Resampling.BOX), float) / 255
        denom = norm * np.sqrt((reduced * reduced).sum())
        if not denom:
            continue
        corr = np.fft.irfft2(freq * np.fft.rfft2(reduced, s=fft_shape, axes=(0, 1)).conj())
        y, x = np.unravel_index(corr.argmax(), corr.shape)
        score = float(corr[y, x] / denom)
        if score > best[0]:
            # 频域平移会将负偏移放到数组尾部。
            dx, dy = (int(v) if v < 120 else int(v)-240 for v in (x, y))
            best = (score, scale, dx * _STRIDE - bounds[0] * scale,
                    dy * _STRIDE - bounds[1] * scale)
    return best if best[0] >= .73 else None


def project_guide(img, area: str):
    """用同一道路变换计算宝箱观察点与传送阵中心，两类坐标均在大地图上。"""
    record = _guides().get(area) or extra_guides().get(area)
    if not record or getattr(img, "shape", None) != (720, 1280, 3):
        return [], []
    left, top = 188, 96
    b, g, r = img[top:top+480, left:left+480].astype(np.int16).transpose(2, 0, 1)
    road = (r > 145) & (g > 140) & (b > 115) & (abs(r-g) < 23) & (abs(b-g) < 50)
    fit = _align(road, record)
    if fit is None:
        return [], []
    # 将 NumPy 标量转为普通浮点数，便于动作白名单验证和 JSON 读写。
    _, scale, dx, dy = map(float, fit)
    # 传送阵图标会遮掉路面，保留中心。实际白环和灰阵由当前截图另行核对。
    gates = [[round((gx*scale+dx+left)/1.28,1), round((gy*scale+dy+top)/.72,1)]
             for gx,gy in record.get("gates", [])]
    # 红圈可能画在路边，人物图标也会遮住路面。仅在近邻道路内修正，
    # 过远或与实机地图不符时放弃该目标，不跨墙猜测其他走廊。
    ys, xs = np.nonzero(road)
    result = []
    for gx, gy in record["views"]:
        x, y = gx * scale + dx, gy * scale + dy
        distance = (ys-y)**2 + (xs-x)**2
        nearest = distance.argmin()
        if distance[nearest] > 14**2:
            continue
        near = distance <= (np.sqrt(distance[nearest])+4)**2
        x, y = float(xs[near].mean()), float(ys[near].mean())
        result.append([round((x+left) / 1.28, 1), round((y+top) / .72, 1)])
    return result, gates


def guide_views(img, area: str) -> list[list[float]]:
    """兼容仅需要宝箱观察点的离线路线检查。"""
    return project_guide(img, area)[0]
