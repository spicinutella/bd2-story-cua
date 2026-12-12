"""离线检查整区寻宝路线。只使用道路格和可选本地截图，不连接游戏。"""
import os
from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from map_itinerary import order_stops
from map_path import cell, floor_grid, reachable


class ItineraryTests(unittest.TestCase):
    def test_chests_consider_whole_route_instead_of_greedy_reversal(self):
        # 若先走到最近的 11，再去 16 和 5，要走 18 格。先走左端只用 15 格。
        road = np.ones((1, 20), bool)
        boxes = [(11, 0), (16, 0), (5, 0)]
        route = order_stops(road, (9, 0), boxes, [])
        self.assertEqual(route, [("chest", (x, 0)) for x in (5, 11, 16)])
        self.assertEqual(route, order_stops(road, (9, 0), reversed(boxes), []))

    def test_only_pass_through_gates_come_before_chests(self):
        # 同一条主路上按经过顺序点阵，垂直支路尽头的阵延后。
        grid = np.zeros((15, 31), bool)
        grid[1, :] = grid[1:, 5] = True
        gates = [(5, 14), (17, 1), (9, 1), (4, 1)]
        result = order_stops(grid, (1, 1), [(26, 1), (12, 1)], gates)
        self.assertEqual(result, [("gate", (4, 1)), ("gate", (9, 1)), ("chest", (12, 1)),
                                  ("gate", (17, 1)), ("chest", (26, 1)), ("gate", (5, 14))])

    def test_short_extension_avoids_returning_to_last_branch(self):
        # 刚到箱子旁走几格可到传送阵，另一只箱子却在很远的另一端。
        road = np.ones((1, 122), bool)
        result = order_stops(road, (95, 0), [(4, 0), (103, 0)], [(115, 0)])
        self.assertEqual(result, [("chest", (103, 0)), ("gate", (115, 0)), ("chest", (4, 0))])

    def test_parallel_corridors_and_changed_connections(self):
        # 跨墙直线距离虽短，沿路必须先绕到最右端。断开连接后另一侧不能重新吸附。
        grid = np.zeros((7, 21), bool)
        grid[1, 1:20] = grid[4, 1:20] = grid[1:5, 19] = True
        boxes = [(1, 4), (13, 1)]
        self.assertEqual(order_stops(grid, (1, 1), boxes, []),
                         [("chest", (13, 1)), ("chest", (1, 4))])
        grid[2, 19] = False
        self.assertEqual(order_stops(grid, (1, 1), boxes, [(6, 4)]), [("chest", (13, 1))])
        self.assertFalse(order_stops(np.eye(3, dtype=bool), (0, 0), [(1, 1)], [(2, 2)]))

    def test_snap_radius_duplicates_and_two_kinds_at_one_cell(self):
        grid = np.zeros((12, 26), bool)
        grid[5, :] = True
        before = grid.copy()
        boxes = [[10, 1], [10, 5], [10, 6], [17, 10]]
        result = order_stops(grid, (1, 5), boxes, [(10, 5), (10, 5), (18, 8)])
        self.assertEqual(result, [("chest", (10, 5)), ("gate", (10, 5)), ("gate", (18, 5))])
        np.testing.assert_array_equal(grid, before)
        self.assertEqual(boxes[0], [10, 1])

    def test_start_and_empty_or_invalid_routes(self):
        road = np.ones((1, 8), bool)
        self.assertEqual(order_stops(road, (0, 0), [], []), [])
        self.assertEqual(order_stops(road, (-1, 0), [(0, 0)], []), [])
        self.assertEqual(order_stops(road, (0, 0), [], [(6, 0), (0, 0), (3, 0)]),
                         [("gate", (x, 0)) for x in (0, 3, 6)])
        # 若脚下就是待核对的传送阵，不必先去远处找箱再折返。
        self.assertEqual(order_stops(road, (0, 0), [(6, 0)], [(0, 0)]),
                         [("gate", (0, 0)), ("chest", (6, 0))])

    def test_long_route_preserves_all_stops_without_recursive_walk(self):
        # 走廊长于 Python 默认递归深度，含同格的箱和阵、顺路阵以及末端阵。
        grid = np.ones((1, 2200), bool)
        boxes = [(x, 0) for x in range(0, 2100, 9)]
        gates = [(6, 0), (18, 0), (2190, 0)]
        route = order_stops(grid, (0, 0), boxes[::-1], gates)
        expected = [("chest", p) for p in boxes] + [("gate", p) for p in gates]
        self.assertEqual(route, sorted(expected, key=lambda stop: stop[1]))

    def test_forest_from_saved_map(self):
        # 使用实测的攻略标记和灰阵，验证南箱后经过近邻阵，再前往中段与北端。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        path = root / "hunt_replay/step_071.jpg"
        if not path.is_file():
            self.skipTest("无可选的卢戈森林实机回放")
        with Image.open(path) as image:
            frame = np.asarray(image.convert("RGB"))[:, :, ::-1]
        start = [343.8, 713.9]
        gate = [393.0, 690.3]
        grid = floor_grid(frame, start, [gate], [])
        north, middle, south = map(cell, ([256.1, 287.1], [299.1, 435.6], [365.2, 712.2]))
        route = order_stops(grid, cell(start), [north, middle, south], [cell(gate)])
        self.assertEqual(route, [("chest", south), ("gate", cell(gate)), ("chest", middle), ("chest", north)])
        _, distances = reachable(grid, cell(start))
        self.assertTrue(all(p in distances for _, p in route))
