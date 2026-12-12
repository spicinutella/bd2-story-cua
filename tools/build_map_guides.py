"""根据给定的 GameWith 地图链接生成候选道路截线与观察点。仅生成时联网。

输入格式与 knowledge/map_guides.json 兼容，也可只提供各区域的 map、fields。
map 为原始攻略图链接，fields 为各宝箱的现场图链接清单。未知区域直接报错。
"""

import argparse
import io
import json
import re
from pathlib import Path
from urllib.request import urlopen

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]


def geometry(mask, interval=6):
    """沿横截线采样亮色道路，忽略独立文字与细线。原始图像无需落盘。"""
    height, width = mask.shape
    lines = []
    for y in range(interval // 2, height, interval):
        road = mask[y-2:y+3].sum(axis=0) >= 3
        spans = np.flatnonzero(np.diff(np.r_[False, road, False])).reshape(-1, 2)
        spans = spans[spans[:, 1] - spans[:, 0] >= 4]
        if spans.size:
            lines.append([y, *spans.flatten().tolist()])
    return {"size": [width, height], "interval": interval, "lines": lines}


def rings(red, n):
    # 红圈在压缩后可能断成许多片。对圆周累积支持度以找回断裂圆环。
    h, w = red.shape
    y, x = np.ogrid[-32:33, -32:33]
    radius = np.hypot(x, y)
    src = np.fft.rfft2(red)
    scores = np.zeros_like(red, dtype=float)
    sizes = np.zeros_like(red, dtype=np.uint8)
    for r in range(16, 31):
        ramp = np.clip(2.4 - abs(radius - r), 0, 1)
        filt = np.fft.rfft2(ramp, s=(h, w), axes=(0, 1))
        conv = np.fft.irfft2(filt * src, s=(h, w), axes=(0, 1))
        corr = np.roll(conv, (-32, -32), (0, 1)) / ramp.sum()
        # 图内普通红色小图标不能满足整圈覆盖。
        sizes[corr > scores] = r
        scores = np.maximum(scores, corr)
    yy, xx = np.ogrid[:h, :w]
    found = []
    for _ in range(n):
        y, x = np.unravel_index(scores.argmax(), red.shape)
        r = int(sizes[y, x])
        found.append((int(x), int(y), r, round(float(scores[y, x]), 3)))
        scores[(yy-y)**2 + (xx-x)**2 < (r+14)**2] = 0
    return found


def project(road, marker):
    """按红圈最近的连续路段生成观察点；跨越大块暗区时放弃。"""
    x, y, r, *_ = marker
    yy, xx = np.nonzero(road)
    distance = np.hypot(xx-x, yy-y)
    if not len(distance) or distance.min() > r+28:
        return None
    ring = distance <= distance.min()+12
    xx, yy, d = xx[ring], yy[ring], distance[ring]
    # 红圈可能同时靠近不同分支，按最近的连片道路选择角度，避免取均值落在墙中。
    theta = np.arctan2(yy-y, xx-x)
    bins = np.rint(theta*16/np.pi).astype(int) % 32
    counts = np.bincount(bins, weights=np.exp(-(d-d.min())/4), minlength=32)
    arc = int(np.argmax(sum(np.roll(counts, i) for i in range(-2, 3))))
    section = (bins-arc+2) % 32 < 5
    return [round(float(xx[section].mean())), round(float(yy[section].mean()))]


def prepare(road, red, count):
    """提取攻略几何。删去边栏、文字和标注编号，保留附近的亮色道路。"""
    h, w = road.shape
    red = red.copy()
    red[:50, :213] = False
    marks = rings(red, count)
    if not marks or min(c[3] for c in marks) < .30:
        raise ValueError("标记数量或圆周匹配度不足")
    road = road.copy()
    road[:52, :294] = road[:52, 450:] = False
    road[:, :106] = road[:, 614:] = False
    if h > 420:
        road[:78, :203] = False
    yy, xx = np.ogrid[:h, :w]
    for x, y, r, _ in marks:
        road[(xx-x)**2+(yy-y)**2 <= (r+1)**2] = False
    return road, marks


def extract(roads, red, source, count):
    """数字坐标属于攻略原图。fields 是证据清单，顺序未必等于 views。"""
    roads, marks = prepare(roads, red, count)
    views = [project(roads, marker) for marker in marks]
    # 现场核对过的位置优先于“离红圈最近”的估计。
    if source.get("method") == "reviewed":
        views = source["views"]
    if len(views) != count or None in views:
        raise ValueError("观察点不完整，请人工核对攻略")
    # 传送阵和宝箱编号是不同证据。重建横截线时只保留同尺寸攻略里核对过的阵心。
    if source.get("gates") and source.get("size") != [roads.shape[1], roads.shape[0]]:
        raise ValueError("攻略图尺寸变动，请重新核对传送阵")
    return {
        "source": source["source"], "map": source["map"], "fields": source["fields"],
        "method": source.get("method", "marker"),
        "markers": [[x, y, r] for x, y, r, _ in marks],
        "views": views, "gates": source.get("gates", []), **geometry(roads)
    }


def read_map(url):
    """只读取公开图库的指定攻略图，在内存中计算色彩区间。"""
    if not re.fullmatch(r"https://img\.gamewith\.jp/img/[a-f0-9]{32}\.(?:png|PNG)", url):
        raise ValueError("无法确认攻略地图来源")
    with urlopen(url, timeout=15) as response:
        image = Image.open(io.BytesIO(response.read(5_000_000)))
        if image.width > 1000 or image.height > 1000:
            raise ValueError("攻略图尺寸变动，请重新校准")
        r, g, b = np.asarray(image.convert("RGB"), dtype=np.int16).transpose(2, 0, 1)
    road = (r > 145) & (g > 140) & (b > 115) & (abs(r-g) < 23) & (abs(b-g) < 50)
    red = (r > 150) & (r-g > 75) & (r-b > 70)
    weak = (r > 100) & (r-g > 50) & (r-b > 42)
    return road, red, weak


def serialize(guides):
    # 每幅地图独立一行，修改某一分区不会让整份数据发生变化。
    return "{\n" + ",\n".join(
        "  " + json.dumps(k, ensure_ascii=False) + ": "
        + json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        for k, v in guides.items()
    ) + "\n}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, help="区域名映射到 map、fields 的 JSON")
    parser.add_argument("output", type=Path, help="仅输出候选数据，复查后再合并入库")
    args = parser.parse_args()
    packs = json.loads((ROOT / "knowledge/map_collection.json").read_text())["packs"]
    entries = {a["name"]: (a["chests"], p["url"]) for p in packs for a in p["areas"]}
    guide_path = ROOT / "knowledge/map_guides.json"
    prior = json.loads(guide_path.read_text()) if guide_path.is_file() else {}
    result = {}
    for name, source in json.loads(args.sources.read_text()).items():
        count, page = entries[name]
        # 输入只有 URL 清单时，沿用相同地图的人工校准。换图后不自动搬用旧坐标。
        if prior.get(name, {}).get("map") == source["map"]:
            source = {**prior[name], **source}
        road, red, weak = read_map(source["map"])
        source["source"] = page
        try:
            result[name] = extract(road, red, source, count)
        except ValueError:
            # 压缩较重的细红圈在常规阈值下会断开，例如第二十章。
            result[name] = extract(road, weak, source, count)
    args.output.write_text(serialize(result), encoding="utf-8")


if __name__ == "__main__":
    main()
