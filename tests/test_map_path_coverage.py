"""道路规划回归。本模块只读取地图图像，用投影模拟位移，不初始化游戏或控制器。"""
import json
import math
import os
from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from map_path import cell, floor_grid, plan_walk, reachable


RUNS = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))


def pos(x, y):
    """地图原图像素换成坐标，避免混用场景点击坐标与地图位置。"""
    return [x/1.28, y/.72]


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((720, 1280, 3), np.uint8)
        self.frame[275:375, 270:564] = [181, 193, 202]
        self.player = pos(400, 325)

    def test_last_displacement_calibrates_off_grid_final_approach(self):
        # 上一步场景右移 210 像素，地图位移 15 像素。本次只需向右 8 像素、向北 3 像素。
        gate = pos(408, 322)
        result = plan_walk(self.frame, self.player, [gate], [], [pos(385, 325)], "", False,
                           last_heading=pos(850, 353))
        self.assertEqual(result["target_gate"], gate)
        self.assertAlmostEqual(result["heading"][0]*1.28, 640+8*14, delta=.1)
        self.assertAlmostEqual(result["heading"][1]*.72, 353-3*7, delta=.1)
        near = plan_walk(self.frame, pos(406, 322), [gate], [], [], "", False)
        self.assertEqual(near, {"near_gate": True, "target_gate": gate})

    def test_stall_detours_then_stops_and_reversal_avoids_just_visited_point(self):
        gate = pos(540, 325)
        for track, heading in (([self.player, self.player], pos(840, 353)),
                               ([self.player, pos(416, 325)], pos(440, 353))):
            result = plan_walk(self.frame, self.player, [gate], [], track, "", True, last_heading=heading)
            self.assertEqual(result["target_gate"], gate)
            self.assertGreater(abs(result["heading"][1]*.72-353), 35)
        self.assertIsNone(plan_walk(self.frame, self.player, [gate], [], [self.player]*6, "", True,
                                    last_heading=pos(840, 353)))

    def test_visited_parallel_lane_does_not_mark_unvisited_lane_across_wall(self):
        # 两条平行道路相距 21 像素，只有东侧相通，不能隔墙记作已搜索。
        frame = np.zeros_like(self.frame)
        frame[300:312, 291:522] = frame[321:333, 291:522] = [181, 193, 202]
        frame[300:333, 510:522] = [181, 193, 202]
        start = pos(351, 306)
        track = [pos(x, 306) for x in range(294, 518, 9)]
        result = plan_walk(frame, start, [], [], track, "西南", True)
        self.assertGreater(result["heading"][0], 500)
        self.assertNotIn("target_gate", result)
        self.assertFalse(result["toward_gate"])

    def test_unreachable_gate_and_exit_are_not_shortcuts(self):
        gate = pos(525, 325)
        self.frame[:, 445:473] = 0
        self.assertIsNone(plan_walk(self.frame, self.player, [gate], [], [], "", False))
        self.frame[319:331, 445:473] = [181, 193, 202]
        self.assertIsNone(plan_walk(self.frame, self.player, [gate], [pos(459, 325)], [], "", False))


class SavedRoadTests(unittest.TestCase):
    def image(self, path):
        if not path.is_file():
            self.skipTest(f"无本地回放 {path.name}")
        with Image.open(path) as picture:
            return np.ascontiguousarray(np.asarray(picture.convert("RGB"))[:, :, ::-1])

    def simulate(self, frame, start, gates, exits, ratio, limit):
        # 固定截图仅用于测算最短路与点击投影。游戏里的碰撞、拾取与开阵不在此处模拟。
        track, last = [], None
        for _ in range(limit):
            result = plan_walk(frame, start, gates, exits, track, "西北", not gates, last_heading=last)
            self.assertIsNotNone(result)
            if result.get("near_gate"):
                return track, result
            last = result["heading"]
            self.assertTrue(270 <= last[0] <= 716 and 245 <= last[1] <= 725)
            track.append(start)
            start = [start[0]+(last[0]-500)/ratio, start[1]+2*(last[1]-353/.72)/ratio]
        return track, result

    def test_slum_both_gray_gates_connected_and_closest_reachable(self):
        folder = RUNS / "20261212_112428"
        frame = self.image(folder / "step_002.jpg")
        if not (folder / "collection.json").is_file():
            self.skipTest("缺少贫民区走位回放")
        row = json.loads((folder / "collection.json").read_text(encoding="utf-8"))["areas"][0]
        gates, start = row["dim_gates"], row["track"][0]
        exits = [pos(252, 498), pos(570, 192)]
        grid = floor_grid(frame, start, gates, exits)
        _, dist = reachable(grid, cell(start))
        self.assertEqual(len(gates), 2)
        self.assertTrue(all(cell(g) in dist for g in gates))
        track, result = self.simulate(frame, start, gates, exits, 17.5, 16)
        self.assertEqual(result, {"near_gate": True, "target_gate": min(gates)})
        self.assertEqual(len(set(map(cell, track))), len(track))

    def test_tower_6f_search_reaches_northwest_corridor(self):
        frame = self.image(RUNS / "goal_observation/110817475135.png")
        track, _ = self.simulate(frame, pos(534, 358), [], [pos(398, 307), pos(487, 276)], 6, 12)
        self.assertLess(min(math.dist(cell(p), cell(pos(349, 236))) for p in track), 9)
