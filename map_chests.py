"""仅在已确认的 1280×720 行走帧识别目标。返回归一化坐标，不发送游戏输入。"""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image


def _point(x, y):
    return [round(float(x) / 1.28, 1), round(float(y) / .72, 1)]


def _outline(img, x, y, *, minimum=165):
    """箱体两侧都有窄亮边，局部高光或单个灯笼不能作为开箱依据。"""
    sections = []
    for dx, dy in ((-53, 0), (-44, 32), (15, -47), (55, 0), (55, 24), (-10, 44)):
        patch = img[y+dy-10:y+dy+11, max(0, x+dx-12):max(0, x+dx+13)]
        # 除白色高亮数，还要保留相邻的暗部，排除大块纯白窗户和技能闪光。
        gray = patch.min(axis=2)
        sections.append(np.count_nonzero(gray > minimum) >= 12 and np.count_nonzero(gray < minimum-30) >= 8)
    return any(sections[:2]) and any(sections[3:5]) and sum(sections) >= 3


def model_chest_supported(img, xy):
    """只复核模型补充的箱体坐标。普通木箱缺少可互动的双侧高亮描边。"""
    if (not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8
            or not isinstance(xy, (list, tuple)) or len(xy) != 2
            or not all(type(v) in (int, float) and 0 <= v <= 1000 for v in xy)):
        return False
    x, y = round(xy[0]*1.28), round(xy[1]*.72)
    if not _safe_chest(x, y):
        return False
    # 模型中心可能偏离十余像素，要求至少两个相邻采样位置满足双侧亮边。
    # 偏移只用于验证，绝不将搜索出的点直接改作点击坐标。
    matches = 0
    for dx in (0, -12, 12):
        for dy in (0, -12, 12):
            if _outline(img, x+dx, y+dy, minimum=120):
                matches += 1
                if matches >= 2:
                    return True
    return False


@lru_cache(maxsize=1)
def _lock_parts():
    """沿用已有金箱锁扣，缓存边缘裁剪和暗处局部匹配用的纹理。"""
    try:
        with Image.open(Path(__file__).parent / "assets/field/FieldChestGold.png") as im:
            lock = np.asarray(im.convert("L"), dtype=np.float32)
    except OSError:
        return ()
    # 保留至少 2/3 宽的锁扣，底部较容易受光晕影响。
    return tuple((cut, lock[:22, cut:] - lock[:22, cut:].mean()) for cut in range(7))


def _left_edge_chest(small, img):
    """箱子主体还在视野外时，仅点击可见的锁扣。严禁外推到屏幕以外。"""
    # 只看小地图以下、技能栏以上的最左侧 48 像素。无白色描边时跳过相关计算。
    edge = img[330:604, :48].min(axis=2)
    if np.count_nonzero(edge > 185) < 32:
        return None
    b, g, r = small[155:302, :18].astype(np.float32).transpose(2, 0, 1)
    gray = .114*b + .587*g + .299*r
    for cut, part in _lock_parts():
        # 水平位移由裁切量确定，只沿垂直方向比较归一化灰度相关系数。
        views = np.lib.stride_tricks.sliding_window_view(gray[:, :part.shape[1]], part.shape)[:, 0]
        scores = (views * part).mean(axis=(1, 2)) / (np.maximum(views.std(axis=(1, 2)), 5) * part.std())
        best = int(scores.argmax())
        if scores[best] < .72:
            continue
        x, y = 18 - cut, 2 * (155 + best) + 32
        # 右侧近竖直的白边与底部亮边必须同时可见。排除背景和相邻发光物。
        side = img[y-9:y+20, 37-2*cut:50-2*cut].min(axis=2)
        base = img[y+27:y+46, 1:35].min(axis=2)
        if (np.count_nonzero(side.max(axis=1) > 185) >= 19
                and np.count_nonzero(base.max(axis=0) > 185) >= 16
                and np.count_nonzero(side < 135) > 52):
            return _point(x, y)
    return None


def _corner_direction(small, img):
    """左下角只露出半箱时，核实金锁、箱盖弧线、右侧和底部白边，只给靠近方向。"""
    if not _lock_parts() or (img[508:705, :100].min(axis=2) > 180).sum() < 100:
        return {}
    # 探索视野底边，不放宽可以直接交互的屏幕区域。
    b, g, r = small[260:348, :44].astype(np.float32).transpose(2, 0, 1)
    lock = _lock_parts()[0][1]
    windows = np.lib.stride_tricks.sliding_window_view(.114*b + .587*g + .299*r, lock.shape)
    scores = (windows*lock).mean((2, 3)) / (np.maximum(windows.std((2, 3)), 5) * lock.std())
    y, x = np.unravel_index(scores.argmax(), scores.shape)
    if scores[y, x] < .57:
        return {}
    x, y = 2*int(x)+18, 2*int(y)+552
    # 锁孔附近应有金色，盖顶到右下角的亮边应包住较暗的箱体。
    box = img[y-67:y+56, x-18:x+38].astype(np.int16)
    rim = box.min(axis=2) > 175
    if (box.shape[:2] == (123, 56) and (box[60:91, 12:40, 2]-box[60:91, 12:40, 0] > 22).sum() >= 110
            and rim[:50, :49].any(axis=0).sum() >= 41 and rim[46:95, 36:].any(axis=1).sum() >= 33
            and rim[94:, :45].any(axis=0).sum() >= 31 and rim[42:85, :33].mean() < .14):
        return {"chest_direction": _point(x, y)}
    return {}


def lock_action(img):
    """近景锁孔与传送阵手掌共用按钮。逐段核实锁梁和锁体，不能只看白色气泡。"""
    if getattr(img, "shape", None) != (720, 1280, 3):
        return None
    icon = img[549:583, 851:896].min(axis=2)
    # 左右气泡、锁梁上缘、梁中白孔、锁体和底边都必须同帧出现。
    if (icon[10:21, 7:13].mean() > 178 and icon[10:21, 30:36].mean() > 178
            and icon[6:8, 19:23].mean() < 110 and icon[10:13, 19:24].mean() > 175
            and icon[14:18, 17:26].mean() < 92 and icon[15:20, 24:27].mean() < 84
            and icon[24:27, 17:27].mean() > 176):
        return _point(873, 565)
    return None


def market_rim(img):
    """城下小镇东南死巷的屋檐遮住右半边，仅从左侧白边和金锁取靠近点。"""
    if getattr(img, "shape", None) != (720, 1280, 3):
        return None
    # 只在实测箱位附近检查，防止把更远的橙色窗户或屋顶当成宝箱。
    b, g, r = img[340:460, 674:777].astype(np.int16).transpose(2, 0, 1)
    white = (b > 198) & (g > 206) & (r > 210)
    gold = (r - b > 51) & (r > 175) & (g > 115)
    if (white.any(axis=1).sum() >= 78 and white[:43, 18:69].any(axis=0).sum() >= 25
            and white[72:, 13:73].any(axis=0).sum() >= 25 and gold[29:95, 12:69].sum() >= 120
            and g[:, 79:].mean() < 62 and 420 <= white.sum() <= 1600):
        ys, xs = np.nonzero(white)
        return _point(674 + np.median(xs), 340 + np.median(ys))
    return None


def snow_lock(img):
    """雪山西侧的松树挡住箱心。只点露在松树左侧的金锁，不点树冠。"""
    if getattr(img, "shape", None) != (720, 1280, 3):
        return None
    # 从角色左下方寻找竖直的金色锁链。排除宽木板、金币特效和零星亮点。
    b, g, r = img[405:606, 360:620].astype(np.int16).transpose(2, 0, 1)
    ys, xs = np.nonzero((r-b > 44) & (r > 148) & (g > 105))
    if not 320 <= len(xs) <= 1200 or np.ptp(np.percentile(xs, [10,90])) > 26:
        return None
    if not 38 <= np.ptp(np.percentile(ys, [10,90])) <= 74:
        return None
    x, y = 360 + round(np.median(xs)), 405 + round(np.median(ys))
    # 雪地本身也亮，须同时出现锁孔暗纹、左右窄白边和弧形箱盖。
    box = img[y-65:y+45, x-26:x+121].min(axis=2)
    rim = box > 235
    if (_safe_chest(x, y) and 29 <= rim[30:102, :20].any(axis=1).sum() <= 65
            and rim[49:103, 96:140].any(axis=1).sum() >= 27
            and rim[:40, 20:65].any(axis=0).sum() >= 34
            and (box[39:93, 15:43] < 70).sum() >= 280):
        return _point(x, y)
    return None


def _safe_chest(cx, cy):
    # 暗处模板也必须避开顶部、小地图、任务栏和技能区。
    return (42 <= cx <= 1186 and 109 <= cy <= 603 and not
            ((cx < 346 and cy < 332) or (cx > 945 and cy < 368) or (cx > 801 and cy > 385)))


def _chest_target(cx, cy):
    # 坐标位于界面遮罩内只提供方位；调用方必须另选安全的地面走位点。
    if not _safe_chest(cx, cy):
        return {"chest_direction": _point(cx, cy)}
    result = {"chest": _point(cx, cy)}
    if abs(cx - 640) <= 88 and abs(cy - 362) <= 70:
        result["near_chest"] = True
    return result


def _closed_rim(img, cx, cy, *, blue=False):
    """移动时锁链会轻微变形。仅当四条亮边均连续且箱内较暗时才采纳较弱的模板。"""
    # 暗色箱体与奖励特效的局部纹理相近。左右按行、箱盖和下沿按列分别核验，
    # 不以整片白色像素数代替完整的箱体，也不推断超出屏幕部分的轮廓。
    if not (72 <= cx < 1208 and 70 <= cy < 650):
        return False
    box = img[cy-70:cy+71, cx-72:cx+73]
    if blue:
        # 下水道冷光让锁面偏绿、外圈偏青。先独立核实锁面，避免把水光或灯柱当箱子。
        b, g, r = box.astype(np.int16).transpose(2, 0, 1)
        if np.count_nonzero((g-b)[77:96, 102:125] > 8) < 300:
            return False
        rim = (b > 115) & (g > 95) & (b-r > 20) & (b-g > -5) & (b-g < 55) & (g-r > 5)
    else:
        rim = box.min(axis=2) > 165
    return (rim[60:100, :34].any(axis=1).sum() >= 27
            and rim[60:100, 110:].any(axis=1).sum() >= 27
            and rim[:47, 37:108].any(axis=0).sum() >= 50
            and rim[100:, 40:105].any(axis=0).sum() >= 50
            and box[54:95, 45:90].mean() < 128)


def _blue_chest(fast, small, img):
    """林地暗色箱体蓝白边较弱，扫描至最右侧，单独核对箱盖和三面轮廓。"""
    from maa.pipeline import JRecognitionType, JTemplateMatch

    hit = fast._recognize(small, JRecognitionType.TemplateMatch, JTemplateMatch(
        template=["FieldChestMine.png"], threshold=[.65], roi=(0, 18, 640, 324), order_by="Score"))
    if not hit or tuple(hit.box[2:]) != (23, 21):
        return {}
    x, y, w, h = hit.box
    # 以原有矿井木箱模板为锚。裁去一整侧或只剩锁链时无法核实，放弃该帧。
    cx, cy = 2*x + w + 15, 2*y + h - 11
    if cx < 62 or cx > 1236 or cy < 45 or cy > 658:
        return {}
    box = img[cy-43:cy+62, cx-62:cx+49].astype(np.int16)
    b, g, r = box.transpose(2, 0, 1)
    blue = (b > 130) & (g > 92) & (r > 93) & (b-r > 8) & (b-g > 10)
    # 左右竖边按行计数，下沿按列计数，避免将一小片蓝光误认成完整箱子。
    if (blue[46:82, :17].any(axis=1).sum() < 17
            or blue[46:80, 94:].any(axis=1).sum() < 18
            or blue[83:, 16:54].any(axis=0).sum() < 24
            or box[49:75, 21:46].mean() > 132):
        return {}
    return _chest_target(cx, cy)


def _dim_gold(small, img):
    """暗处的锁链和箱盖几乎同色，改用锁孔纹理及右侧狭长亮边定位。"""
    if not _lock_parts():
        return {}
    b, g, r = small.astype(np.float32).transpose(2, 0, 1)
    gray = .114*b + .587*g + .299*r
    # 在半尺寸图中，锁扣模板起点右方 16–22 像素、下方 11–26 像素是白边。
    # 先找细亮边，再和金锁比对，避免直接降低全图阈值后命中人物或路灯。
    mid = gray[:, 2:-2]
    ridge = (mid > 110) & (mid > np.maximum(gray[:, :-4], gray[:, 4:]) + 35)
    band = np.logical_or.reduce([ridge[:, i:i+ridge.shape[1]-6] for i in range(7)])
    counts = band.cumsum(axis=0, dtype=np.int16)
    ys, xs = np.nonzero((counts[26:, 14:] - counts[10:-16, 14:]) >= 11)
    # 过多亮线通常来自过场或密集特效，放弃本帧并限制临时数组大小。
    if not 0 < len(xs) <= 4096:
        return {}
    # 跳过锁链与箱盖交界处，按局部对比度归一化，使用项目已有金箱素材。
    cut, part = _lock_parts()[4]
    part = part[4:]
    part = part - part.mean()
    views = np.lib.stride_tricks.sliding_window_view(gray, part.shape)[ys+4, xs+cut]
    scores = (views * part).mean(axis=(1, 2)) / (np.maximum(views.std(axis=(1, 2)), 5) * part.std())
    for index in np.argsort(-scores):
        if scores[index] < .71:
            break
        cx, cy = 2*int(xs[index])-16, 2*int(ys[index])+33
        if not _safe_chest(cx, cy):
            continue
        # 金色锁扣、底部描边和箱体双侧必须同时存在。画面边缘的孤立锁扣不算。
        lock = img[cy-22:cy+14, cx+20:cx+49].astype(np.int16)
        base = img[cy+23:cy+43, cx+16:cx+55].min(axis=2)
        if (np.count_nonzero(lock[:, :, 2]-lock[:, :, 0] > 30) < 260
                or np.count_nonzero(base.max(axis=0) >= 120) < 26
                or not _outline(img, cx, cy, minimum=120)):
            continue
        return _chest_target(cx, cy)
    return {}


def _left_lock(fast, small, img):
    """部分矿井箱子的锁朝左。仅镜像匹配已有金锁，使用原图坐标复核四面亮边。"""
    from maa.pipeline import JRecognitionType, JTemplateMatch

    hit = fast._recognize(np.ascontiguousarray(small[:, ::-1]), JRecognitionType.TemplateMatch,
                          JTemplateMatch(template=["FieldChestGold.png"], threshold=[.62],
                                         roi=(0, 48, 640, 266), order_by="Score"))
    if not hit or tuple(hit.box[2:]) != (18, 25):
        return {}
    # 复用右锁模板相对于箱心的偏移，翻回原图后再检查技能区与小地图遮挡。
    x, y = hit.box[:2]
    cx, cy = img.shape[1] - (2*x - 16), 2*y + 33
    # 第一记忆空间的紫色光照把外沿染成金色。弱模板仅作候选，另验四条连续
    # 金边、锁扣颜色和深色箱身。只允许直接点可见箱体，不尝试旁边的阵或手掌。
    if _safe_chest(cx, cy) and 72 <= cx < 1208:
        box = img[cy-70:cy+71, cx-72:cx+73].astype(np.int16)
        b, g, r = box.transpose(2, 0, 1)
        gold = (r > 167) & (g > 133) & (r-b > 42) & (g-b > 20)
        if (gold[60:100,:34].any(axis=1).sum() >= 35 and gold[60:100,110:].any(axis=1).sum() >= 35
                and gold[:47,37:108].any(axis=0).sum() >= 56 and gold[100:,40:105].any(axis=0).sum() >= 55
                and (r-b > 28)[48:84,23:52].sum() >= 550 and box[54:95,45:90].mean() < 121):
            return _chest_target(cx, cy)
    if hit.score < .79:
        return {}
    if hit.score >= .89 and 802 <= cx <= 929 and 386 <= cy <= 485 and _outline(img, cx, cy):
        # 亡灵游地阵旁的左锁箱。四边都亮时仅提示靠近，不点右下角的技能或手掌。
        white = img[cy-70:cy+71, cx-72:cx+73].min(axis=2) > 190
        if (white[:39,30:101].any(axis=0).sum() >= 50 and white[34:100,:31].any(axis=1).sum() >= 48
                and white[35:100,-31:].any(axis=1).sum() >= 46 and white[100:,39:96].any(axis=0).sum() >= 46):
            return {"chest_direction": _point(cx, cy)}
    # 量产设施的绿色培养罐会遮住右下沿。锁、箱盖、左边线与罐体都
    # 清楚时只取露出的左锁。若它仍落在技能区，仅给出移动方向。
    if hit.score >= .82 and 720 <= cx <= 1110 and 325 <= cy <= 540 and _outline(img, cx, cy):
        b, g, r = img[cy-60:cy+65, cx-75:cx+72].astype(np.int16).transpose(2, 0, 1)
        white = (b > 192) & (g > 192) & (r > 192)
        tank = (g > 160) & (g-r > 47) & (g-b > 42)
        if (white[:34, :94].any(axis=0).sum() >= 55 and white[25:96, :31].any(axis=1).sum() >= 45
                and tank[61:, 53:].sum() >= 700 and (r[36:90, 22:60] < 90).sum() >= 300):
            return _chest_target(cx-34, cy+10)
    if _closed_rim(img, cx, cy):
        return _chest_target(cx, cy)
    # 日光下的金箱中央太亮。只在金锁高分、左右白边均清晰且锁扣本身可点时改点锁扣。
    if hit.score >= .85 and _safe_chest(cx-34, cy+10) and _outline(img, cx, cy):
        lock = img[cy-22:cy+14, cx-49:cx-20].astype(np.int16)
        if np.count_nonzero(lock[:, :, 2] - lock[:, :, 0] > 30) >= 500:
            return _chest_target(cx-34, cy+10)
    return {}


def tavern_paving(img):
    """布伦城酒馆露台被快捷任务遮挡时，只返回下方开阔石路上的观察点。"""
    # 由可见的箱底 V 形白边验证方位。允许人物落点有轻微偏差，不点击任务栏。
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3):
        return None
    if (img[225:256, 742:792].min(axis=2) > 155).mean() < .8:
        return None
    ridge = img[180:248, 968:1176].min(axis=2) > 190
    shifts = ((-52,25), (-34,32), (-16,37), (0,43), (12,51), (36,39), (50,28))
    for x in range(66, 129, 3):
        for y in range(-18, -2, 2):
            if all(ridge[y+j-5:y+j+6, x+i-4:x+i+5].sum() >= 12 for i,j in shifts):
                return _point(774, 246)
    return None


def _chest(fast, img):
    """半尺寸锁扣与箱盖模板分别对应不同的箱体中心偏移。"""
    from maa.pipeline import JRecognitionType, JTemplateMatch

    small = np.asarray(Image.fromarray(img).resize((640, 360), Image.Resampling.BILINEAR))
    hit = fast._recognize(small, JRecognitionType.TemplateMatch, JTemplateMatch(
        template=["FieldChestGold.png", "FieldChestMine.png"], threshold=[.69, .70],
        roi=(0, 48, 604, 266), order_by="Score"))
    if hit:
        x, y, w, h = hit.box
        # 现有模板分别取自箱体右侧的金锁与左侧的暗色箱盖。
        offset = {(18, 25): (-34, 8), (23, 21): (15, -11)}.get((w, h))
        if offset:
            cx, cy = 2*x + w + offset[0], 2*y + h + offset[1]
            near = abs(cx - 640) <= 88 and abs(cy - 362) <= 70
            # 贴近后角色可能遮挡锁扣。点击手掌还须由路线层另验交互槽。
            safe = _safe_chest(cx, cy)
            if safe and (hit.score >= .80 or near and (w == 18 or hit.score >= .79)) and _outline(img, cx, cy):
                return _chest_target(cx, cy)
            # 部分箱体被小地图缩放键、右侧技能栏挡住时，只输出方位，让角色先靠近。
            # 若整个箱体落入按钮区则忽略。实际可点区域仍由 _safe_chest 严格限制。
            visible = safe or any(_safe_chest(cx+dx, cy+dy)
                                  for dx, dy in ((-32, 0), (32, 0), (0, -32), (0, 32)))
            if visible and _closed_rim(img, cx, cy):
                return _chest_target(cx, cy)
            # 只复用已有右侧金锁模板的高分命中。锁扣独立通过控件检查后才点锁眼。
            if (safe and w == 18 and hit.score >= .79 and _safe_chest(cx+42, cy+14)
                    and _closed_rim(img, cx, cy, blue=True)):
                return _chest_target(cx+42, cy+14)
    edge = _left_edge_chest(small, img)
    if edge:
        return {"chest": edge}
    return (_dim_gold(small, img) or _blue_chest(fast, small, img)
            or _left_lock(fast, small, img) or _corner_direction(small, img))


def _unlit_gate(fast, img):
    """按两处底座石刻定位。只要阵心或边缘仍有光，便不判作未亮。"""
    left = fast._match_template(img, "TpCircle3.png", (260, 166, 595, 373), .72, order_by="Score")
    if not left:
        return {}
    x, y = left.box[:2]
    right = fast._match_template(img, "TpCircle4.png", (x+112, y, 75, 58), .72, order_by="Score")
    if not right or not (121 <= right.box[0] - x <= 133 and 5 <= right.box[1] - y <= 15):
        return {}
    # 两块石刻位于椭圆底座前缘。阵心居中，约在石刻上方 12 像素。
    cx, cy = x + 82, y - 12
    if not (346 <= cx <= 916 and 177 <= cy <= 522):
        return {}
    b, g, r = img[cy-38:cy+60, cx-94:cx+94].astype(np.int16).transpose(2, 0, 1)
    # 亮阵可能被角色、烟火、灯柱遮挡，不能仅凭中央没有亮点作结论。
    if np.count_nonzero((g > 68) & (b > 54) & (g-r > 14)) >= 18:
        return {}
    center = np.maximum.reduce((b, g, r))[16:63, 45:143]
    if not (20 <= center.mean() <= 105 and center.std() >= 9 and np.percentile(center, 95) < 149):
        return {}
    target = {"gate_ground": _point(cx, cy)}
    if abs(cx-640) <= 32 and abs(cy-385) <= 30:
        target["dark_gate"] = True
    return target


def field_targets(fast, img):
    """只返回视觉证据。任何不明确的目标交给上层重新定位。"""
    if (not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8
            or not fast or not fast.enabled or not fast._ready or not fast._templates_ready):
        return {}
    targets = _unlit_gate(fast, img)
    if fast.enable_field_chests and fast._chests_ready:
        targets.update(_chest(fast, img))
    return targets
