"""只读识别剧情地图。输入原始 BGR 帧，返回的坐标均为 0–1000 的 [x, y]。

仅报告能从本帧确认的项目。导航地图上的传送阵图标只说明位置，
既不能据此判断已激活，也不能把页面中的所有分数都当作宝箱进度。
"""

from __future__ import annotations

import re

import numpy as np

from fast_path import DEFEAT_WORDS, LocalOCRFastPath, is_black_transition_frame
from mfabd2_navigation import recognition, match_node
from map_landmarks import landmarks


def _center(hit):
    x, y, w, h = hit.box
    return [round((x + w / 2) / 1.28, 1), round((y + h / 2) / .72, 1)]


def _brightness(img, hit):
    x, y, w, h = hit.box
    return img[y:y+h, x:x+w].min(axis=2)


def _template(fast, img, name, roi, threshold=.85):
    if fast._templates_ready:
        return fast._match_template(img, name + ".png", roi, threshold, order_by="Score")
    return None


def _native(fast, img, key, minimum, fallback):
    node = recognition(fast, key, minimum)
    if node:
        return fast._recognize(img, node.type, node.param)
    return fallback()


def _node_roi(fast, key, default):
    node = recognition(fast, key)
    return tuple(node.param.roi) if node else default


def _read(fast, img, roi):
    return [item for item in fast._ocr_lines(img, roi) if item.score >= .78 and item.text.strip()]


def travel_dialog(fast, img):
    """MFABD2 的通用确认节点也匹配「生成」。此处仅识别完整、无费用的立即前往提示。"""
    return _destination_dialog(fast, img, ("立即前往",), ("是否立即前往所选目的地?", "是否立即前往所選目的地?"))


def auto_move_dialog(fast, img):
    """出口寻路有独立标题与问句，不能与立即前往的两行文字交叉匹配。"""
    return _destination_dialog(fast, img, ("自动移动", "自動移動"),
                               ("是否自动移动前往所选目的地?", "是否自動移動前往所選目的地?"))


def _destination_dialog(fast, img, titles, questions):
    # 确认按钮和完整五行文案必须同时出现，额外的花费或奖励行也应拒绝。
    button = match_node(fast, img, "travel", .94)
    if not button or button.text not in ("确认", "確認"):
        return None
    lines = fast._ocr_lines(img, (359, 225, 563, 272))
    groups = (titles, questions, ("不再显示", "不再顯示"), ("取消",), ("确认", "確認"))
    if len(lines) != len(groups) or any(i.score < .92 for i in lines):
        return None
    labels = {re.sub(r"\s+", "", i.text).replace("？", "?") for i in lines}
    if not all(labels.intersection(group) for group in groups):
        return None
    return _center(button)


def _area(lines):
    # 同一行有时会拆成区域类型、地名、怪物属性三个框。
    title = "".join(item.text for item in sorted(lines, key=lambda i: i.box[0])
                    if "=" not in item.text)  # 历史回放图可能带有调试坐标。
    title = re.sub(r"\s+", "", title)
    # 罗马数字 I 有时被 OCR 识别成希腊字母 Ι，不能让它变成另一个分区。
    title = re.sub(r"^(?:安全|战斗|戰鬥)[IΙVX|丨ⅠⅡⅢⅣⅤ]*", "", title)
    title = re.split(r"出现|出現", title)[0].strip("|丨·-?")
    title = re.sub(r"(?:普通|晋通|一般|极难|極難|困难|困難)7?$", "", title)
    # 楼层尾字可能同时出现在相邻两个 OCR 框，保留层数和原有繁简体。
    title = re.sub(r"[第弟](\d+)([层層])[层層]*", r"第\1\2", title)
    return title if re.search(r"[\u3400-\u9fff]{2,}|^第\d+[层層]$", title) else ""


def _pagination(img):
    """按标题下方标记读取页码，单页高亮且灰条连续时才返回结果。"""
    # 在 1280×720 帧上每格宽约 34.5px。分别与条上、下的背景比较，
    # 避免右侧半透明任务栏或章节背景变亮时被算作额外的分区。
    band = img[59:75, :740].min(axis=2).astype(np.float32)
    centers = np.rint(207 + 34.5 * np.arange(16)).astype(int)
    samples = band[:, centers[:, None] + np.arange(-9, 10)]
    stripe = samples[6:9].mean(axis=0)
    above, below = samples[:3].mean(axis=0), samples[-3:].mean(axis=0)
    present = ((stripe - (above + below) / 2 > 12) & (stripe - below > 8)).sum(axis=1) >= 16
    active = np.flatnonzero(present & (stripe.mean(axis=1) > 163))
    pages = int(present.sum())
    if len(active) == 1 and pages < len(centers) and present[:pages].all():
        return {"page": int(active[0]) + 1, "pages": pages}
    return {}


def _map_arrow(fast, img, key, roi, result):
    # 圆形按钮紧邻出口标签时模板边缘会被遮盖。只在页码确认还有相邻页时，
    # 用按钮中心的白色折线二次验证低分候选。下方奖励栏的小三角不在此范围。
    arrow = _native(fast, img, key, .85, lambda: _template(fast, img, "Nvimap_Butt_" + key, roi))
    if arrow and np.count_nonzero(_brightness(img, arrow) > 170) >= 15:
        return _center(arrow)
    page = result.get("page")
    if not page or page == (1 if key == "left" else result["pages"]):
        return None
    arrow = _template(fast, img, "Nvimap_Butt_" + key, roi, .71)
    if not arrow:
        return None
    x, y, w, h = arrow.box
    cx, cy = x + w // 2, y + h // 2
    patch = img[cy-10:cy+11, cx-8:cx+9].min(axis=2) > 170
    if key == "right":
        patch = patch[:, ::-1]
    if (25 <= patch.sum() <= 90 and patch[8:13, 1:8].sum() >= 6
            and patch[:5, 8:].sum() >= 5 and patch[-5:, 8:].sum() >= 5):
        return _center(arrow)
    return None


def _chest_centers(white):
    """在左下统计栏内通过箱盖、暗缝、锁孔和底边定位宝箱。"""
    # 无论宝箱排在第几格，先用整条水平边和下一行暗缝缩小候选范围。
    edges = np.convolve(white[6].astype(int), np.ones(21, dtype=int), mode="valid")
    # 视网膜屏幕缩小时，暗缝可能仅保留一行完整的暗像素。
    seams = np.convolve(white[7:9].all(axis=0), np.ones(21, dtype=int), mode="valid")
    centers = []
    for offset in np.flatnonzero((edges >= 17) & (seams < 7)):
        slot = white[:, offset:offset+21]
        if (slot[:5].mean() > .73 and slot[9:15, 10:12].mean() < .32
                and slot[9:15, 3:8].mean() > .70 and slot[9:15, 14:18].mean() > .70
                and slot[-2:].mean() > .80):
            centers.append(165 + int(offset) + 11)
    return centers


def _empty_counter(img):
    # 核实统计栏右端问号的亮圆与暗色笔画。全黑、过场、被遮挡的页脚不算无宝箱。
    help_icon = img[644:652, 477:492].min(axis=2)
    if (help_icon > 90).sum() < 55 or (help_icon < 80).sum() < 10:
        return False
    # 钱袋、采集物与搜索图标也可带分数，但没有宽而实的箱盖。只要疑似
    # 箱盖仍可见，哪怕锁孔、暗缝或数字不清，也必须重读，不能判为无宝箱。
    lid = img[628:634, 165:425].min(axis=2) > 90
    return np.convolve(lid.sum(axis=0), np.ones(21, dtype=int), mode="valid").max() < 80


def _chest_count(fast, img):
    # 收齐时图标变灰，实图盖沿约 137、暗缝约 97。两种亮度仍须满足相同几何条件。
    strip = img[628:648, 165:425].min(axis=2)
    # 归一化截图时允许图标纵向偏差一像素，多个真正不同的候选仍视作歧义。
    lit = [x for y in range(3) for x in _chest_centers(strip[y:y+18] > 165)]
    dim = [x for y in range(3) for x in _chest_centers(strip[y:y+18] > 109)]
    centers = sorted(set(lit + dim))
    if not centers or centers[-1] - centers[0] > 5:
        return None
    center = centers[len(centers)//2]
    hit = fast._match_ocr(img, [r"^[0-9]{1,2}/[0-9]{1,2}$"], (center-27, 650, 55, 24),
                          only_rec=True, threshold=.92)
    if hit and re.fullmatch(r"[0-9]{1,2}/[0-9]{1,2}", hit.text):
        done, total = map(int, hit.text.split("/"))
        # 灰色图标只接受满额计数，避免把阴影或其他道具进度当作宝箱。
        if total > 0 and done <= total and (lit or done == total):
            return [done, total]
    return None


def _gate_points(fast, img):
    """读取所有超过阈值的传送阵图标。Maa 的 all_results 还包含未过阈值的候选。"""
    node = recognition(fast, "gate", .82)
    if not node:
        hit = _template(fast, img, "Nvi_TpCircleMap", (197, 76, 440, 535), .82)
        return [_center(hit)] if hit else []
    try:
        job = fast._tasker.post_recognition(node.type, node.param, img).wait()
        if not job.succeeded:
            return []
        detail = job.get()
        reco = detail.nodes[0].recognition if getattr(detail, "nodes", None) else detail
        if not reco or not reco.hit:
            return []
        return [_center(item) for item in (reco.filtered_results or [reco.best_result])
                if item and item.box and item.score >= .82]
    except (ImportError, AttributeError, TypeError, RuntimeError):
        # 旧版接口只暴露最佳匹配。
        hit = match_node(fast, img, "gate", .82)
        return [_center(hit)] if hit else []


def _exit_point(img, item):
    """地图上的邻区须有高置信度地名，且下方红色交叉剑的四条斜边都清晰。"""
    x, y, w, h = item.box
    if item.score < .92 or not (8 <= h <= 23 and 22 <= w <= 185):
        return None
    cx, cy = round(x + w / 2), round(y + h / 2) + 15
    if not (208 <= cx <= 625 and 90 <= cy <= 598):
        return None
    b, g, r = img[cy-11:cy+11, cx-11:cx+11].astype(np.int16).transpose(2, 0, 1)
    red = (r > 155) & (r - g > 45) & (r - b > 45)
    if 65 <= red.sum() <= 185 and red[8:14, 8:14].sum() >= 10 and all(
            red[i:i+6, j:j+6].sum() >= 2 for i in (0, 16) for j in (0, 16)):
        return [round(cx / 1.28, 1), round(cy / .72, 1)]
    return None


def route_banner(img):
    """自动进食或左侧奖励横幅会遮挡道路及头像。只在地图页检查。"""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3):
        return False
    # 左侧材料奖励提示有横向蓝底和同一行的白色字。单独的道路、标题或图标不算。
    b, g, r = img[225:460, 196:364].astype(np.int16).transpose(2, 0, 1)
    blue = ((b > g+13) & (g > r+12) & (b >= 82)).sum(axis=1)
    if np.count_nonzero(blue > 105) >= 18:
        letters = (img[225:460, 196:306].min(axis=2) > 185).sum(axis=1)
        if letters[blue > 105].sum() >= 100:
            return True
    # 同时要求中间的亮字与横贯两侧的上下两道明暗边界，排除单独的道路和地名。
    if np.count_nonzero(img[158:179, 540:740].min(axis=2) > 190) < 180:
        return False
    upper, inside_top, inside_bottom, lower = img[[152,155,182,185], 240:1080].mean(axis=2)
    return bool(np.count_nonzero((inside_top < .85*upper) & (inside_bottom < .85*lower)) >= 440)


def _navigation(fast, img, title):
    # 地图页的世界地图按钮与左侧开关同时出现，后方灰暗的控件不作为证据。
    if np.mean(img[647:670, 1024:1168].min(axis=2) > 165) < .55:
        return None
    footer = "".join(line.text for line in _read(fast, img, _node_roi(fast, "footer", (547, 612, 646, 73))))
    if not (re.search("世界地[图圖]", footer) and re.search("查看|探索|任[务務]", footer)):
        return None
    # 开箱后的成就条覆盖地名右半边。等横幅消失再读，避免把截断的标题写成新分区。
    b, g, r = img[36:53, 355:925].astype(np.int16).transpose(2, 0, 1)
    banner = ((b > r+20) & (r > g+12) & (g > 48)) | ((r > g+16) & (g > b+25) & (b > 40))
    if banner.mean() > .76 or any("成就" in i.text or "✓" in i.text for i in title):
        return {"scene": "loading"}
    result = {"scene": "map", **_pagination(img)}
    if any(i.text.startswith("安全") for i in title):
        result["safe_zone"] = True
    back = _template(fast, img, "BackButGe", (93, 11, 80, 62), .90)
    if back and np.count_nonzero(_brightness(img, back) > 190) > 32:
        result["back"] = _center(back)
    area = _area(title)
    if area:
        result["area"] = area
    if area == "官邸地下":
        # 该剧情阶段两扇门在地图上显示为可通行，实景却提示「还有事情要做」。
        result["mansion_doors"] = any(
            re.search("追[赶趕]拉德[尔爾]", line.text) and line.score >= .9
            for line in _read(fast, img, (748, 51, 316, 71)))
    count = _chest_count(fast, img)
    if count:
        result["chest_count"] = count
        result["counter_status"] = "count"
    else:
        result["counter_status"] = "none" if _empty_counter(img) else "unknown"
    for key, roi in (("left", (123, 299, 108, 94)), ("right", (615, 300, 136, 98))):
        arrow = _map_arrow(fast, img, key, roi, result)
        if arrow:
            result[key] = arrow
    # 允许未点亮的灰色图标。不可用移动魔法阵列表中相似的 29px 图标代替。
    gates = _gate_points(fast, img)
    if gates:
        result.update(gate=gates[0], gates=gates)
    exits = {}
    board = recognition(fast, "board")
    board_names = board.param.expected if board else ("探索告示板", "任務布告欄")
    for item in _read(fast, img, _node_roi(fast, "gate_menu", (134, 88, 513, 494))):
        text = re.sub(r"\s+", "", item.text)
        if item.score >= .86 and re.fullmatch(r"(移动|移動)?魔法[阵陣]", text):
            result["gate_menu"] = _center(item)
        elif item.score >= .92 and text in board_names:
            result["board_menu"] = _center(item)
        elif re.search(r"[\u3400-\u9fff]{2,}", text):
            point = _exit_point(img, item)
            if point:
                exits[text] = point if text not in exits else None
    if any(exits.values()):
        result["exits"] = {name: p for name, p in exits.items() if p}
    result.update(landmarks(img))
    return result


def _packs(fast, img):
    tabs = _read(fast, img, _node_roi(fast, "tab", (35, 495, 1000, 48)))
    story = next((i for i in tabs if re.search(r"(?:剧情|劇情|故事)(?:游戏|遊戲)卡", i.text)), None)
    siblings = [i for i in tabs if re.search(r"每[周週]|最近|角色|店[长長]", i.text)]
    if story is None or not siblings:
        return None
    # 非选中标签是灰字，选中标签为白字。两者需有明显的亮度差。
    bright = np.percentile(_brightness(img, story), 95)
    other = max(np.percentile(_brightness(img, i), 95) for i in siblings)
    result = {"scene": "packs", "story_tab": _center(story)}
    if bright > 185 and other < 145:
        result["story_selected"] = True
    elif bright < 145 and other > 185:
        result["story_selected"] = False
    return result


def _lit_gate(fast, img):
    # 站在阵心时，底座左右两处石刻位于角色脚下，且中间两侧都有青绿色发光纹。
    blue, green, red = img[349:423, 566:714].astype(np.int16).transpose(2, 0, 1)
    glow = (blue > 70) & (green > 99) & (green - red > 44)
    if min(glow[:, :43].sum(), glow[:, -43:].sum()) < 300:
        return False
    left = _template(fast, img, "TpCircle3", (526, 364, 106, 94), .66)
    right = _template(fast, img, "TpCircle4", (654, 368, 106, 94), .66)
    if not (left and right):
        return False
    return (117 <= right.box[0] - left.box[0] <= 137 and
            4 <= right.box[1] - left.box[1] <= 16)


def _nearby_glow(img, *, known_gate=False):
    """半遮挡阵心的蓝色外缘和绿色内圈。仅作辅助，另须手掌和同区地图佐证。"""
    b, g, r = img[290:435, 501:779].astype(np.int16).transpose(2, 0, 1)
    cyan = (g-r > 35) & (g > 135) & (b > 120)
    blue = (b-r > 40) & (b > 155) & (g > 140)
    green = (g-b > 23) & (g-r > 30) & (g > 140)
    if known_gate:
        # 森林阵刚亮时先闪绿光，随后才有蓝圈。仅在走向已知目标且有手掌时用来触发读图。
        return bool((cyan.sum() >= 650 and green.sum() >= 240 and blue.sum() >= 400)
                    or (cyan.sum() >= 1700 and green.sum() >= 1700))
    return bool(cyan.sum() >= 1400 and green.sum() >= 440 and blue.sum() >= 500)


def carrying_object(fast, img):
    """物件被举起时冲刺键熄灭。只认向下箭头、独立底座和人物上下两处蓝光。"""
    if not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3):
        return False
    arrow = img[542:588, 851:897].min(axis=2) > 155
    if not (420 <= arrow.sum() <= 550 and arrow[6:16,19:26].mean() > .9
            and arrow[17:21,16:29].mean() > .9 and arrow[34:39,11:33].mean() > .9
            and arrow[28:31,9:35].mean() < .2 and arrow[7:14,8:15].mean() < .1
            and arrow[7:14,29:35].mean() < .1):
        return False
    b,g,r = img[160:380, 575:700].astype(np.int16).transpose(2,0,1)
    glow = (b > 214) & (b-r > 65) & (g > 130)
    return bool(glow[:110].sum() > 900 and glow[115:].sum() > 650
                and _template(fast, img, "UI_QuickPack_GE", (476,610,170,90))
                and _template(fast, img, "UI_miniMap_B", (306,257,32,36), .64))


def _sunlit_minimap(img):
    """强光透过半透明按钮时，大地图左侧的深色剑形按钮仍清晰。"""
    light = img[263:287, 312:332].min(axis=2)
    # 过曝的减号两侧为白色，中线仍较暗。全白转场不能通过。
    if (np.mean(light > 235) < .72 or light[10:14, 5:15].mean() > 230
            or min(light[6:10, 4:16].mean(), light[14:18, 4:16].mean()) < 241):
        return False
    # 缩放钮在大号位置，左侧应同时有剑锋、护手及两片暗底。
    icon = img[255:295, 101:141].min(axis=2).reshape(20, 2, 20, 2).mean(axis=(1, 3))
    return (np.count_nonzero(icon[np.arange(6,14), np.arange(13,5,-1)] > 150) >= 7
            and icon[5:9, 4:9].mean() < 65 and icon[9:12, 15:18].mean() < 65
            and np.count_nonzero(icon[12:16, 12:16] > 150) >= 6)


def _field(fast, img):
    boot = _native(fast, img, "field", .85, lambda: _template(fast, img, "Run", (1040, 516, 120, 110)))
    # 仅在双图标和高置信卡带入口同时成立时，补读被亮窗冲淡的冲刺键。
    sunlit = not boot and _sunlit_minimap(img)
    if sunlit:
        boot = _template(fast, img, "Run", (1040, 516, 120, 110), .81)
    if not boot or np.mean(_brightness(img, boot) > 175) < .16:
        return None
    pack = _template(fast, img, "UI_QuickPack_GE", (476, 610, 170, 90))
    if pack and np.mean(_brightness(img, pack) > 175) < .15:
        pack = None
    if sunlit and (not pack or pack.score < .95):
        return None
    # 大号的「－」与小号的「＋」共用白色圆环，先在各自的窄框内复核亮度。
    minimap = None
    large = _node_roi(fast, "large_minimap", (306, 257, 32, 36))
    for roi, center, threshold in ((large, (211, 182), .64),
                                   ((215, 166, 32, 36), (165, 138), .73)):
        zoom = _template(fast, img, "UI_miniMap_B", roi, threshold)
        if zoom and np.mean(_brightness(img, zoom) > 175) >= .35:
            minimap = [round(center[0] / 1.28, 1), round(center[1] / .72, 1)]
            break
    if not minimap and pack and pack.score >= .95 and (sunlit or _sunlit_minimap(img)):
        minimap = [164.8, 252.8]
    if not (pack or minimap):
        return None
    moving = _native(fast, img, "moving", .85, lambda: _template(fast, img, "AutoNvi_ico", (619, 623, 41, 41)))
    moving = moving or _native(fast, img, "moving_text", .80, lambda: fast._match_ocr(
        img, ["自动移动中", "自動移動中"], (539, 551, 194, 72), threshold=.80))
    result = {"scene": "field", "moving": bool(moving)}
    if minimap:
        result["minimap"] = minimap
    if pack:
        result["pack_button"] = _center(pack)
    hand = fast.detect_interaction_hand(img, node=recognition(fast, "hand", .90))
    if hand:
        result["hand"] = list(hand)
    # 角色到达的一瞬间，发光的阵和石刻已经出现，手掌可能晚一帧才亮。
    if not moving and _lit_gate(fast, img):
        result["lit_gate"] = True
    elif hand and not moving and _nearby_glow(img):
        result["gate_glow"] = True
    return result


def _now_loading(fast, img):
    """跨区的圆形淡入淡出时，右下奔跑人物的姿势在变，两行英文保持不变。"""
    # 先验证文字间的黑色空隙和两行亮色笔画，普通游戏画面免做额外 OCR。
    if (np.mean(img[648:655, 1054:1147].max(axis=2) < 40) < .94
            or np.count_nonzero(img[622:648, 1054:1112].min(axis=2) > 128) < 160
            or np.count_nonzero(img[655:682, 1054:1148].min(axis=2) > 128) < 320):
        return False
    lines = sorted(fast._ocr_lines(img, (1042, 606, 112, 96)), key=lambda line: line.box[1])
    return [line.text.strip().upper() for line in lines if line.score >= .90] == ["NOW", "LOADING"]


def observe(fast: LocalOCRFastPath, bgr_img: np.ndarray) -> dict:
    """识别当前画面，不执行输入、导航或修改任务记录。"""
    if not bgr_img.size or bgr_img.ndim != 3 or bgr_img.shape[2] != 3:
        return {"scene": "unknown", "reason": "无有效 BGR 画面"}
    if is_black_transition_frame(bgr_img):
        return {"scene": "loading"}
    if not fast or not fast.enabled or not fast._ready or not fast._templates_ready:
        return {"scene": "blocked", "reason": "地图巡查需要可用的本地 OCR 和图标模板"}
    img = fast._template_frame(bgr_img)
    if np.mean(img[45:705:5, :40:4].min(axis=2) > 245) > .98:
        return {"scene": "blocked", "reason": "游戏窗口左侧有白边，检查截图范围"}
    # 凯洛山的桥和粘网在大地图上仍显示可走。只匹配实景碰壁提示，
    # 不匹配任务栏的“通过黄色魔力屏障”或“前往魔物粘网陷阱”。
    risk = fast._match_ocr(img, DEFEAT_WORDS + ["购买", "購買", "支付", "充值", "儲值", "复活", "復活",
                                               "魔力屏障[挡擋]住了[桥橋]",
                                               "消除[粘黏][网網]陷阱的方法"],
                           (258, 12, 770, 548), threshold=.65)
    if risk:
        return {"scene": "blocked", "reason": risk.text}
    # 有旋转图案的加载页比纯黑过场亮。仅在大面积深色背景上复核原生游戏标识。
    if (np.mean(img[40:704:12, ::12].max(axis=2) < 48) > .98
            and _native(fast, img, "loading_dark", .88,
                        lambda: _template(fast, img, "UI_loading_black", (501, 290, 266, 119), .88))):
        return {"scene": "loading"}
    if _now_loading(fast, img) or any(match_node(fast, img, key, .90) for key in ("loading_transition", "loading_full")):
        return {"scene": "loading"}
    field = _field(fast, img)
    if field:
        return field
    if carrying_object(fast, img):
        return {"scene": "carrying", "put_down": [682.8, 784.7]}
    # 自动跨区时，冲刺键变暗、卡带入口隐藏。仅当取消图标与自动移动文字同时出现时
    # 才视为转场等待，不把此帧当作可以开图、走路或开箱的普通场景。
    if match_node(fast, img, "moving", .90) and match_node(fast, img, "moving_text", .85):
        return {"scene": "loading"}
    title = _read(fast, img, _node_roi(fast, "title", (171, 15, 555, 48)))
    if any(re.search("移[动動]魔法[阵陣]", i.text) for i in title):
        result = {"scene": "teleport"}
        back = _template(fast, img, "BackButGe", (93, 11, 80, 62), .90)
        if back and np.count_nonzero(_brightness(img, back) > 190) > 32:
            result["back"] = _center(back)
        area = _area(_read(fast, img, (438, 626, 398, 45)))
        if area:
            result["area"] = area
            # 移动魔法阵页面的返回键比普通地图靠左。确认标题、地名及白色箭头两臂。
            white = img[22:56, 96:119].min(axis=2) > 175
            if (white[7:14, 10:18].sum() >= 9 and white[14:21, 4:11].sum() >= 16
                    and white[21:29, 10:18].sum() >= 9 and 40 <= white.sum() <= 130):
                result["back"] = [84, 55]
        return result
    matched = _navigation(fast, img, title) or _packs(fast, img)
    if matched:
        return matched
    # 从主菜单回到原来的场域。只允许左上返回键，不碰右下商店或活动入口。
    back = _template(fast, img, "BackButGe", (93, 11, 80, 62), .90)
    if back and np.count_nonzero(_brightness(img, back) > 190) > 32:
        return_label = fast._match_ocr(img, ["^返回战场$", "^返回場域$", "^返回戰場$"],
                                       (922, 641, 172, 61), threshold=.91)
        if return_label and fast._match_ocr(img, ["^我的小屋$", "^好友$", "^公[会會]$"],
                                            (75, 89, 263, 85), threshold=.91):
            return {"scene": "home", "back": _center(back)}
    return {"scene": "unknown"}
