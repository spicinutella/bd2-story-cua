"""收集途中被动遇敌的只读检测。仅识别已经开始的自动战斗，或有免费离开键的胜利页。"""
import re

import numpy as np

from fast_path import DEFEAT_WORDS, _pale_button_row


# 除战败标题外，还拒绝复活、付费、确认弹窗和挑战下一场的界面。
_BLOCK = re.compile("|".join(DEFEAT_WORDS) + (
    r"|^I?END$|失[败敗]|[战戰][败敗]|[复復]活|[续續][关關]|重[试試]|再次挑[战戰]"
    r"|下一[个個級级場场難难]|下[個个][战戰]|[购購][买買]|[储儲充]值|支付|付[费費]"
    r"|[费費]用|花[费費]|消[耗費费]|[钻鑽]石|[价價]格|取消|[确確][认認]|[¥￥$]"
    r"|REVIVE|CONTINUE|RETRY|PURCHASE|COST"
), re.I)


def _free_leave_button(img):
    # 标准结算左侧为红色电源图案。文字两边应是空白按钮底，不能有代币或金额。
    b, g, r = img[653:675, 1040:1062].astype(np.int16).transpose(2, 0, 1)
    red = (r > 130) & (r-g > 52) & (r-b > 50)
    return (75 <= red.sum() <= 155 and (r < 116).sum() >= 260
            and all((img[651:677, a:b].min(axis=2) > 166).mean() > .97
                    for a, b in ((1074, 1103), (1153, 1194))))


def encounter(fast, img):
    """输入 1280×720 BGR 帧。战斗中仅报告等待状态，只有胜利离开提供归一化坐标。"""
    if (not isinstance(img, np.ndarray) or img.shape != (720, 1280, 3) or img.dtype != np.uint8
            or not fast or not fast.enabled or not fast._ready):
        return None
    # 先用底色过滤普通行走、地图和过场画面，避免每一步都额外跑整图 OCR。
    auto = _pale_button_row(img, (1098, 1202), 632, 681) is not None
    leave = _pale_button_row(img, (1080, 1155), 610, 710) is not None and _free_leave_button(img)
    if not (auto or leave):
        return None
    lines = fast._ocr_lines(img, (30, 5, 1210, 702))
    if not lines or any(_BLOCK.search(re.sub(r"\s+", "", line.text)) for line in lines):
        return None

    # 标题左侧的装饰线在宽框中常被读成 I，须单独识别标题。不能把下方奖励当作胜利。
    title = fast._match_ocr(img, ["^VICTORY$", "^战斗胜利$", "^戰鬥勝利$"],
                            (842, 26, 159, 62), only_rec=True, threshold=.92)
    if title:
        if not leave or title.text not in ("VICTORY", "战斗胜利", "戰鬥勝利"):
            return None
        labels = fast._ocr_lines(img, (1069, 643, 137, 42))
        # 飘落的亮色纸屑偶尔会被 OCR 读成三角。仅在整屏也确认了离开文字时，
        # 忽略右侧浅色空白上的微小低分三角。金额、图标和其他文字仍会拦截。
        if len(labels) == 2 and any(i.text in ("离开", "離開") and i.score >= .94 for i in lines):
            def confetti(label):
                x, y, w, h = label.box
                return (label.text in ("▲", "△") and label.score < .5
                        and 1146 <= x and x+w <= 1194 and 650 <= y and y+h <= 678
                        and 0 < w <= 12 and 0 < h <= 13 and img[y:y+h, x:x+w].min() > 164)
            labels = [i for i in labels if not confetti(i)]
        if len(labels) != 1 or labels[0].text not in ("离开", "離開") or labels[0].score < .94:
            return None
        x, y, w, h = labels[0].box
        if 1103 <= x < x+w <= 1153 and 645 <= y < y+h <= 682 and 20 <= w <= 48 and 12 <= h <= 32:
            return {"scene": "victory", "leave": [round((x+w/2)/1.28, 1), round((y+h/2)/.72, 1)]}
        return None
    # 双侧状态文字缺一不可。右侧「结束自动战斗」只用于识别，绝不返回该按钮坐标。
    if auto and not leave and not any(re.search("VICTORY|战斗胜利|戰鬥勝利", line.text) for line in lines):
        active = fast._match_ocr(img, ["^自动战斗中$", "^自動戰鬥中$"],
                                 (63, 593, 100, 30), only_rec=True, threshold=.92)
        if active and active.text in ("自动战斗中", "自動戰鬥中"):
            stop = fast._match_ocr(img, ["^结束自动战斗$", "^結束自動戰鬥$"],
                                   (1102, 639, 109, 31), only_rec=True, threshold=.92)
            if stop and stop.text in ("结束自动战斗", "結束自動戰鬥"):
                return {"scene": "auto_battle"}
    return None
