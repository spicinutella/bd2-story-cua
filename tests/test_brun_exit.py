"""布伦城下水道入口的逐帧离线回放。不启动游戏或派发输入。"""

import os
from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from brun_exit import BRUN_EXIT_POINTS, _road_patterns, brun_exit_step


class BrunExitTests(unittest.TestCase):
    def test_bad_frame_and_unrelated_scene_never_walk(self):
        for image in (None, np.zeros((720, 1279, 3), np.uint8),
                      np.zeros((720, 1280, 3), np.float32), np.full((720, 1280, 3), 220, np.uint8)):
            self.assertIsNone(brun_exit_step(image))

    def test_landmark_road_and_destination_all_required_at_gate(self):
        # 仅有匹配路网和按钮不够，阵心须有蓝绿光，远处石板还须露出。
        img = np.full((720, 1280, 3), 42, np.uint8)
        img[632:676, 534:572] = 225
        img[265:285, 311:331] = 225
        img[92:275, 119:302][_road_patterns()[0][0]] = 172
        self.assertIsNone(brun_exit_step(img))
        img[385:415, 540:700] = [208, 201, 100]
        self.assertIsNone(brun_exit_step(img))
        img[271:305, 1154:1192] = [220, 235, 246]
        self.assertEqual(brun_exit_step(img), [918.0, 401.4])
        img[92:275, 119:302] = 64
        self.assertIsNone(brun_exit_step(img))

    def frame(self, name):
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        path = root / "hunt_replay" / "tavern" / (name + ".png")
        if not path.is_file():
            self.skipTest(f"缺少本地回放 {path.name}")
        with Image.open(path) as im:
            return np.ascontiguousarray(np.asarray(im.convert("RGB"))[:, :, ::-1])

    def test_replay_exact_lane_and_door_targets(self):
        # 任意顺序读取画面都只依据本帧，不得用计步器盲推下一次点击。
        scenes = (("lane3", 1175, 289), ("lane4", 949, 234), ("lane5", 741, 122),
                  ("sewer_door", 910, 276), ("inside_door", 709, 299))
        for index, (name, x, y) in reversed(list(enumerate(scenes))):
            with self.subTest(scene=name):
                img = self.frame(name)
                expected = [round(x / 1.28, 1), round(y / .72, 1)]
                self.assertEqual(brun_exit_step(img), expected)
                self.assertEqual(tuple(expected), BRUN_EXIT_POINTS[index])
                self.assertIsNone(brun_exit_step(img // 2))
                # 隐去小地图后，即使场景金标完整也不能继续移动。
                img[92:275, 119:302] = 40
                self.assertIsNone(brun_exit_step(img))

    def test_replay_missing_landmark_and_other_locations(self):
        for name in ("chest", "sewer1", "gate_map", "shelf3", "ch4hud"):
            self.assertIsNone(brun_exit_step(self.frame(name)), name)
        for name, x, y in (("lane4", 250, 119), ("lane5", 233, 136),
                           ("sewer_door", 910, 276), ("inside_door", 649, 291)):
            img = self.frame(name)
            img[y-12:y+12, x-12:x+12] = 35
            self.assertIsNone(brun_exit_step(img), name)
