"""回放布伦城酒馆南侧路口，验证头像边缘和折返时的选路。"""

import os
from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from map_landmarks import landmarks
from map_path import _road_grids, cell, plan_walk
from map_tour import itinerary


class BrunTownPathTests(unittest.TestCase):
    def test_outer_avatar_ring_reuses_only_known_road(self):
        # 外沿在第 5 格，超出原先 14px 的补路范围。明确的墙、未见过的墙都不能通行。
        img = np.zeros((720, 1280, 3), np.uint8)
        img[315:345, 270:552] = [181, 193, 202]
        img[330:333, 420:423] = 0
        player = [406 / 1.28, 331 / .72]
        x, y = cell(player)
        cache = {}
        _road_grids(img, [310 / 1.28, 331 / .72], [], [], [], cache)
        img[330:333, 390:393] = 0
        _, inside = _road_grids(img, player, [], [], [], cache)
        self.assertTrue(inside[y, x-5])
        self.assertFalse(inside[y, x+5])
        _, uncached = _road_grids(img, player, [], [], [], {})
        self.assertFalse(uncached[y, x-5])
        # 禁行出口优先于缓存的可通行路面。
        blocked, _ = _road_grids(img, player, [], [[391 / 1.28, 331 / .72]], [], cache)
        self.assertFalse(blocked[y, x-5])

    def test_chest_route_takes_northwest_lane_after_reversal(self):
        # 实机旧记录在 47、50、53 帧分别向东、南、东来回徘徊。
        # 逐次用上一条真实指令和实测位置复现，不能用新方案假设角色已经走到。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", Path(__file__).resolve().parents[1] / "runs"))
        cache, track = {}, []
        gate, chest = [407.8, 529.2], [244.0, 429.5]
        stop = {"kind": "chest", "point": [244.9, 431.2]}
        frames = [(35, None), (38, [293, 677.8]), (41, [293, 448.8]),
                  (44, [414.4, 720.8]), (47, [407, 365.3]), (50, [707, 512.2]),
                  (53, [393, 720.8]), (56, [707, 530.6])]
        for step, heading in frames:
            path = root / f"hunt_replay/153734/step_{step:03d}.jpg"
            if not path.is_file():
                self.skipTest("缺少布伦城路口回放")
            with Image.open(path) as frame:
                img = np.asarray(frame.convert("RGB"))[:, :, ::-1]
            player = landmarks(img)["player"]
            stops = itinerary(img, {"player": player, "gates": [gate]},
                              {"track": track, "itinerary": [stop]}, [chest], [], road_cache=cache)
            self.assertEqual(stops, [stop])
            plan = plan_walk(img, player, [], [], track, "", True, guided=True, stop=stops[0],
                             last_heading=heading, chest_views=[chest], lit_gates=[gate], road_cache=cache)
            if step >= 38:
                with self.subTest(step=step):
                    self.assertTrue(plan["chest_view"])
                    self.assertLess(plan["segment"][0], 0)
                    self.assertLess(plan["segment"][1], 0)
            track.append(player)
