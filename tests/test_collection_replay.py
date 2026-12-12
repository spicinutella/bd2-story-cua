"""用可选的本地原图回放地图收集。识别控制器拒绝设备输入，执行器只记录 Mock 调用。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from config import CUAConfig
from main import execute_action
from map_collection import GUIDE, MapCollector, Route, inspect_frame


# 图片留在运行目录，其他机器可通过环境变量指向同一批本地原图。
FRAMES = Path(os.environ.get("BD2_COLLECTION_REPLAY_DIR",
                             Path(__file__).resolve().parents[1] / "runs" / "goal_observation"))
SIX = "施塔因之塔第6层"
SEVEN = "施塔因之塔第7层"
THIRTEEN = "施塔因之塔第13层"


@unittest.skipUnless(FRAMES.is_dir(), "缺少可选的实机地图收集回放目录")
class CollectionReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # ReadOnlyController 仅提供离线 Maa 识别所需的对象，截图与触控接口均抛错。
        if __package__:
            from .test_fast_path_optimization import SavedFrameTests
        else:
            from test_fast_path_optimization import SavedFrameTests
        SavedFrameTests.setUpClass()
        cls.reader = SavedFrameTests()
        cls.fast = cls.reader.fast

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.controller = Mock(spec=["click_norm", "capture"])
        self.controller.click_norm.side_effect = lambda x, y: (round(x*1.28), round(y*.72))
        # 本地识别后的复核只返回场景名，不提供目标坐标或手掌信息，不请求任何模型。
        self.client = Mock(spec=["inspect_map"])
        self.client.inspect_map.return_value = {"scene": "field", "confidence": 1.0}

    def start(self, chapter=None, chests=True):
        # 临时目录隔离本机任务历史和持久化报告。保留状态推进，全部动作仅传给 Mock。
        root = Path(self.tmp.name)
        config = CUAConfig(mfabd2_root=root, dry_run=False, enable_field_chests=chests)
        self.collector = MapCollector(config, "chapter" if chapter else "current", root, chapter)
        return self.collector.route

    def frame(self, stamp):
        path = FRAMES / f"{stamp}.png"
        if not path.is_file():
            self.skipTest(f"缺少回放截图 {path.name}")
        bgr = self.reader.image(path)
        pil = Image.fromarray(bgr[:, :, ::-1])
        return pil, bgr, pil.size

    def step(self, stamp, expected=None):
        self.controller.capture.return_value = self.frame(stamp)
        pil, frame, _ = self.controller.capture()
        decision = self.collector.decide(self.fast, self.client, pil, frame, recapture=self.controller.capture)
        if expected:
            self.assertEqual(decision.fast_path_rule, expected, decision.thought)
        clicks = self.controller.click_norm.call_count
        if decision.action in ("wait", "click"):
            with patch("main.time.sleep"), patch("builtins.print"):
                execute_action(self.controller, decision, dry_run=False, step_interval=0)
        self.assertEqual(self.controller.click_norm.call_count, clicks + int(decision.action == "click"))
        return decision

    def test_cave_spawn_label_does_not_block_the_second_step(self):
        # 两帧必须共用路线缓存。单独读取第二帧时无法发现地名被当成墙体的错误。
        root = Path(os.environ.get("BD2_REPLAY_RUNS_DIR", FRAMES.parent))
        route = Route("all", True, json.loads(GUIDE.read_text())["packs"], {}, hunt_chests=True)
        route.pack = route.wanted = 7
        route.atlas_mode = route.opened_map = True
        route.physical = "洞穴神殿"
        route.pending_areas.add(route.physical)
        row = route.record(route.physical)
        row["chests"] = [0, 3]
        for stem in ("spawn", "departed"):
            path = root / f"hunt_replay/tavern/cave_raw_{stem}.png"
            if not path.is_file():
                self.skipTest("无可选的洞穴神殿入口回放")
            route.phase = "verify"
            frame = self.reader.image(path)
            obs = inspect_frame(self.fast, self.client, Image.fromarray(frame[:, :, ::-1]), frame, route)
            self.assertTrue(obs.get("plan"), stem)
            self.assertLess(max(obs["plan"]["heading"]), 500)
            route.next(obs)
            self.assertEqual(route.phase, "survey_walk")
        self.assertTrue(any(stop["kind"] == "chest" for stop in row["itinerary"]))

    def test_6f_edge_chest_only_credited_after_same_map_counter(self):
        route = self.start()
        self.step("110804193571", "collect_minimap")
        self.step("110817475135", "collect_back")
        row = route.record(SIX)
        self.assertEqual(row["chests"], [0, 1])
        # 两次截图间省略独立走位，直接回放宝箱首次进入屏幕的帧。
        chest = self.step("110933024466", "collect_edge_chest")
        self.assertTrue(9 <= chest.x <= 15 and 510 <= chest.y <= 550)
        self.client.inspect_map.assert_not_called()
        self.step("110946578843", "collect_minimap")
        self.assertEqual(row["count_increases"], 0)
        self.step("110955162267")
        report = json.loads(self.collector.path.read_text(encoding="utf-8"))
        saved = next(a for a in report["areas"] if a["area"] == SIX)
        self.assertEqual((saved["chests"], saved["count_increases"]), ([1, 1], 1))
        self.assertEqual(saved["unconfirmed_interactions"], 0)

    def test_6f_swords_and_immediate_free_move_to_7f(self):
        route = self.start(chapter=6, chests=False)
        # 从打开的预览开始，重查楼层。关闭宝箱以单独验证跨区流程。
        self.step("110817475135", "collect_back")
        self.step("110804193571", "collect_minimap")
        route.record("施塔因之塔第5层")["checked"] = True
        crossing = self.step("110817475135", "collect_gate")
        self.assertEqual((route.physical, route.destination, route.phase), (SIX, SEVEN, "cross"))
        self.assertTrue(abs(crossing.x-311) < 4 and abs(crossing.y-426) < 4)
        self.step("111015077952", "collect_travel")
        self.assertFalse(route.requested_travel)
        self.step("111050804681", "auto_moving")
        self.assertEqual(route.physical, SIX)
        self.step("111100087809", "collection_wait")
        self.step("111110206007", "collect_minimap")
        self.assertFalse(route.record(SEVEN)["visited"])
        self.step("111112091053")
        self.assertEqual(route.physical, SEVEN)
        self.assertTrue(route.record(SEVEN)["visited"])
        self.client.inspect_map.assert_not_called()

    def test_13f_dim_gate_and_12f_exit_do_not_prove_arrival(self):
        route = self.start(chapter=6)
        # 灰阵与出口来自同一幅实机预览图。只验证识别，不把预览当作到达。
        route.pack, route.phase, route.opened_map = 6, "audit", True
        pil, bgr, _ = self.frame("111147059052")
        obs = inspect_frame(self.fast, self.client, pil, bgr, route)
        self.assertEqual((obs["area"], obs["chest_count"]), (THIRTEEN, [0, 1]))
        self.assertEqual(len(obs["dim_gates"]), 1)
        x, y = obs["dim_gates"][0]
        self.assertTrue(abs(x-248) < 4 and abs(y-468) < 4)
        x, y = obs["exits"]["施塔因之塔第12层"]
        self.assertTrue(abs(x-333) < 4 and abs(y-464) < 4)
        route.phase, route.physical = "browse", SEVEN
        self.assertEqual(route.next(obs).fast_path_rule, "collect_right")
        row = route.record(THIRTEEN)
        self.assertTrue(row["previewed"])
        self.assertFalse(row["visited"])
        self.assertEqual((route.physical, row["gate"]), (SEVEN, "unverified"))

    def test_forest_after_avatar_occludes_grey_gate(self):
        # 卢戈森林实机最后两帧，西边白环无需再访，东南阵被角色头像挡住。
        route = self.start()
        route.hunt_chests = route.opened_map = True
        for step, rule in ((47, "collect_back"), (46, "collect_circle")):
            path = self.reader.runs / "20261212_120442" / f"step_{step:03d}.jpg"
            if not path.is_file():
                self.skipTest("缺少卢戈森林实机回放")
            frame = self.reader.image(path)
            obs = inspect_frame(self.fast, self.client, Image.fromarray(frame[:,:,::-1]), frame, route)
            if step == 47:
                # 日志截图顶部的文字会挡住返回箭头，仅还原这一个按钮。
                obs["back"] = [107,55]
                self.assertEqual([item["kind"] for item in obs["itinerary"]], ["gate"])
                self.assertAlmostEqual(obs["plan"]["target_gate"][0]*1.28, 503, delta=5)
            action = route.next(obs)
            self.assertEqual(action.fast_path_rule, rule)
        self.assertAlmostEqual(action.x*1.28, 750, delta=5)
        self.assertFalse(route.record(route.area).get("activated_icons"))
        self.client.inspect_map.assert_not_called()

    def test_forest_gate_feedback_and_completed_map_restart(self):
        # 复现实机灰阵、现场金色石盘、较弱的阵光、原处白环以及重新启动。
        route = self.start()
        route.hunt_chests = True
        for step, rule in ((1,"collect_minimap"), (2,"collect_back"), (3,"collect_circle"),
                           (4,"collect_minimap"), (8,"collect_end")):
            path = self.reader.runs / "20261212_121206" / f"step_{step:03d}.jpg"
            if not path.is_file():
                self.skipTest("缺少森林阵点回放")
            frame = self.reader.image(path)
            pil = Image.fromarray(frame[:,:,::-1])
            obs = inspect_frame(self.fast, self.client, pil, frame, route)
            if step == 2:
                obs["back"] = [107,55]  # 日志标题遮住返回箭头。
            self.assertEqual(route.next(obs).fast_path_rule, rule, msg=(step, obs))
        row = route.record(route.area)
        self.assertEqual(len(row["activated_icons"]), 1)
        self.assertEqual(row["chests"], [3,3])
        self.assertFalse(row["dim_gates"] or row["itinerary"] or row["pending_reason"])
        # 从已点亮的同一张地图重新开始时，白环可用于跳过，不能二次记功。
        fresh = self.start()
        fresh.hunt_chests = fresh.opened_map = True
        obs = inspect_frame(self.fast, self.client, pil, frame, fresh)
        self.assertEqual(fresh.next(obs).fast_path_rule, "collect_end")
        self.assertFalse(fresh.record(fresh.area).get("activated_icons"))
        self.client.inspect_map.assert_not_called()

    def test_slum_automatic_activation_retargets_second_gate(self):
        # 实机自动行走 018 后阵纹被围栏遮挡，019 可见阵光，020 可见地图白环。
        route = self.start()
        route.physical, route.phase, route.after_walk = "贫民区", "verify", True
        row = route.record(route.physical)
        east, west = [425.0, 402.8], [279.7, 455.6]
        row["dim_gates"] = [east, west]
        for step, rule in [(19, "collect_minimap"), (20, "collect_back")]:
            path = self.reader.runs / "20261212_113402" / f"step_{step:03d}.jpg"
            frame = self.reader.image(path)
            decision = self.collector.decide(self.fast, self.client, Image.fromarray(frame[:, :, ::-1]), frame)
            self.assertEqual(decision.fast_path_rule, rule)
            if step == 19:
                self.assertEqual(row["gate"], "unverified")
        self.assertEqual(row["activated_icons"], [east])
        self.assertEqual(row["dim_gates"], [west])
        self.assertEqual(row["last_plan"]["target_gate"], west)
        self.client.inspect_map.assert_not_called()

    def test_green_flash_requires_the_same_white_ring_and_one_remaining_target(self):
        # 深处南阵刚亮的第一帧是绿光，蓝圈尚未出现。仍需同区原灰阵白环才能计入。
        route = self.start()
        route.hunt_chests = route.walking_to_gate = True
        route.physical, route.phase, route.after_walk = "卢戈森林深处", "verify", True
        row = route.record(route.physical)
        south, west = [390.6,662.5], [239.1,415.3]
        row.update(dim_gates=[south,west], seen_dim=[south,west], chests=[3,3])
        for step in (14,15):
            path = self.reader.runs / "hunt_replay" / "122234" / f"step_{step:03d}.jpg"
            if not path.is_file():
                self.skipTest("缺少森林深处现场绿光回放")
            frame = self.reader.image(path)
            obs = inspect_frame(self.fast, self.client, Image.fromarray(frame[:,:,::-1]), frame, route)
            if step == 15:
                obs["back"] = [107,55]  # 回放标题遮挡。
            route.next(obs)
            if step == 14:
                self.assertFalse(row.get("activated_icons"))
        self.assertEqual(row["activated_icons"], [south])
        self.assertEqual(row["dim_gates"], [west])
        self.assertEqual(row["last_plan"]["target_gate"], west)
        self.client.inspect_map.assert_not_called()

    def test_white_ring_may_precede_flash_only_on_a_known_grey_target(self):
        # 深处西阵的最后一步先出现了同址白环。单凭攻略推测的灰阵不得计入新增。
        path = self.reader.runs / "hunt_replay" / "122234" / "step_088.jpg"
        if not path.is_file():
            self.skipTest("缺少西阵回放")
        frame = self.reader.image(path)
        # 日志顶部黑条截断了地名，恢复原始运行时读取的标题。白环和头像仍取自实图。
        from map_vision import observe
        panel = observe(self.fast, frame)
        self.assertEqual(panel["scene"], "map")
        west = [239.1,415.3]
        for observed in (False, True):
            route = self.start()
            route.hunt_chests = route.walking_to_gate = True
            route.physical, route.phase = "卢戈森林深处", "verify"
            route.walk_origin = (route.physical, [3,3])
            row = route.record(route.physical)
            row.update(dim_gates=[west], seen_dim=[west] if observed else [], chests=[3,3],
                       last_plan={"target_gate":west})
            with patch("map_collection.observe", return_value=dict(panel, area=route.physical)):
                obs = inspect_frame(self.fast, self.client, Image.fromarray(frame[:,:,::-1]), frame, route)
            route.next(obs)
            self.assertEqual(row.get("activated_icons", []), [west] if observed else [])
            self.assertFalse(row["dim_gates"])

    def test_simulated_unlit_gate_requires_real_lit_frame_and_correct_floor(self):
        for stamp, matching in (("110817475135", True), ("111112091053", False)):
            with self.subTest(matching_floor=matching):
                route = self.start(chests=False)
                self.step("110912018013", "collect_minimap")
                self.step("110955162267", "collect_gate")
                # 模拟需要手掌交互的暗阵，关闭石刻和发光两种亮阵证据，手掌仍取自真实图标。
                with (patch("map_vision._lit_gate", return_value=False),
                      patch("map_vision._nearby_glow", return_value=False),
                      patch("map_collection.field_targets", return_value={"dark_gate": True})):
                    self.step("110804193571", "collect_hand")
                self.assertEqual(route.record(SIX)["gate"], "unverified")
                self.step("110840596100", "collect_minimap")
                self.assertEqual(route.record(SIX)["gate"], "unverified")
                result = self.step(stamp)
                if matching:
                    self.assertEqual(route.record(SIX)["gate"], "lit_on_site")
                    self.assertEqual(len(route.record(SIX)["lit_icons"]), 1)
                else:
                    self.assertEqual(result.action, "pause_for_human")
                    self.assertTrue(all(r["gate"] == "unverified" for r in route.records.values()))
