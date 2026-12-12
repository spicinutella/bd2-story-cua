"""章节盘点只返回翻页、等待或结束信号，不持有游戏控制器。"""
from __future__ import annotations

import numpy as np


def map_fingerprint(img):
    # 略过标题、任务和页码。用道路形状区分地图变化和标题 OCR 抖动。
    if isinstance(img, np.ndarray) and img.shape == (720, 1280, 3):
        return img[107:595:6, 214:614:6].min(axis=2) > 145
    return None


class ChapterScan:
    def __init__(self, saved=None):
        self.saved = saved or {}
        self.names = {}
        self.positions = {}
        self.total = None
        self.previous = None
        self.shape = None
        self.direction = "right"
        self.failed = self.reads = self.turns = 0
        self.tried = set()
        self.at_edge = False
        self.accepted = False

    def advance(self, name, obs, status):
        """指示条可读时以全部页号为准。无页号时只认完整循环或两端。"""
        self.accepted = False
        self.turns += 1
        if self.turns > 180:
            return "incomplete"
        page, total = obs.get("page"), obs.get("pages")
        numbered = type(page) is int and type(total) is int and 1 <= page <= total <= 40
        if numbered and self.total is None:
            self.total = total
            # 接续只接受同一盘点中已核对的页码和计数，不沿用旧的导航点击。
            for key, row in self.saved.items():
                index = row.get("page")
                if (row.get("pages") == total and type(index) is int and 1 <= index <= total
                        and row.get("status") in ("count", "none") and index not in self.positions):
                    self.names[key] = row["status"]
                    self.positions[index] = key
        if self.total and (not numbered or total != self.total):
            self.failed += 1
            return "wait" if self.failed <= 3 else "incomplete"
        shape = obs.get("fingerprint")
        if self.previous:
            old_name, old_page = self.previous
            same_shape = (shape is not None and self.shape is not None and
                          np.mean(shape != self.shape) < .004)
            if old_name == name or numbered and old_page == page or same_shape and not numbered:
                # 箭头落点经常完全相同。先等动画，再允许重试一次，原地不动绝不是翻完。
                self.failed += 1
                if self.failed == 3 and name == old_name and obs.get(self.direction):
                    return self.direction
                return "wait" if self.failed <= 4 else "incomplete"
        if numbered and (self.positions.get(page, name) != name or
                         any(n == name and p != page for p, n in self.positions.items())):
            # 标题和页码冲突时不能把两张图合并为同一个奖励。
            self.failed += 1
            return "wait" if self.failed <= 3 else "incomplete"
        # 钱袋等无箱页面也复读一次。无法识别时登记为待核实，不能写作零箱。
        self.reads += 1
        if self.reads <= {"none": 1, "unknown": 2}.get(status, 0):
            return "wait"
        self.reads = self.failed = 0
        self.accepted = True
        self.names[name] = status
        if numbered:
            self.positions[page] = name
            if len(self.positions) == total:
                return "complete"
        self.shape, self.previous = shape, (name, page)
        # 从中间进入时先走到右端，再向左补齐。循环列表需要实际离开并回到原页。
        if not numbered and (self.direction, name) in self.tried:
            return "complete" if len(self.names) > 1 else "incomplete"
        if self.direction == "right" and not obs.get("right"):
            self.at_edge = True
            self.direction = "left"
        if not obs.get(self.direction):
            if not numbered and self.at_edge and len(self.names) > 1:
                return "complete"
            return "incomplete"
        if (self.direction, name) in self.tried:
            return "incomplete"
        self.tried.add((self.direction, name))
        return self.direction


class PackShelf:
    """剧情卡按封面编号查找。滑到两端才能判定某张卡本轮不可见。"""
    def __init__(self):
        self.seen = set()
        self.views = set()
        self.right = False
        self.exhausted = False

    def inspect(self, targets, wanted):
        # 以编号和水平位置共同区分滚动，同一批卡片滑过半屏也可能露出新封面。
        view = tuple(sorted((n, round(xy[0]/20)) for n, xy in targets.items()))
        self.seen.update(targets)
        if wanted in targets:
            return "enter"
        if view in self.views or len(self.views) >= 12:
            if self.right:
                self.exhausted = True
                return "missing"
            self.right = True
            self.views.clear()
        self.views.add(view)
        return "scroll"


class AtlasSession:
    """永久档案与单轮路线的边界。只把计数、已核实序号和待核实页带进路线。"""
    def __init__(self, atlas):
        self.atlas = atlas
        self.unavailable = set()
        self.chest_frame = None

    def start(self, route, *, hotfix=False):
        route.atlas_mode = True
        route.profile = self.atlas.profile
        if route.scope == "current":
            return
        # 旧调试报告可能含有已纠正的 OCR 行。已完成盘点的章节只沿用图鉴内的分区。
        for key, row in list(route.records.items()):
            chapter = self.atlas.data["chapters"].get(str(row["pack"]))
            if chapter and chapter["coverage"] and row["area"] not in chapter["areas"]:
                del route.records[key]
        # 旧版 scanned_packs 只代表翻过页面，不能决定从哪章开始。
        route.scanned.clear()
        # 热更新仍是同一次寻宝。刚刚无法进入的分区由下次新任务再查，
        # 避免每次修复随后章节时都回到已确认无法移动的入口。
        if not hotfix:
            route.deferred.clear()
        route.revisit.clear()
        # 旧进程还在卡带选择阶段时没有正在进行的章节，立即把修好的出口纳入首选。
        if hotfix and not route.resume_pack:
            route.deferred.difference_update(route.retry_exits)
            route.retry_exits.clear()
        self.prepare(route, locate=True)
        # 先让当前任务接回人物所在的分区。新识别到出口的章节等本章结束再补查。
        if hotfix and route.retry_exits:
            route.deferred.difference_update(route.retry_exits)
            route.retry_exits.clear()
            if route.wanted is None:
                self.prepare(route, locate=True)

    def prepare(self, route, *, locate=False, taking_over=False):
        # 章节切换时重新读取 HTML，不让模型上下文或上轮卡带顺序决定目标。
        atlas = self.atlas.reload()
        self.chest_frame = None
        chapters = [route.chapter] if route.chapter else range(1, 21)
        force = route.survey and bool(route.chapter)
        # 接管后优先核实正在搜的章节。临时解除暂缓的旧章节留到本章结束再选。
        if taking_over and route.hunt_chests and route.resume_pack in chapters:
            chapters = [route.resume_pack, *(n for n in chapters if n != route.resume_pack)]
        route.wanted = next((n for n in chapters if n not in route.scanned | route.deferred
                             and n not in self.unavailable and (force or not atlas.complete(n))), None)
        route.resume_pack = route.wanted if locate else None
        route.atlas_summary = atlas.summary(route.wanted) if route.wanted else ""
        route.shelf = PackShelf()
        route.scan = None
        if route.wanted is None:
            return
        chapter = atlas.data["chapters"][str(route.wanted)]
        saved = {}
        if (not chapter["coverage"] or locate and route.hunt_chests) and not chapter["reason"] and not force:
            saved = {n: chapter["areas"][n] for n in chapter["scanned"] if n in chapter["areas"]}
        route.scan = ChapterScan(saved)
        # 中断后还原已确认页的计数，不能把这些分区当作已实地走过。
        previous = route.pack
        route.pack = route.wanted
        # 在其他楼层时，塔内临时出现的第七页会消失。只还原实测数据，不向分页器注入页号。
        extra = {n: row for n, row in chapter["areas"].items() if row.get("outside_pages")}
        for name, row in {**extra, **saved}.items():
            record = route.record(name)
            record.update(chests=atlas.counts(route.pack).get(name), previewed=True,
                                      counter_status=row.get("status"), safe_zone=row.get("safe", False),
                                      page=row.get("page"), pages=row.get("pages"))
            indices = atlas.verified_views(route.pack).get(name)
            if indices:
                record["prior_collected"] = indices
        route.pack = previous
        route.known_names = set(chapter["areas"])
        route.prior_views = atlas.verified_views(route.wanted)

    def choose(self, route, obs, *, dry_run=False):
        # 仅在两端都经过并重新读出相同的一屏封面后，才记录未找到的章节。
        result = route.shelf.inspect(obs["targets"], route.wanted)
        if result != "missing":
            return
        seen = route.shelf.seen.copy()
        while route.wanted and route.wanted not in seen:
            if not dry_run:
                self.atlas.pending(route.wanted, "已检查剧情卡栏两端，未识别到可用封面")
            self.unavailable.add(route.wanted)
            self.prepare(route)
        if route.wanted:
            route.shelf.inspect(obs["targets"], route.wanted)

    def store(self, route, obs, pil):
        # 只有 Route 完成地图/章节校验后设置的事件才能写入；翻页、开箱证据各自独立。
        event = obs.get("atlas_event")
        if not event:
            return
        name, row, status = event
        pack = row["pack"]
        if pack is None:
            return
        atlas = self.atlas
        gain = obs.get("gain", 0)
        before = self.chest_frame
        self.chest_frame = None
        # 只附同章同图、随后由游戏读数确认的箱体，不能以截图本身作为成功信号。
        chest = before[2] if gain and before and before[:2] == (pack, name) else None
        gate = {k: row[k] for k in ("gate", "dim_gates", "lit_icons", "activated_icons") if k in row}
        gate["lit_icons"] = row.get("map_icons") or gate["lit_icons"]
        # 补查塔层或隐藏矿山时分页会改变，保留总览原始页码，实地核对的额外分区单列。
        field_check = pack in (6, 9, 11, 15) and "scan" not in obs and route.scope != "current"
        atlas.observe(pack, name, row["chests"] if status == "count" else None, status=status,
                      page=None if field_check else obs.get("page"), pages=None if field_check else obs.get("pages"),
                      outside_pages=field_check and name not in atlas.data["chapters"][str(pack)]["scanned"],
                      safe=row.get("safe_zone"),
                      frame=pil, gate=gate, guide=obs.get("guide_projection") or row.get("guide_projection"),
                      gain=gain, chest_frame=chest,
                      source="开箱后复核" if gain else "游戏盘点" if "scan" in obs else "实地复核")
        if gain:
            views = (row.get("guide_projection") or {}).get("views", [])
            # 坐标本身随画面变化。只保留同区同总数完整投影下的攻略索引。
            if len(views) == row.get("guide_chests") == row["chests"][1]:
                for i, view in enumerate(views):
                    if view in row.get("collected_views", []):
                        atlas.confirm_view(pack, i, area=name)
        if "scan" in obs:
            names, covered = obs["scan"]
            atlas.finish_scan(pack, names, complete=covered)
        route.atlas_summary = atlas.summary(pack)
