"""用可控单调时钟和简化道路图回放点击护栏，全程不连接设备。"""

import unittest

from PIL import Image, ImageDraw

from config import ActionDecision, CUAConfig
from guardrails import StuckGuardrail, is_ground_walk


MINIMAP = [164.8, 252.8]


def _field(dx=0, flash=False):
    # 小地图始终同一位置。角色移动时路网平移，闪烁只改变背景及中心点。
    frame = Image.new("RGB", (1280, 720), 235 if flash else 20)
    draw = ImageDraw.Draw(frame)
    draw.rectangle((114, 84, 308, 280), fill=(22, 22, 22))
    for line in (((145, 138), (231, 138), (231, 232)),
                 ((160, 104), (160, 217), (223, 217))):
        draw.line([(x+dx, y) for x, y in line], fill=(205, 202, 192), width=16)
    if flash:
        draw.ellipse((203, 174, 219, 190), fill="white")
        draw.line((205, 206, 217, 226), fill="red", width=4)
    return frame


def _click(scene="collection", rule="collect_walk", x=450, y=450, **kwargs):
    return ActionDecision(scene=scene, action="click", x=x, y=y, fast_path_rule=rule, **kwargs)


class GroundWalkGuardTests(unittest.TestCase):
    def test_verified_map_displacement_resets_only_the_walk_deadline(self):
        # 长直道背景完全相同，实测大地图位移可延长走位时间，后续原地不动仍会停止。
        frame = _field()
        self.guard.observe_frame(frame)
        for t in (0, 5, 10, 15, 20, 25, 30):
            self.now = t
            if t == 15:
                self.guard.confirm_map_movement()
            self.assertEqual(self.guard.check_repeated_click(_click(), minimap=MINIMAP), t == 30)

    def setUp(self):
        self.now = 0
        self.guard = StuckGuardrail(CUAConfig(), clock=lambda: self.now)

    def test_static_grace_and_deadline_despite_wait(self):
        # 静止的同一帧本会触发 2 步升级、4 步暂停。等待和短时连点不能提前结束。
        frame = _field()
        self.guard.observe_frame(frame)
        for t in (0, 2, 4, 6, 8, 10, 12, 14.99):
            self.now = t
            source = "fast_path" if t % 4 == 0 else "local"
            self.assertFalse(self.guard.check_repeated_click(_click(source=source), minimap=MINIMAP))
            self.assertEqual(self.guard.observe_frame(frame, "click")[0], "ok")
        self.assertFalse(self.guard.check_repeated_click(ActionDecision(action="wait")))
        self.now = 15
        self.assertEqual(self.guard.observe_frame(frame, "wait")[0], "ok")
        self.assertTrue(self.guard.check_repeated_click(_click(), minimap=MINIMAP))
        self.guard.reset()
        self.assertFalse(self.guard.check_repeated_click(_click(), minimap=MINIMAP))

    def test_flicker_and_reopening_map_do_not_reset_timer(self):
        for t in (0, 6, 12, 18):
            self.now = t
            self.guard.observe_frame(_field(flash=t % 12 == 6), "click")
            self.assertEqual(self.guard.check_repeated_click(_click(x=450+t), minimap=MINIMAP), t == 18)
            self.guard.check_repeated_click(_click(rule="collect_minimap", x=165, y=253))
            self.guard.check_repeated_click(_click(rule="collect_back", x=107, y=55))

    def test_displacement_resets_timer_but_same_point_still_stops_later(self):
        walk = _click("quest_map", "", thought="点击右侧空地向前走")
        # 只有道路真实位移能延长同一目标的计时。16 秒后的停止从此处重新计算。
        for t, dx in ((0, 0), (8, 0), (16, 14), (24, 14), (31, 14)):
            self.now = t
            self.guard.observe_frame(_field(dx), "click")
            self.assertEqual(self.guard.check_repeated_click(walk, minimap=MINIMAP), t == 31)

    def test_unconfirmed_field_and_sensitive_targets_keep_original_limits(self):
        regular = _click("field", "", thought="点击地面向右移动")
        self.assertTrue(is_ground_walk(regular, MINIMAP))
        self.assertTrue(is_ground_walk(regular, [128.9, 191.7]))
        self.assertFalse(is_ground_walk(regular, None))
        self.assertFalse(is_ground_walk(regular, MINIMAP, True))
        for d in (_click("quest_map", "", thought="机关弹窗，确认移动到空地"),
                  _click("puzzle", "", thought="向右走"),
                  _click("shop_or_gacha", "", thought="地面移动"),
                  _click("battle_prep", "", thought="地面移动"),
                  _click("field", "", x=683, y=785, thought="点击地面"),
                  _click(rule="collect_hand"), _click(rule="collect_travel"),
                  ActionDecision(action="long_press", scene="collection", x=450, y=450,
                                 fast_path_rule="collect_walk")):
            self.guard.reset()
            self.assertFalse(is_ground_walk(d, MINIMAP))
            flags = [self.guard.check_repeated_click(d, minimap=MINIMAP) for _ in range(3)]
            self.assertEqual(flags, [False, False, True])

    def test_non_walk_static_protection_resumes_immediately(self):
        frame = _field()
        self.guard.observe_frame(frame)
        self.guard.check_repeated_click(_click())
        self.assertEqual(self.guard.observe_frame(frame, "click")[0], "ok")
        self.guard.check_repeated_click(_click(rule="collect_hand"))
        self.assertEqual(self.guard.observe_frame(frame, "click")[0], "ok")
        self.assertEqual(self.guard.observe_frame(frame, "click")[0], "escalate")
