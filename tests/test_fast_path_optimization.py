"""高频规则的保护条件和原始截图回放。回放使用只读控制器，不发送游戏输入。"""

import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np
from PIL import Image

# 允许从项目外通过 unittest discover 加载业务模块。
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from config import resolve_default_mfabd2_root
from fast_path import LocalOCRFastPath, _is_quest_title_line, _quest_tracker_from_lines, is_black_transition_frame


class FastPathRulesTests(unittest.TestCase):
    def setUp(self):
        # 背景模拟可见普通画面，各测试分别声明当前帧命中了哪些证据。
        self.frame = np.full((720, 1280, 3), 45, dtype=np.uint8)
        self.fast = LocalOCRFastPath(Path('.'))
        self.fast._ready = self.fast._templates_ready = True
        self.fast._match_template = Mock(return_value=None)
        self.fast._match_ocr = Mock(return_value=None)

    def test_exploration_popups_correct_model_coordinates_and_reject_ambiguous_buttons(self):
        from config import ActionDecision
        from main import verify_hud_click

        # 用第 405、416 步的文字位置重建 OCR 结果，模拟模型点到通关奖励或正文。
        def line(text, x, y):
            return SimpleNamespace(text=text, box=[x-20, y-10, 40, 20], score=.99)

        for rule, thought, old_y, x, y, left, right, body in [
            ('explore_accept', '困难难度弹窗，点领取探索开始主线战斗', 528, 709, 529, 506, 775,
             [line('困难难度', 650, 190), line('是否开始主线任务？', 640, 226),
              line('推荐战斗力', 510, 275), line('当前战斗力', 510, 306),
              line('16,602', 772, 275), line('34274', 772, 306), line('通关奖励', 639, 381)]),
            ('explore_go', '困难难度弹窗，点击立刻前往开始探索', 435, 740, 436, 443, 837,
             [line('进行快速探索', 634, 291), line('Ⅲ 极难难度', 635, 319),
              line('是否前往快速探索界面？', 790, 370)]),
            # 第 247–254 步暂停原图把盾牌读成 ①，日志截图则只读出「普通难度」。
            ('explore_go', '普通难度弹窗，点击立刻前往', 604, 741, 436, 443, 837,
             [line('进行快速探索', 639, 288), line('①普通难度', 638, 321),
              line('完成普通难度后，可省略剧情快速进行探索。是否前往快速探索界面？', 635, 369)]),
        ]:
            with self.subTest(rule=rule):
                self.frame.fill(45)
                self.frame[y-16:y+17, left:right] = 220
                buttons = [line('取消', 565, y), line('领取探索' if rule == 'explore_accept' else '立刻前往', x, y)]
                self.fast._ocr_lines = Mock(return_value=body + buttons)
                result = self.fast.check(self.frame)
                self.assertEqual((result.action, result.fast_path_rule), ('click', rule))
                self.assertAlmostEqual(result.x * 1.28, x, delta=.1)
                self.assertAlmostEqual(result.y * .72, y, delta=.1)
                for source in ['local', 'deepseek_expert']:
                    proposal = ActionDecision(source=source, scene='quest_map', action='click', x=558, y=old_y, thought=thought)
                    fixed = verify_hud_click(proposal, self.fast, self.frame, None, 'skip', False)
                    self.assertEqual((fixed.x, fixed.y), (result.x, result.y))
                    self.assertEqual(verify_hud_click(proposal, self.fast, self.frame, None, 'read', False).action, 'wait')
                # 两个按钮、清晰文字和免费提示都必须成立。手动模式不能被快速路径覆盖。
                for options in [{'allow_quick_explore': False}, {'allow_field_interaction': False}, {'story_mode': 'read'}]:
                    self.assertNotEqual(getattr(self.fast.check(self.frame, **options), 'fast_path_rule', None), rule)
                for bad in [buttons[:1], buttons[1:], buttons * 2, buttons + [line('消耗钻石', 640, 380)]]:
                    self.fast._ocr_lines.return_value = body + bad
                    self.assertEqual(self.fast.check(self.frame).action, 'wait')
                if rule == 'explore_go':
                    self.fast._ocr_lines.return_value = body[:-1] + buttons
                    self.assertIn('提示正文', self.fast.check(self.frame).thought)
                    self.fast._ocr_lines.return_value = [body[0], line('普通难度', 640, 321), body[-1]] + buttons
                    self.assertEqual(self.fast.check(self.frame).fast_path_rule, 'explore_go')
                if rule == 'explore_accept':
                    # 战力不能截断首位，也不能把不完整的数字当成低推荐值。
                    for value in ['116602', '16/602', '']:
                        body[4].text = value
                        self.fast._ocr_lines.return_value = body + buttons
                        self.assertEqual(self.fast.check(self.frame).action, 'pause_for_human')
                self.fast._match_ocr.return_value = SimpleNamespace(text='战斗失败')
                self.assertEqual(self.fast.quick_exploration_action(self.frame).scene, 'battle_result')
                self.fast._match_ocr.return_value = None

    def test_replay_is_not_a_new_difficulty_or_a_quick_exploration(self):
        # 再次挑战弹窗只能取消，不能用「同意」重新启动无奖励的普通主线。
        self.frame[493:531, 444:835] = 220
        lines = [SimpleNamespace(text=text, box=[x-20, y-9, 40, 18], score=.99) for text, x, y in [
            ('再次挑战任务', 638, 215), ('普通难度', 640, 277), ('取消', 538, 511),
            ('同意', 739, 511), ('再次挑战时将沿用原主线任务的规则，完成后不会发放奖励。', 639, 359)]]
        self.fast._ocr_lines = Mock(return_value=lines)
        cancel = self.fast.check(self.frame)
        self.assertEqual((cancel.fast_path_rule, cancel.action), ('explore_cancel_replay', 'click'))
        self.assertAlmostEqual(cancel.x * 1.28, 538, delta=.1)
        self.assertAlmostEqual(cancel.y * .72, 511, delta=.1)
        self.fast._ocr_lines.return_value = lines[:-1]
        self.assertEqual(self.fast.check(self.frame).action, 'wait')

    def test_only_story_shelf_opened_after_completion_can_advance(self):
        from unittest.mock import patch
        # 置顶卡会改变位置。按真实编号从 7 到 8，禁止把相邻的 1 当作下一章。
        cards = {7: (90, 830), 1: (204, 830), 8: (767, 830), 9: (880, 830)}
        self.fast._ocr_lines = Mock(return_value=[
            SimpleNamespace(text='可进行困难难度', box=[926, 639, 113, 19], score=.99),
            SimpleNamespace(text='Ⅲ可进行极难难度', box=[1069, 639, 113, 19], score=.99)])
        with patch('map_vision._packs', return_value={'story_selected': True}), \
                patch('map_collection.pack_targets', return_value=cards), \
                patch('map_shelf_vision.verified_packs', return_value=(cards, 7)):
            self.assertIsNone(self.fast.check(self.frame))
            d = self.fast.check(self.frame, previous_rule='explore_story_tab')
            self.assertEqual((d.fast_path_rule, d.x, d.y), ('explore_next_pack', 767, 830))
            # 有封面且无可挑战标签的第 8 章可以略过。缺失编号时不猜测，也不跨过未知的第 8 章。
            self.fast._ocr_lines.return_value.pop(0)
            self.assertEqual(self.fast.check(self.frame, previous_rule='explore_packs').x, 880)
            del cards[8]
            self.assertEqual(self.fast.check(self.frame, previous_rule='explore_packs').action, 'wait')
            self.assertIsNone(self.fast.check(self.frame, previous_rule='explore_packs', allow_quick_explore=False))

    def test_completed_story_guide_waits_for_the_real_exit(self):
        # 第 634 步盖章时书页已展开，下一帧才显示书外的「前往游戏卡珍藏集」。
        self.frame[120:610, 390:888] = 240
        self.fast._ocr_lines = Mock(return_value=[
            SimpleNamespace(text=t, score=.99) for t in ('指南', '主线探索', '困难', '完成', '极难', '可进行')
        ])
        self.assertEqual(self.fast.check(self.frame).action, 'wait')
        self.frame[624:675, 953:1173] = 222
        button = SimpleNamespace(text='前往游戏卡珍藏集', box=[984, 636, 155, 22], score=.99)
        self.fast._match_ocr.side_effect = lambda img, labels, *args, **kw: button if '^前往游戏卡珍藏集$' in labels else None
        d = self.fast.check(self.frame)
        self.assertEqual((d.action, d.fast_path_rule), ('click', 'explore_guide'))
        self.assertAlmostEqual(d.x * 1.28, 1061.5, delta=.1)
        self.assertAlmostEqual(d.y * .72, 647, delta=.1)
        self.fast._ocr_lines.return_value = []
        self.assertIsNone(self.fast._exploration_guide(self.frame))

    def test_black_transition_and_dark_dungeon(self):
        self.frame.fill(8)
        self.assertTrue(is_black_transition_frame(self.frame))
        d = self.fast.check(self.frame)
        self.assertEqual((d.action, d.wait_sec, d.fast_path_rule), ('wait', 0.6, 'black_transition'))
        self.fast._match_ocr.assert_not_called()
        # 几乎全黑，但角落仍显示小地图；原始均值/标准差两个条件都会通过。
        self.frame[20:90, 18:124] = 115
        self.assertFalse(is_black_transition_frame(self.frame))
        self.fast.enabled = False
        self.assertIsNone(self.fast.check(np.zeros_like(self.frame)))

    def test_single_arrow_and_read_mode(self):
        self.frame[30:67, 1026:1083] = 250
        self.fast._match_template.side_effect = lambda im, name, *args: (
            SimpleNamespace(box=(1026, 30, 57, 37)) if name == 'UI_Skip.png' else None
        )
        # 抽卡等界面也可能出现快进箭头，不能仅凭箭头点击。
        self.assertIsNone(self.fast.check(self.frame))
        self.fast._match_template.reset_mock()
        self.assertIsNone(self.fast.check(self.frame, story_mode='read'))
        self.assertFalse(any(call.args[1] == 'UI_Skip.png' for call in self.fast._match_template.call_args_list))

    def test_gray_curtain_only_immediately_after_skip_confirmation(self):
        # 游戏转场底色是 22；外围已经露出 HUD 也可以短等，但普通暗景必须照常判断。
        gray = np.full_like(self.frame, 22)
        gray[:60] = 174
        self.assertIsNone(self.fast.check(gray))
        wait = self.fast.check(gray, after_skip_confirm=True)
        self.assertEqual((wait.fast_path_rule, wait.action, wait.wait_sec), ('skip_fade', 'wait', 0.6))
        gray[230:480, 400:810] = [60, 85, 30]
        self.assertIsNone(self.fast.check(gray, after_skip_confirm=True))

    def test_battle_transition_logo_does_not_repeat_previous_click(self):
        # 深色画面还要匹配加载标志。亮起 HUD 后即使中央图案相似也不延长等待。
        self.frame.fill(22)
        self.fast._match_template.side_effect = lambda img, name, *args: name == 'UI_loading_black.png' or None
        d = self.fast.check(self.frame)
        self.assertEqual((d.fast_path_rule, d.action), ('loading_logo', 'wait'))
        self.frame[100:280, 60:300] = 210
        self.assertIsNone(self.fast.check(self.frame))

    def test_currency_blocks_skip_even_with_two_icons(self):
        # 极端混合画面里同时出现两个剧情图标与货币栏，仍需由模型确认场景。
        self.frame[30:67, 1026:1083] = 250
        self.fast._match_template.return_value = SimpleNamespace(box=(1026, 30, 57, 37))
        # 保留图标和旁边的数字余额两项证据；其他 OCR（移动/战斗等）一律未命中。
        self.fast._match_ocr.side_effect = lambda im, words, *args, **kwargs: (
            SimpleNamespace(text='105,847') if words[0].startswith('^[0-9]') else None
        )
        self.assertIsNone(self.fast.check(self.frame))

    def test_confirmation_and_victory_require_two_independent_texts(self):
        self.frame[418:446, 508:776] = 220
        self.frame[640:677, 1035:1198] = 220
        # 只有「确认」「离开」按钮时，不得点击购买确认框或离开正在进行的任务。
        def button_only(im, expected, roi, **kwargs):
            if '^确认$' in expected or '^离开$' in expected:
                return SimpleNamespace(box=(1070, 645, 96, 26))
            return None
        self.fast._match_ocr.side_effect = button_only
        self.assertIsNone(self.fast.check(self.frame))
        self.fast._match_ocr.side_effect = lambda im, words, roi, **kw: (
            SimpleNamespace(box=(850, 18, 124, 48)) if '^VICTORY$' in words else button_only(im, words, roi, **kw)
        )
        d = self.fast.check(self.frame)
        self.assertEqual((d.action, d.fast_path_rule), ('click', 'victory_leave'))
        self.assertAlmostEqual(d.x, 873.4)
        self.assertAlmostEqual(d.y, 913.9)

    def test_defeat_overrides_victory_and_auto(self):
        self.frame[640:677, 1035:1198] = 220
        def battle_text(im, words, roi, **kwargs):
            if 'DEFEAT' in words:
                self.assertLessEqual(kwargs['threshold'], 0.35)
                return SimpleNamespace(text='挑战失败', box=(460, 195, 96, 30))
            if '^VICTORY$' in words or '自动战斗中' in words:
                return SimpleNamespace(box=(876, 19, 92, 40))
            return None
        self.fast._match_ocr.side_effect = battle_text
        self.assertEqual(self.fast.check(self.frame).action, 'pause_for_human')

    def test_auto_battle_icon_requires_running_text(self):
        # 布阵时自动按钮本身并不代表战斗已经开始。
        self.fast._match_template.side_effect = lambda im, name, *args: (
            SimpleNamespace(box=(880, 25, 39, 34)) if name == 'UI_AutoBattle.png' else None
        )
        self.assertIsNone(self.fast.check(self.frame))
        self.fast._match_ocr.side_effect = lambda im, words, roi, **kwargs: (
            SimpleNamespace(text='自动战斗中') if '自动战斗中' in words and kwargs.get('only_rec') else None
        )
        d = self.fast.check(self.frame)
        self.assertEqual((d.action, d.fast_path_rule, d.wait_sec), ('wait', 'auto_battle', 2.5))

    def test_result_title_overrides_both_auto_battle_labels(self):
        self.frame[636:669, 1065:1236] = 220
        def battle_text(im, words, roi, **kwargs):
            if '^自动战斗中$' in words or '^结束自动战斗$' in words:
                return SimpleNamespace(text=words[0].strip('^$'))
            if 'DEFEAT' in words:
                return SimpleNamespace(text='DEFEAT')
            return None
        self.fast._match_ocr.side_effect = battle_text
        self.assertEqual(self.fast.check(self.frame).action, 'pause_for_human')

    def test_tracker_coordinates_require_aligned_title_and_objective(self):
        # 真实 OCR 可能先返回副标题。匹配几何位置并拒绝标题缺失、按钮、歧义行。
        heading = SimpleNamespace(text='0主线', box=(1005, 98, 55, 23), score=0.97)
        objective = SimpleNamespace(text='追赶不规则葛洛堤', box=(1005, 120, 132, 21), score=0.99)
        plus = SimpleNamespace(text='+', box=(1186, 102, 33, 37), score=0.71)
        text, center = _quest_tracker_from_lines([objective, plus, heading], 1280, 720)
        self.assertEqual(text, objective.text)
        self.assertEqual(center, (836.7, 181.2))
        # 亮色桥上实图的章节徽标被识别为「①」，目标仍须来自其下方的独立文字框。
        heading.text = '①主线'
        self.assertEqual(_quest_tracker_from_lines([heading, objective], 1280, 720)[1], center)
        self.assertIsNone(_quest_tracker_from_lines([objective, plus], 1280, 720)[1])
        wrong = SimpleNamespace(text='确认', box=objective.box, score=0.99)
        self.assertIsNone(_quest_tracker_from_lines([heading, wrong], 1280, 720)[1])
        wrong = SimpleNamespace(text='另一个任务', box=objective.box, score=0.99)
        self.assertIsNone(_quest_tracker_from_lines([heading, objective, wrong], 1280, 720)[1])

    def test_quest_title_ignores_currency_and_heading(self):
        for text in ('28,573,080 73,807', '+', '主线', '0主线', '主線任務'):
            self.assertFalse(_is_quest_title_line(text))
        for text in ('追赶不规则葛洛堤', '前往2号房间', 'Find key A1'):
            self.assertTrue(_is_quest_title_line(text))


class SavedFrameTests(unittest.TestCase):
    """可以用环境变量指定原始截图目录和历史 runs 目录，缺少可选数据时标记跳过。"""

    @classmethod
    def setUpClass(cls):
        try:
            from maa.controller import CustomController
        except ImportError as exc:
            raise unittest.SkipTest('实图回放需 MFABD2 自带的 MaaFramework') from exc
        cls.runs = Path(os.environ.get('BD2_REPLAY_RUNS_DIR', PROJECT_ROOT / 'runs'))
        cls.raw = os.environ.get('BD2_REPLAY_RAW_DIR')
        if not cls.raw and (cls.runs / 'regression_frames').is_dir():
            cls.raw = cls.runs / 'regression_frames'
        # 过场按钮裁图随仓库保存，即使历史运行目录已清理也能测试本次回归。

        class ReadOnlyController(CustomController):
            # 只在内存中运行 post_recognition，控制器从不访问真实游戏窗口。
            def connect(self):
                return True

            def request_uuid(self):
                return 'offline-bd2-test'

            def reject_input(self, *args):
                raise AssertionError('回放测试没有设备输入')

            screencap = start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = reject_input
            click_key = input_text = key_down = key_up = reject_input

        cls.controller = ReadOnlyController()
        cls.controller.post_connection().wait()
        cls.fast = LocalOCRFastPath(resolve_default_mfabd2_root())
        if not cls.fast.setup(cls.controller):
            raise AssertionError(cls.fast.init_error)

    def image(self, path):
        if not path.is_file():
            self.skipTest(f'未找到历史截图 {path.name}')
        with Image.open(path) as im:
            # 显式拷贝按行连续的 BGR 数组，和 PlayCover.capture 的 Maa 输入一致。
            return np.ascontiguousarray(np.asarray(im.convert('RGB'))[:, :, ::-1])

    def test_bridge_skip_and_read(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的 bridge_08.jpg')
        img = self.image(Path(self.raw) / 'bridge_08.jpg')
        d = self.fast.check(img)
        self.assertEqual(d.fast_path_rule, 'skip_icon')
        self.assertLess(abs(d.x - 824), 5)
        self.assertLess(abs(d.y - 62), 5)
        self.assertIsNone(self.fast.check(img, story_mode='read'))

    def test_mine_dialogue_skip_and_single_page(self):
        from config import ActionDecision
        from main import verify_hud_click

        # 第 327 步是静止的战斗剧情。即使无历史帧、无眼睛图标，第一次也应点中快进。
        frame = self.image(PROJECT_ROOT / 'tests/fixtures/mine_dialogue_327.jpg')
        skip = self.fast.check(frame)
        self.assertEqual(skip.fast_path_rule, 'skip_icon')
        self.assertTrue(1040 <= skip.x * 1.28 <= 1071 and 37 <= skip.y * 0.72 <= 59)
        hidden = frame.copy()
        hidden[20:78, 1020:1090] = 25
        for picture, mode in [(frame, 'read'), (hidden, 'skip')]:
            # 既测试本地识别入口，也测试模型误瞄右上后护栏能否改点台词。
            proposal = ActionDecision(scene='dialogue', action='click', x=825, y=65, thought='点快进')
            for advance in (self.fast.check(picture, mode),
                            verify_hud_click(proposal, self.fast, picture, None, mode, False)):
                self.assertEqual(advance.fast_path_rule, 'dialogue_advance')
                self.assertTrue(229 <= advance.x * 1.28 <= 467 and 615 <= advance.y * 0.72 <= 640)
        # 只剩一行、整屏被弹窗遮暗或正在读机关线索时，不能自动点掉文字。
        hidden[575:613, 180:900] = 25
        for picture in (hidden, frame // 2):
            self.assertIsNone(self.fast.dialogue_action(picture, 'skip'))
        self.assertIsNone(self.fast.check(frame, 'read', allow_dialogue=False))

    def test_quick_explore_buttons_and_reward(self):
        from main import verify_hud_click
        from config import ActionDecision

        for filename, rule, box in [('quick_explore_map.png', 'quick_explore', (1060, 153, 1172, 180)),
                                    ('hard_exploration.jpg', 'explore_auto', (1029, 649, 1120, 682)),
                                    ('quick_explore_reward.png', 'reward_dismiss', (1140, 561, 1170, 598))]:
            with self.subTest(rule=rule):
                frame = self.image(PROJECT_ROOT / 'tests/fixtures' / filename)
                result = self.fast.check(frame)
                self.assertEqual(result.fast_path_rule, rule)
                x, y = result.x * 1.28, result.y * 0.72
                self.assertTrue(box[0] <= x <= box[2] and box[1] <= y <= box[3])
                # 去掉文字或遮暗弹层，不能用旧坐标继续点。
                hidden = frame.copy()
                x0, y0, x1, y1 = (561, 632, 700, 661) if rule == 'reward_dismiss' else box
                hidden[y0-4:y1+4, x0-8:x1+8] = 45
                self.assertNotEqual(getattr(self.fast.check(hidden), 'fast_path_rule', None), rule)
                self.assertNotEqual(getattr(self.fast.check(frame // 2), 'fast_path_rule', None), rule)
                if rule == 'reward_dismiss':
                    continue
                # 阅读、手动开战、解谜均不能被探索快捷入口覆盖。
                for kwargs in [{'story_mode': 'read'}, {'allow_quick_explore': False}, {'allow_field_interaction': False}]:
                    self.assertNotEqual(getattr(self.fast.check(frame, **kwargs), 'fast_path_rule', None), rule)
                proposal = ActionDecision(source='local', scene='quest_map', action='click', x=825, y=65, thought='点击快速探索')
                self.assertEqual(verify_hud_click(proposal, self.fast, frame, None, 'skip', False).fast_path_rule, rule)
                self.assertEqual(verify_hud_click(proposal, self.fast, frame, None, 'skip', False, auto_battle=False).action, 'wait')

    def test_exploration_battle_uses_visible_label_and_power(self):
        from unittest.mock import patch
        # 取同一张 Maa 原图的三个区域，不含日志标题和准星。战力、页脚及战斗按钮均用真实 OCR。
        frame = self.image(PROJECT_ROOT / 'tests/fixtures/explore_battle.png')
        for picture, mode in [(frame, 'skip'), (frame[::2, ::2].copy(), 'read')]:
            action = self.fast.check(picture, story_mode=mode)
            self.assertEqual((action.fast_path_rule, action.action), ('explore_battle', 'click'))
            self.assertIn('30871 ≥ 推荐 17494', action.thought)
            self.assertTrue(1047 <= action.x * 1.28 <= 1094 and 648 <= action.y * 0.72 <= 679)
        self.assertEqual(self.fast.check(frame, allow_quick_explore=False).action, 'pause_for_human')
        # 遮住标题或降低战力时留下决定权；遮住按钮/页脚后不得按旧坐标开战。
        hidden = frame.copy()
        hidden[:70] = 0
        self.assertEqual(self.fast.check(hidden).action, 'pause_for_human')
        for x0, x1 in [(95, 339), (915, 1222)]:
            hidden = frame.copy()
            hidden[614:712, x0:x1] = 0
            self.assertNotEqual(getattr(self.fast.check(hidden), 'fast_path_rule', ''), 'explore_battle')
        for header, expected in [('当前战斗力17494|推荐战斗力30871', 'pause_for_human'),
                                 ('当前战斗力30871|推荐战斗力1/494', 'pause_for_human'),
                                 ('当前战斗力30871|推荐战斗力1|494', 'pause_for_human'),
                                 ('當前戰鬥力17,494｜推薦戰鬥力17,494', 'click')]:
            line = SimpleNamespace(text=header, box=[700, 25, 340, 30], score=0.99)
            with patch.object(self.fast, '_ocr_lines', return_value=[line]):
                self.assertEqual(self.fast._exploration_detail(frame, allow_exploration=True, auto_battle=True).action, expected)

    def test_reward_loop_intercepts_local_and_expert_clicks(self):
        from config import ActionDecision
        from main import verify_hud_click

        # 用旧程序的两个错误点测试整个派发前复核。连专家的中央点击也必须移到右下空白。
        for source in ('local', 'deepseek_expert'):
            for filename, text, wrong, rule in [
                ('quick_explore_reward.png', 'REWARD奖励弹窗，点击画面返回', (500, 450), 'reward_dismiss'),
                ('reward_item_detail.png', '钻石说明弹窗，点右上角X关闭', (785, 160), 'reward_detail_close'),
            ]:
                frame = self.image(PROJECT_ROOT / 'tests/fixtures' / filename)
                proposed = ActionDecision(scene='quest_map', source=source, action='click', thought=text, x=wrong[0], y=wrong[1])
                for action in (self.fast.check(frame), verify_hud_click(proposed, self.fast, frame, None, 'skip', False)):
                    self.assertEqual(action.fast_path_rule, rule)
                    if rule == 'reward_dismiss':
                        self.assertEqual((action.x, action.y), (900, 800))
                    else:
                        self.assertTrue(998 <= action.x * 1.28 <= 1015 and 178 <= action.y * 0.72 <= 198)

    def test_field_chest_before_quick_explore_and_lamp_rejection(self):
        from main import recent_field_chest

        # 使用同一张有快速探索入口的地图，逐一替换真实箱体或挂灯图块。
        base = self.image(PROJECT_ROOT / 'tests/fixtures/quick_explore_map.png')
        strip = self.image(PROJECT_ROOT / 'tests/fixtures/field_chest_replay.jpg')
        for i, (x, y) in enumerate([(525, 94), (350, 365), (535, 257), (525, 94)]):
            frame = base.copy()
            frame[y:y+142, x:x+200] = strip[142*i:142*(i+1)]
            if i < 2:
                approach = self.fast.check(frame)
                self.assertEqual(approach.fast_path_rule, 'field_chest_approach')
                self.assertTrue(x <= approach.x * 1.28 <= x+200 and y <= approach.y * 0.72 <= y+142)
                self.assertNotEqual(getattr(self.fast.check(frame, allow_field_interaction=False), 'fast_path_rule', None),
                                    'field_chest_approach')
            elif i == 2:
                # 靠近后让角色走完一步；无手掌只短等一次。用独立实机手掌图块验证开箱派发。
                self.assertEqual(self.fast.check(frame, recent_chest='field_chest_approach').fast_path_rule, 'field_chest_wait')
                self.assertEqual(self.fast.check(frame, recent_chest='field_chest_wait').fast_path_rule, 'quick_explore')
                frame[500:642, 772:972] = strip[568:710]
                opened = self.fast.check(frame, recent_chest='field_chest_wait')
                self.assertEqual((opened.fast_path_rule, opened.x, opened.y), ('field_chest_open', 682.4, 784.7))
                self.assertEqual(self.fast.check(frame, recent_chest='field_chest_open').fast_path_rule, 'quick_explore')
            else:
                # 032 的同位置是挂灯；即使刚走向宝箱也不能认作箱体。
                self.assertEqual(self.fast.check(frame, recent_chest='field_chest_approach').fast_path_rule, 'quick_explore')
        event = {'scene': 'quest_map', 'fast_path_rule': 'field_chest_approach'}
        self.assertEqual(recent_field_chest([event, {'scene': 'quest_map'}]), event['fast_path_rule'])
        self.assertFalse(recent_field_chest([event, {'scene': 'battle_result'}]))

    def test_cinematic_skip_bright_and_dark_frames(self):
        from config import ActionDecision
        from main import verify_hud_click

        strip = self.image(PROJECT_ROOT / 'tests/fixtures/cinematic_skip_411_414.png')
        proposal = ActionDecision(scene='dialogue', action='click', x=845, y=50,
                                  thought='点击右上跳过', confidence=0.95)
        prev = None
        for i in range(4):
            with self.subTest(step=411+i):
                # 按实机原坐标放回第 411–414 步的图标及其周边，片中镜头明暗交替。
                frame = np.full((720, 1280, 3), (42, 185)[i % 2], dtype=np.uint8)
                frame[18:82, 1008:1104] = strip[64*i:64*(i+1)]
                click = self.fast.check(frame, recent_story=True)
                self.assertEqual((click.action, click.fast_path_rule), ('click', 'cinematic_skip'))
                self.assertTrue(1041 <= click.x*1.28 <= 1071 and 38 <= click.y*0.72 <= 58)
                self.assertIsNone(self.fast.check(frame, 'read', recent_story=True))
                self.assertIsNone(self.fast.check(frame))
                rerouted = verify_hud_click(proposal, self.fast, frame, None, 'skip', False, prev)
                self.assertEqual(rerouted.action, 'wait' if prev is None else 'click')
                for mode, puzzle in [('read', False), ('skip', True)]:
                    self.assertEqual(verify_hud_click(proposal, self.fast, frame, None, mode, puzzle, prev).action, 'wait')
                prev = Image.fromarray(frame[:, :, ::-1])
                self.assertIsNone(self.fast.confirm_movie_skip(frame, prev))
        # 破坏竖线、减暗图标、或叠加实际地图余额栏，均不得允许剧情点击。
        broken = frame.copy()
        broken[33:64, 1065:1074] = 20
        for invalid in (broken, frame // 2, np.full_like(frame, 255)):
            self.assertIsNone(self.fast.confirm_movie_skip(invalid, recent_story=True))

    def test_cinematic_skip_rejects_field_balance(self):
        if not self.raw:
            self.skipTest('需要真实地图余额栏截图')
        field = self.image(Path(self.raw) / 'tracker_map_speech.jpg')
        strip = self.image(PROJECT_ROOT / 'tests/fixtures/cinematic_skip_411_414.png')
        field[18:82, 1008:1104] = strip[:64]
        self.assertIsNone(self.fast.confirm_movie_skip(field, recent_story=True))

    def test_skip_on_bright_pillars_and_reflecting_water(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的两次暂停实图')
        for name in ('skip_bright_pillars.jpg', 'skip_bright_water.png'):
            with self.subTest(name=name):
                frame = self.image(Path(self.raw) / name)
                decision = self.fast.check(frame)
                self.assertIsNotNone(decision)
                self.assertEqual((decision.fast_path_rule, decision.action), ('skip_icon', 'click'))
                self.assertTrue(1040 <= decision.x * 1.28 <= 1072)
                self.assertTrue(38 <= decision.y * 0.72 <= 58)
                self.assertIsNone(self.fast.check(frame, story_mode='read'))

    def test_water_toolbar_still_requires_both_glyphs_and_no_currency_balance(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的水面剧情与地图实图')
        water = self.image(Path(self.raw) / 'skip_bright_water.png')
        field = self.image(Path(self.raw) / 'tracker_map_speech.jpg')
        # 单独移除眼睛、箭头，或叠入地图真实余额栏；真实地图、变暗的弹窗底图也须拒绝。
        for x0, x1 in [(837, 888), (1024, 1085), (350, 822)]:
            with self.subTest(region=(x0, x1)):
                frame = water.copy()
                frame[8:78, x0:x1] = field[8:78, x0:x1]
                self.assertIsNone(self.fast.confirm_story_skip(frame))
        self.assertIsNone(self.fast.confirm_story_skip(field))
        self.assertIsNone(self.fast.confirm_story_skip(water // 2))

    def test_visible_interaction_hand_and_empty_slot(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的桥梁实图')
        # 正例是可交互的白手形，负例包括普通地图空槽、暗地牢和剧情工具栏。
        img = self.image(Path(self.raw) / 'bridge_07.jpg')
        self.assertEqual(self.fast.detect_interaction_hand(img), (682.4, 784.7))
        # 在高分辨率原始画面上也应返回同一归一化坐标。
        larger = np.asarray(Image.fromarray(img).resize((1920, 1080), Image.Resampling.BILINEAR))
        self.assertEqual(self.fast.detect_interaction_hand(larger), (682.4, 784.7))
        # 模态遮罩下形状仍可能相似，但颜色太暗，不能作为可点击的证据。
        self.assertIsNone(self.fast.detect_interaction_hand(img // 3))
        for filename in ('bridge_01.jpg', 'puzzle_now_01.jpg', 'bridge_08.jpg'):
            with self.subTest(filename=filename):
                frame = self.image(Path(self.raw) / filename)
                self.assertIsNone(self.fast.detect_interaction_hand(frame))

    def test_map_and_dark_puzzle(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的地图和地牢截图')
        for name in ('bridge_01.jpg', 'puzzle_now_01.jpg'):
            with self.subTest(name=name):
                self.assertIsNone(self.fast.check(self.image(Path(self.raw) / name)))

    def test_battle_round_ocr_reads_only_the_visible_battle_button(self):
        from config import ActionDecision

        # 三块均取自当次实机：同一处的 TURN.1、TURN.3、以及使用中文的胜利按钮。
        strip = self.image(PROJECT_ROOT / 'tests/fixtures/battle_turn_and_leave.png')
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        proposal = ActionDecision(scene='battle_prep', action='click', x=879, y=920, thought='TURN.99')
        for i, turn in enumerate((1, 3, None)):
            with self.subTest(turn=turn):
                frame[615:676, 1020:1217] = strip[61*i:61*(i+1)]
                self.assertEqual(self.fast.battle_button_turn(frame, proposal), turn)
        frame[615:676, 1020:1217] = strip[:61]
        proposal.x = 480
        self.assertIsNone(self.fast.battle_button_turn(frame, proposal))

    def test_decorated_victory_clicks_inside_visible_leave_button(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的胜利结算截图')
        for name in ('victory_missed_leave.jpg', 'victory_leave.png'):
            with self.subTest(name=name):
                # 包含原误点准星的第 830 步，以及另一场战斗的原始无标注画面。
                img = self.image(Path(self.raw) / name)
                d = self.fast.check(img)
                self.assertIsNotNone(d)
                self.assertEqual((d.source, d.fast_path_rule, d.action), ('fast_path', 'victory_leave', 'click'))
                # 与游戏的 1280×720 像素坐标对照，落点必须位于「离开」文字内。
                self.assertTrue(1104 <= d.x * 1280 / 1000 <= 1148)
                self.assertTrue(650 <= d.y * 720 / 1000 <= 675)

    def test_victory_frame_requires_both_title_and_leave_label(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的胜利结算截图')
        img = self.image(Path(self.raw) / 'victory_leave.png')
        for label, (x1, y1, x2, y2) in [('标题', (815, 5, 1095, 113)), ('按钮文字', (1098, 648, 1152, 678))]:
            with self.subTest(hidden=label):
                # 单独遮住一项证据，保留白色按钮底及另一项证据，不能触发离开。
                masked = img.copy()
                masked[y1:y2, x1:x2] = 210
                decision = self.fast.check(masked)
                self.assertNotEqual(getattr(decision, 'fast_path_rule', None), 'victory_leave')

    def test_auto_movement_frame(self):
        img = self.image(self.runs / '20261209_205516' / 'step_002.jpg')
        d = self.fast.check(img)
        self.assertEqual((d.fast_path_rule, d.wait_sec), ('auto_moving', 1.2))

    def test_quest_interaction_after_arrival(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的悠丝缇亚互动实图')
        img = self.image(Path(self.raw) / 'quest_interact_justia.jpg')
        # 旧准星落在完成寻路的提示上；真正亮起的互动气泡在右下方。
        decision = self.fast.check(img)
        self.assertEqual(decision.fast_path_rule, 'quest_interact')
        self.assertIn('悠丝缇亚', decision.thought)
        self.assertTrue(860 <= decision.x * 1.28 <= 885 and 554 <= decision.y * 0.72 <= 576)
        self.assertIsNone(self.fast.check(img, allow_field_interaction=False))
        for x1, y1, x2, y2 in [(846, 545, 900, 587), (595, 222, 627, 257), (978, 90, 1218, 146)]:
            # 分别遮去感叹号、金标或主线任务栏，单凭人物旁的文字不得点击。
            hidden = img.copy()
            hidden[y1:y2, x1:x2] = 70
            self.assertNotEqual(getattr(self.fast.check(hidden), 'fast_path_rule', None), 'quest_interact')

    def test_replay_map_speech_and_high_tracker_aim(self):
        if not self.raw:
            self.skipTest('需要 BD2_REPLAY_RAW_DIR 中的任务栏实图')
        from config import ActionDecision
        from main import verify_hud_click
        # 第342步的地图旁白与真正的剧情工具栏共用右上角，同一候选点必须有不同结果。
        skip = ActionDecision(scene='dialogue', action='click', x=825, y=65, thought='点SKIP跳过')
        for filename, expected in [('tracker_map_speech.jpg', 'wait'), ('bridge_08.jpg', 'click')]:
            frame = self.image(Path(self.raw) / filename)
            self.assertEqual(verify_hud_click(skip, self.fast, frame, None, 'skip', False).action, expected)
        frame = self.image(Path(self.raw) / 'tracker_high_aim.jpg')
        proposal = ActionDecision(scene='quest_map', action='click', x=870, y=130, thought='点主线文字条寻路')
        result = verify_hud_click(proposal, self.fast, frame, None, 'skip', False)
        self.assertEqual(result.action, 'click')
        # 第346步的「收集甜蜜材料」文字位于 x=1006..1106，y=119..143 像素。
        self.assertTrue(1006 <= result.x * 1280 / 1000 <= 1106)
        self.assertTrue(119 <= result.y * 720 / 1000 <= 143)

    def test_short_battle_confirmation(self):
        # 此帧的旧准星落在底部空白处，确认按钮和标题均未被遮挡。
        img = self.image(self.runs / '20261209_213453' / 'step_400.jpg')
        d = self.fast.check(img)
        self.assertEqual(d.fast_path_rule, 'skip_confirm')
        self.assertLess(abs(d.x - 552), 5)
        self.assertLess(abs(d.y - 600), 5)
        self.assertIsNone(self.fast.check(img, story_mode='read'))
