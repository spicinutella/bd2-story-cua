"""每个玩家一份可离线打开的图鉴。HTML 内的 JSON 是唯一进度来源。"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

_TEMPLATE = Path(__file__).with_suffix(".html")
_START = '<script id="atlas-data" type="application/json">'
_PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
# 已由各章安全区标题截图复核。只改完整误读，避免截掉真实地名的最后一个字。
TITLE_FIXES = {(5, "亚拉里克城成"): "亚拉里克城", (7, "拉勒凯旅馆官"): "拉勒凯旅馆",
               (13, "华特波尔镇真"): "华特波尔镇", (13, "华特波尔旅馆官"): "华特波尔旅馆",
               (13, "记忆岔路口"): "记忆裂缝", (15, "皿刻印房间"): "血刻印房间",
               (15, "血刻印房間"): "血刻印房间", (16, "迪尔索特旅馆官"): "迪尔索特旅馆",
               (19, "通往暗夜世界入口之路各"): "通往暗夜世界入口之路",
               (19, "通往夜世界入口的路"): "通往暗夜世界入口之路", (19, "夜世界入口"): "暗夜世界入口",
               (19, "慰灵所"): "慰灵之所", (19, "亡灵徘徊地"): "亡灵游地"}


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _atomic(path, content):
    # 同一文件系统内替换，避免 App 被关掉后留下半张截图或半份 JSON。
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def _valid(count):
    # bool 也是 int 的子类，不能把模型返回的 true 当成一个宝箱。
    return (isinstance(count, (list, tuple)) and len(count) == 2
            and all(type(v) is int for v in count) and 0 <= count[0] <= count[1] <= 99
            and count[1] > 0)


def _full(row):
    return (row.get("status") == "count" and _valid(row.get("count"))
            and row["count"][0] == row["count"][1])


def _guide_key(chapter, area):
    # 同一章可能有简繁体别名，必须严格匹配，避免把“森林深处”并入“森林”。
    for name, entry in chapter["guide"].items():
        if area == name or area in entry.get("aliases", []):
            return name
    return area


def extra_area(pack, name):
    """可在角色实地开图后单独核实的地图，不能用任意 OCR 标题补足章节覆盖。"""
    return ((pack == 6 and bool(re.fullmatch(r"施塔因之塔第(?:[1-9]|1[0-3])[层層]", name)))
            or (pack == 9 and name == "坍塌的矿山")
            # 第 11 章从酒馆出发是五页，回到城门只有四页，进入开关室又增加一页。
            or (pack == 11 and name in ("第二城门控制室", "城内酒馆"))
            # 研究设施总览不列出位于两处战斗区之间的房间。
            or (pack == 15 and name in ("血刻印房间", "血刻印房間", "科库托斯研究设施", "科庫托斯研究設施")))


class TreasureAtlas:
    def __init__(self, runs_dir: Path, profile="default", packs=None, *, read_only=False):
        if not isinstance(profile, str) or not _PROFILE.fullmatch(profile):
            raise ValueError("玩家档案名需以小写字母或数字开头，仅限小写字母、数字、下划线与连字符，最多 48 位")
        if packs is None:
            guide = Path(__file__).parent / "knowledge" / "map_collection.json"
            packs = json.loads(guide.read_text(encoding="utf-8"))["packs"]
        self.profile, self.packs = profile, packs
        self.read_only = read_only
        self.path = Path(runs_dir) / "atlas" / profile / "index.html"
        self.backup = self.path.with_suffix(".html.bak")
        if self.path.parent.is_symlink() or self.path.parent.parent.is_symlink():
            raise ValueError("玩家档案目录不能为符号链接")
        if not read_only:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.reload()

    def _read(self, path):
        if path.is_symlink():
            raise ValueError("图鉴不能为符号链接")
        text = path.read_text(encoding="utf-8")
        head, start, body = text.partition(_START)
        payload, end, tail = body.partition("</script>")
        if not start or not end or not text.rstrip().endswith("</html>"):
            raise ValueError("图鉴不完整")
        data = json.loads(payload)
        if (not isinstance(data, dict) or data.get("version") != 1
                or data.get("profile") != self.profile or not isinstance(data.get("chapters"), dict)):
            raise ValueError("图鉴格式或玩家档案不符")
        for chapter in data["chapters"].values():
            if (not isinstance(chapter, dict) or not isinstance(chapter.get("areas"), dict)
                    or any(not isinstance(r, dict) for r in chapter["areas"].values())):
                raise ValueError("章节数据损坏")
        # 单独升级图鉴样式或计数显示时，已满档案也应在下次打开时自动换用新模板。
        # 只比较数据块外的页面，避免每次读取都写盘或覆盖上一份备份。
        self._refresh_page = not self.read_only and (
            head + start + "__ATLAS_DATA__" + end + tail != _TEMPLATE.read_text(encoding="utf-8"))
        return data

    def reload(self):
        # 两份记录均损坏时保留原件并告警，绝不静默清空玩家进度。
        fresh = not self.path.exists() and not self.backup.exists()
        if fresh:
            self.data = dict(version=1, profile=self.profile, chapters={})
        else:
            try:
                self.data = self._read(self.path)
            except (OSError, ValueError, RecursionError):
                self.data = self._read(self.backup)
                if not self.read_only:
                    _atomic(self.path, self.backup.read_bytes())
        # 攻略是参考目录，不能为还没去过的分区生成实测数据。
        updated = fresh or self._refresh_page
        for pack in self.packs:
            chapter = self.data["chapters"].setdefault(str(pack["id"]), dict(
                areas={}, coverage=False, scanned=[], reason=""))
            # 旧图鉴改名时保留原始截图、计数与时间。两个标题都存在时留给整章复扫处理。
            for (number, mistaken), actual in TITLE_FIXES.items():
                rows = chapter["areas"]
                if number == pack["id"] and mistaken in rows and actual not in rows:
                    rows[actual] = rows.pop(mistaken)
                    rows[actual]["guide_name"] = actual
                    chapter["scanned"] = [actual if n == mistaken else n for n in chapter["scanned"]]
                    if chapter.get("last_area") == mistaken:
                        chapter["last_area"] = actual
                    updated = True
            entries = [*pack.get("towns", []), *pack.get("areas", [])]
            guide = {area["name"]: {k: area[k] for k in ("chests", "aliases", "hint", "chest_views")
                                     if k in area} for area in entries}
            # 单独补录的安全区可引用不同攻略。只记录资料链接，不在盘点时联网。
            for entry in entries:
                if url := entry.get("source") or pack.get("url"):
                    guide[entry["name"]]["url"] = url
            name = pack.get("name", "")
            if chapter.get("guide") != guide or chapter.get("name") != name:
                chapter.update(name=name, guide=guide)
                updated = True
            if pack["id"] == 11 and chapter.get("coverage"):
                # 旧版本保留了酒馆的无箱证据，但在出门后仍要求它占用一页，导致满箱仍被重排。
                tavern = chapter["areas"].get("城内酒馆", {})
                if (tavern.get("status") == "none" and "城内酒馆" not in chapter["scanned"]
                        and not tavern.get("outside_pages")):
                    tavern["outside_pages"] = True
                    tavern.pop("page", None)
                    tavern.pop("pages", None)
                    updated = True
        if updated:
            self._save()
        return self

    def _save(self):
        # 模拟运行可在内存中试走，不改变玩家的正式图鉴和备份。
        if self.read_only:
            return
        # 图鉴里的 OCR 文本按 JSON 字符串保存。禁止嵌入 </script> 提前结束数据块。
        for key, chapter in self.data["chapters"].items():
            chapter["complete"] = self.complete(int(key))
        self.data["updated"] = _now()
        payload = json.dumps(self.data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        payload = payload.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
        template = _TEMPLATE.read_text(encoding="utf-8")
        content = template.replace("__ATLAS_DATA__", payload).encode("utf-8")
        if self.path.exists():
            _atomic(self.backup, self.path.read_bytes())
        _atomic(self.path, content)

    def _chapter(self, pack):
        return self.data["chapters"][str(pack)]

    def complete(self, pack):
        chapter = self._chapter(pack)
        areas = chapter["areas"]
        # 必须翻完且包含所有已知分区。全是无宝箱页不能证明进入了正确章节。
        scanned = set(chapter.get("scanned", []))
        # 部分塔层及矿山只有实地进入后才会显示。保留其计数，不占用总览页码。
        scanned.update(name for name, row in areas.items() if row.get("outside_pages")
                       and extra_area(pack, _guide_key(chapter, name)))
        counted = {_guide_key(chapter, name) for name, row in areas.items() if _full(row)}
        return (chapter.get("coverage") is True and bool(areas) and scanned == set(areas)
                and set(chapter["guide"]) <= {_guide_key(chapter, name) for name in scanned}
                and all(not entry.get("chests") or name in counted
                        for name, entry in chapter["guide"].items())
                and any(_full(row) for row in areas.values())
                and all(_full(row) or row.get("status") == "none" for row in areas.values()))

    def counts(self, pack):
        return {area: row["count"][:] for area, row in self._chapter(pack)["areas"].items()
                if row.get("status") == "count" and _valid(row.get("count"))}

    def verified_views(self, pack):
        return {area: list(row["verified_views"]) for area, row in self._chapter(pack)["areas"].items()
                if row.get("verified_views")}

    def confirm_view(self, pack, index, *, area=None):
        # 仅由路线层把计数增长与具体攻略点关联。单纯走到附近不能调用本方法。
        chapter = self._chapter(pack)
        row = chapter["areas"][area or chapter["last_area"]]
        seen = row.setdefault("verified_views", [])
        if type(index) is int and 0 <= index < 100 and index not in seen:
            seen.append(index)
            self._save()

    def summary(self, pack):
        # 模型只收到有界的事实字段。排除自由文本、HTML、截图路径和未核实的攻略箱数。
        chapter, counts = self._chapter(pack), self.counts(pack)
        done, todo, check = [], [], []
        verified = self.verified_views(pack)
        for name, row in chapter["areas"].items():
            if not re.fullmatch(r"[\w·（）()\- ]{1,32}", name):
                continue
            if _full(row) or row.get("status") == "none":
                done.append(name)
            elif name in counts:
                have, total = counts[name]
                indices = [i for i in verified.get(name, []) if type(i) is int and 0 <= i < 100]
                todo.append(f"{name}剩{total-have}箱" + (f" 已核实攻略点{indices}" if indices else ""))
            else:
                check.append(name)
        surveyed = {_guide_key(chapter, name) for name in chapter["areas"]}
        missing = [name for name in chapter["guide"]
                   if name not in surveyed and re.fullmatch(r"[\w·（）()\- ]{1,32}", name)]
        return (f"第{pack}章{'已收齐' if self.complete(pack) else '未完成'}。"
                f"缺箱 {'、'.join(todo) or '无已知缺箱'}。待复查 {'、'.join(check) or '无'}。"
                f"已完成或无箱 {'、'.join(done) or '无'}。"
                f"攻略待盘点 {'、'.join(missing) or '无'}。")[:700]

    def _photo(self, frame):
        # 独立保存证据，即使清理本轮 runs/<时间戳>，图鉴仍可直接查看。
        buf = io.BytesIO()
        image = frame.convert("RGB")
        image.thumbnail((1920, 1080))
        image.save(buf, "JPEG", quality=90)
        raw = buf.getvalue()
        name = "evidence/" + hashlib.sha256(raw).hexdigest()[:24] + ".jpg"
        path = self.path.parent / name
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError("证据目录及文件不能为符号链接")
        path.parent.mkdir(mode=0o700, exist_ok=True)
        if not path.exists():
            _atomic(path, raw)
        return name

    def observe(self, pack, area, count, *, status="unknown", page=None, pages=None, safe=False,
                frame=None, guide=None, gate=None, gain=0, source="游戏盘点", checked_at: datetime | None = None,
                chest_frame=None, reward_frame=None, outside_pages=False):
        if not isinstance(area, str) or not area.strip():
            raise ValueError("缺少分区名")
        chapter = self._chapter(pack)
        # 保留已核实别名的证据，避免同一区在繁简切换后出现两份进度。
        canonical = _guide_key(chapter, area)
        areas = chapter["areas"]
        old = next((key for key in areas if _guide_key(chapter, key) == canonical), None)
        if old and old != area:
            areas[area] = areas.pop(old)
            chapter["scanned"] = [area if key == old else key for key in chapter["scanned"]]
        row = areas.setdefault(area, dict(history=[], verified_views=[]))
        if outside_pages and extra_area(pack, canonical):
            # 同组楼层可能共享一个分页号。不得用实地核查覆盖总览中的楼层。
            row["outside_pages"] = True
            row.pop("page", None)
            row.pop("pages", None)
            page = pages = None
        elif page is not None:
            row.pop("outside_pages", None)
        if _valid(count):
            count, status = list(count), "count"
        else:
            status = "none" if count is None and status == "none" else "unknown"
            count = None
            # 攻略与空奖励栏矛盾时需要再读，不得把“无箱”作为模型的跳过依据。
            if chapter["guide"].get(canonical, {}).get("chests"):
                status = "unknown"
        # 无法读数时保留历史，但从可用于跳过分区的有效计数中移除。
        before = row.get("count")
        changed = row.get("status") != status or count != before
        if count and before is None:
            # 开箱复查可能经过几帧空白，此时仅在本轮另有 gain 凭据时比对上次实测值。
            before = next((event["count"] for event in reversed(row["history"])
                           if _valid(event.get("count"))), None)
        delta = 0
        if count and _valid(before):
            if before[1] != count[1] or count[0] < before[0]:
                # 实测计数回退或总数改变后，旧箱位不能再用于排除寻路目标。
                row["verified_views"] = []
            elif gain > 0:
                delta = count[0] - before[0]
        if changed and frame is None:
            row.pop("photo", None)
        if (not self.read_only and frame is not None
                and (changed or not row.get("photo") or gate and gate != row.get("gate"))):
            row["photo"] = self._photo(frame)
        # 导入历史游戏截图时保留当时的检查时间；图鉴本身另存这次更新时间。
        checked = checked_at.astimezone().isoformat(timespec="seconds") if checked_at else _now()
        row.update(status=status, count=count, safe=bool(safe), checked=checked, source=source,
                   guide_name=canonical)
        if page is not None:
            row["page"] = page
        if pages is not None:
            row["pages"] = pages
        if guide:
            row["projection"] = {k: guide[k] for k in ("views", "gates") if k in guide}
        if gate:
            row["gate"] = {k: gate[k] for k in ("gate", "dim_gates", "activated_icons", "lit_icons")
                           if k in gate}
        if changed:
            row["history"].append(dict(at=row["checked"], before=before, count=count, status=status,
                                       gain=delta, photo=row.get("photo") if frame is not None else None,
                                       source=source))
            if delta > 0 and not self.read_only:
                # 计数复核通过之后才把相应场景写入永久证据目录。
                for key, picture in (("chest", chest_frame), ("reward", reward_frame)):
                    if picture is not None:
                        row["history"][-1][key] = self._photo(picture)
        chapter.update(last_area=area, reason="")
        self._save()

    def finish_scan(self, pack, areas, *, complete):
        # “已翻完”与“箱已收齐”是两件事。中断后保留已读页面，待续扫时再次确认覆盖范围。
        chapter = self._chapter(pack)
        names = list(dict.fromkeys(areas))
        chapter.update(coverage=bool(complete), scanned=names, reason="")
        if complete and names:
            # 角色离开临时添加的塔层后分页会缩回去。这些楼层已有实地证据，
            # 即使下一轮没有出现在总览，也不能丢掉读数或占用另一层的页码。
            for name, row in chapter["areas"].items():
                if name not in names and extra_area(pack, _guide_key(chapter, name)):
                    row.update(outside_pages=True)
                    row.pop("page", None)
                    row.pop("pages", None)
            self._archive_old_titles(chapter, names)
        self._save()

    @staticmethod
    def _archive_old_titles(chapter, names):
        # 整章必须有一套无冲突的 1…N 页码。不能用部分盘点、页数变化或仅名称相似来替换旧页。
        rows = chapter["areas"]
        total = len(names)
        by_page = {}
        for name in names:
            row = rows.get(name, {})
            page = row.get("page")
            if (type(row.get("pages")) is not int or row["pages"] != total
                    or type(page) is not int or not 1 <= page <= total or page in by_page):
                return
            by_page[page] = name
        # 页码能说明旧标题已退出本轮目录，无法证明新旧区域相同。证据原样归档，
        # 不把旧计数、开箱或传送阵坐标复制给新区域。
        for name in list(rows):
            row = rows[name]
            page = row.get("page")
            if (name not in names and type(row.get("pages")) is int and row["pages"] == total
                    and type(page) is int and page in by_page):
                chapter.setdefault("archived", []).append(
                    dict(area=name, at=_now(), current_title=by_page[page], record=rows.pop(name)))

    def pending(self, pack, reason):
        self._chapter(pack).update(reason=str(reason)[:200], coverage=False)
        self._save()
