"""Read-only dialogue tools. A user must review the resulting draft in the web UI."""
import re
import uuid
from pathlib import PurePosixPath

from .agent_resources import clean, direct, extract_code, rank
from .core import Problem, blocking, target_path
from .tmdb import normalize_title, query_title

TITLE_FIELDS = ("title", "chinese_title", "original_title", "english_title")
CATEGORIES = {"movie": "电影", "tv": "电视剧", "anime": "动漫"}
HELP = "可以告诉我片名、年份、季集和画质偏好，粘贴磁力或 115 分享，也可以查询刚才的入库进度。"


def aliases(media):
    return {normalize_title(media[key]) for key in TITLE_FIELDS if media.get(key)}


def merge_criteria(previous, updates):
    """A refinement changes only the named preferences and their strictness."""
    result = previous.copy()
    for key in ("title", "year", "media_type", "season", "episodes", "directory"):
        if key in updates:
            if updates[key] is None:
                result.pop(key, None)
            else:
                result[key] = updates[key]
    filters = result.get("filters", {}).copy()
    if "filters" in updates:
        if updates["filters"] is None:
            filters.clear()
        else:
            patch = updates["filters"].copy()
            strict = (set(filters.pop("strict", [])) - patch.keys()) | set(patch.pop("strict", None) or [])
            filters.update(patch)
            filters = {k: v for k, v in filters.items() if v is not None}
            filters["strict"] = sorted(strict)
    result["filters"] = filters
    return result


def required_source(criteria):
    filters = criteria.get("filters", {})
    return filters.get("source") if "source" in filters.get("strict", []) else None


def file_hint(label):
    # A label is only a search hint. It can never authorize a TMDB match.
    label = re.sub(r"^(?:\[[^\]]+\]|【[^】]+】)\s*", "", clean(label))
    label = re.sub(r"\.(mkv|mp4|avi|mov|ts|m2ts)$", "", label, flags=re.I)
    parts = re.split(r"(?i)(?<![a-z])(?:S\d+|\d{3,4}[pi]|4k|8k|UHD|HDR|Blu.?ray|WEB.?DL|REMUX|第\d+季)", label)
    title, year = query_title(re.sub(r"[._]+", " ", parts[0]).strip(" -[("))
    return title[:200], year


def media_label(row):
    return clean(row.get("chinese_title") or row.get("title") or row.get("original_title"))


def choice_info(stage, row):
    if stage == "media":
        title = media_label(row)
        label = f"{title} ({row['year']})" if row.get("year") else title
        detail = f"{CATEGORIES[row['type']]} · TMDB {row['id']}"
        poster = row.get("poster")
        if poster and poster.startswith("/api/v1/tmdb/images/"):
            return {"label": label, "detail": detail, "poster": poster}
    elif stage == "season":
        label = f"第 {row['number']} 季" if row["number"] else "特别篇"
        detail = " · ".join(filter(None, [clean(row.get("name")), f"{row['episodes']} 集" if row.get("episodes") else ""]))
    else:
        label = clean(row["title"])
        kind = "115 分享" if row["kind"] == "share" else "磁力"
        detail = " · ".join(filter(None, [kind, clean(row.get("size")), row.get("zh"), row.get("reason")]))
    return {"label": label, "detail": detail}


class Dialog:
    def __init__(self, agent):
        self.agent = agent
        self.last_task = None
        self.prepared = None
        self.clear()

    def discard(self):
        if self.prepared:
            ref = self.prepared["payload"].get("naming_preview")
            if ref:
                self.agent.previews.delete(ref["preview_id"])
        self.prepared, self.draft_id, self.revision = None, "", 0

    def clear(self):
        self.discard()
        self.media, self.link, self.selected = None, None, None
        self.criteria, self.visible = {}, {}
        self.stage, self.target, self.warning = "", "", ""
        self.options, self.resources, self.versions = [], [], []
        self.page, self.ingest = 0, False
        self.password_required = False

    def submitted(self):
        self.discard()
        self.link, self.selected = None, None
        self.stage, self.options, self.visible = "submitted", [], {}
        self.password_required = self.ingest = False

    def menu(self, stage, options, message, page=0):
        self.stage, self.options, self.page = stage, options, page
        count = 3 if stage == "version" else 6
        # Resolve indices against exactly the rows sent, never against live search order.
        self.visible = {uuid.uuid4().hex: row for row in options[page:page + count]}
        choices = [{"id": key, **choice_info(stage, row)} for key, row in self.visible.items()]
        return {"message": message, "choices": choices, "more": len(options) > count,
                "media": stage != "media" and bool(self.media)}

    def context(self):
        context = {k: v for k, v in self.criteria.items() if k != "directory"}
        if "title" in context:
            context["title"] = clean(context["title"])
        return {**context, "stage": "draft" if self.prepared else self.stage,
                "choices": [choice_info(self.stage, row)["label"] for row in self.visible.values()]}

    async def respond(self, data, progress):
        if data.choice_id:
            if data.choice_id not in self.visible:
                raise Problem("候选已更新，请从最新结果中选择", 409)
            return await self.choose(self.visible[data.choice_id], progress)
        if data.action:
            return await self.control(data.action, progress)

        text = data.text
        resource = direct(text)
        if resource:
            self.clear()
            self.link, self.ingest = resource, True
        elif self.password_required or (self.selected or self.link or {}).get("kind") == "share":
            code = extract_code(text)
            if not code and (self.password_required or self.stage == "manual"):
                # A bare code may be adjacent to Chinese text. Keep the entire reply local.
                candidates = re.findall(r"(?<![a-zA-Z0-9])[a-zA-Z0-9]{4}(?![a-zA-Z0-9])", text)
                if len(candidates) > 1:
                    return {"message": "有多个可能的提取码，请单独回复「提取码 xxxx」。", "keep_previous": True}
                code = candidates[0] if candidates else ""
            if code:
                if not self.selected or self.selected["kind"] != "share" or not (self.media or self.link):
                    return {"message": "请在手动入库时填写提取码。", "keep_previous": True}
                if not re.fullmatch("[a-zA-Z0-9]{4}", code):
                    return {"message": "请核对四位提取码后重试。", "keep_previous": True}
                self.selected["password"] = code
                return await self.control("retry", progress)

        message = clean(text, 10000)
        if resource and (not message or re.fullmatch(r"(?:[a-zA-Z0-9]{4}|(?:请|帮我|把|这个|转存|入库|下载|链接|分享|磁力|115|\s)+)", message)):
            return await self.identify_link(progress)
        if not message:
            return {"message": HELP, "keep_previous": True}

        progress("正在理解你的需求")
        intent = await self.agent.llm.agent_intent(message, self.context())
        updates = intent.model_dump(exclude_unset=True)
        action = intent.action
        if action == "status":
            progress("正在查询入库任务")
            return {**await self.status(intent.title), "keep_previous": not resource}
        if action in {"cancel", "more"}:
            return await self.control(action, progress)
        if action == "help" and not resource:
            return {"message": HELP, "keep_previous": True}

        if intent.index:
            if intent.index > len(self.visible):
                raise Problem("序号不在本轮候选中，请重新选择", 422)
            row = list(self.visible.values())[intent.index - 1]
            if action == "ingest":
                self.ingest = True
            if self.stage == "version" and any(key in updates for key in ("filters", "season", "episodes")):
                # Revalidate the selected release under the new conditions.
                previous = self.criteria
                self.criteria = merge_criteria(self.criteria, updates)
                if any(previous.get(key) != self.criteria.get(key) for key in ("season", "episodes")):
                    self.discard()
                    return await self.seasons(progress)
                if not rank([row], self.media, self.criteria):
                    self.discard()
                    return await self.find_resources(progress)
            else:
                self.criteria = merge_criteria(self.criteria, updates)
            return await self.choose(row, progress)

        title = normalize_title(intent.title or "")
        replacing = title and title != normalize_title(self.criteria.get("title", "")) and title not in aliases(self.media or {})
        if replacing and not resource and not (self.link and self.stage in {"title", "media"}):
            self.clear()
        if resource:
            self.ingest = True
        elif action in {"ingest", "search"} and not (self.link and self.stage == "title"):
            self.ingest = action == "ingest"
        if self.prepared and set(updates) <= {"directory", "action"} and action != "search":
            if "directory" in updates:
                self.criteria = merge_criteria(self.criteria, updates)
                self.target = await self.destination(progress)
                self.revision += 1
            return self.review()
        old = self.criteria
        self.criteria = merge_criteria(old, updates)
        self.discard()
        if self.link and not self.criteria.get("title"):
            return await self.identify_link(progress)
        if not self.criteria.get("title"):
            return {"message": "想找哪一部作品？可以一并告诉我年份和季集。"}
        if not self.media or replacing or any(old.get(k) != self.criteria.get(k) for k in ("year", "media_type")):
            return await self.search_media(progress)
        if self.stage == "season" or any(old.get(key) != self.criteria.get(key) for key in ("season", "episodes")):
            return await self.seasons(progress)
        if self.link:
            return await self.prepare(self.link, progress)
        if self.resources and required_source(old) == required_source(self.criteria):
            return await self.compare(progress)
        return await self.find_resources(progress)

    async def control(self, action, progress):
        self.discard()
        if action == "cancel":
            self.clear()
            return {"message": "已取消选择，已有入库任务不受影响。"}
        if action == "more" and self.options:
            next_page = self.page + len(self.visible)
            return self.menu(self.stage, self.options, "请选择候选。", next_page if next_page < len(self.options) else 0)
        if action in {"versions", "more"} and self.versions:
            return self.menu("version", self.versions, "请选择其他版本。")
        if action == "media" and self.criteria.get("title"):
            return await self.search_media(progress, force=True)
        if action == "retry" and self.selected:
            if not self.media and self.link:
                return await self.identify_link(progress)
            return await self.prepare(self.selected, progress)
        raise Problem("当前没有可用的候选，请重新搜索", 409)

    async def choose(self, row, progress):
        self.discard()
        if self.stage == "media":
            return await self.resolve(row, progress)
        if self.stage == "season":
            self.criteria["season"] = row["number"]
            return await self.seasons(progress)
        if self.stage == "version":
            self.ingest = True
            return await self.prepare(row, progress)
        raise Problem("请先选择作品或资源", 409)

    async def identify_link(self, progress):
        self.password_required = False
        self.selected = row = self.link
        self.stage = "title"
        progress("正在从链接读取文件名称")
        try:
            if row["kind"] == "magnet":
                preview = await self.agent.previews.magnets.preview(row["link"])
                label = preview.get("root") or next(
                    (f["path"] for f in preview["files"] if f["kind"] == "video" and f["keep"]), "")
            else:
                entries = await self.agent.previews.p115.share_entries(row["link"], row["password"])
                label = entries[0]["name"] if len(entries) == 1 else ""
        except Problem as exc:
            return self.unavailable(row, exc)
        title, year = file_hint(label)
        if not title:
            return {"message": "已读取链接，请补充要入库的片名和年份，以便关联 TMDB。"}
        self.criteria["title"] = title
        if year:
            self.criteria["year"] = year
        row["title"] = clean(label)
        return await self.search_media(progress, force=True)

    async def search_media(self, progress, force=False):
        self.media, self.selected = None, None
        self.password_required = False
        self.resources, self.versions, self.visible, self.options = [], [], {}, []
        self.stage = "media"
        progress("正在匹配 TMDB 影片和年份")
        if not (await self.agent.tmdb.state()).get("tmdb_configured"):
            self.warning = "TMDB 尚未配置，只能按片名搜索和手动入库。"
            if self.link:
                self.stage = "manual"
                return self.unavailable(self.link, Problem(self.warning))
            return await self.find_resources(progress)
        title = self.criteria["title"]
        kind, year = self.criteria.get("media_type"), self.criteria.get("year")
        if self.criteria.get("season") is not None or self.criteria.get("episodes"):
            kind = "tv"
        result = await self.agent.tmdb.search(title)
        rows = [r for r in result["items"] if (not year or r.get("year") == year)
                and (kind not in {"tv", "movie"} or r["type"] == kind)]
        exact = [r for r in rows if normalize_title(title) in aliases(r)]
        if len(exact) == 1 and result.get("total_pages", 1) <= 1 and not force:
            return await self.resolve(exact[0], progress)
        if not rows:
            self.stage = "title"
            return {"message": f"没有找到与《{title}》匹配的 TMDB 条目，请补充或更正片名和年份。"}
        return self.menu("media", exact + [r for r in rows if r not in exact], "请核对作品、年份和类型。")

    async def resolve(self, row, progress):
        detail = await self.agent.tmdb.detail(row["type"], row["id"])
        if (detail["type"], detail["id"]) != (row["type"], row["id"]):
            raise Problem("TMDB 作品信息已变化，请重新选择", 409)
        self.media = detail
        return await self.seasons(progress)

    async def seasons(self, progress):
        self.stage = "season"
        self.options, self.visible, self.resources, self.versions = [], {}, [], []
        if self.media["type"] == "tv":
            rows = self.media.get("seasons", [])
            regular = [s for s in rows if s["number"] > 0]
            if self.criteria.get("season") is None and len(regular) == 1:
                self.criteria["season"] = regular[0]["number"]
            selected = next((r for r in rows if r["number"] == self.criteria.get("season")), None)
            if not selected:
                if not rows:
                    return {"message": "TMDB 没有可核对的季数，请换一部作品。", "media": True}
                return self.menu("season", rows, f"《{media_label(self.media)}》要哪一季？")
            if selected.get("episodes") and any(e > selected["episodes"] for e in self.criteria.get("episodes", [])):
                return {"message": "指定集数超出该季的集数，请重新指定。", "media": True}
        elif self.criteria.get("season") is not None or self.criteria.get("episodes"):
            return {"message": "电影不支持指定季集，请更换作品。", "media": True}
        if self.link:
            return await self.prepare(self.link, progress)
        return await self.find_resources(progress)

    async def find_resources(self, progress):
        self.resources, self.versions, self.visible, self.options = [], [], {}, []
        self.stage, self.selected = "version", None
        settings = self.agent.store.settings()
        sources = settings["enabled_search_sources"]
        home = bool(self.media)
        if source := required_source(self.criteria):
            if source not in sources:
                return {"message": "指定的来源已停用，请在设置中启用，或更改来源条件。"}
            sources = [source]
        if not sources and not home:
            return {"message": "没有启用的搜索来源。请在设置中选择来源，或粘贴磁力和 115 分享。"}
        payload = {"query": self.criteria["title"], "sources": sources,
                   "use_tmdb": bool(self.media), "include_home": home}
        if self.media:
            payload["media"] = {"id": self.media["id"], "type": self.media["type"],
                                "season_number": self.criteria.get("season")}
        progress(f"正在搜索 {len(sources)} 个实时来源" + ("和首页索引" if home else ""))
        job = await self.agent.search(payload)
        self.resources = job["results"]
        failures = {e["provider"] for e in job["events"] if e.get("provider") and e.get("error")}
        self.warning = "" if self.media else "TMDB 尚未配置，只能按片名搜索和手动入库。"
        if failures:
            self.warning += "部分来源未完成搜索（" + "、".join(sorted(failures)) + "），已保留其他结果。"
        return await self.compare(progress)

    async def compare(self, progress):
        progress(f"正在比较 {len(self.resources)} 个资源的版本和文件条件")
        self.versions = rank(self.resources, self.media, self.criteria)
        if not self.versions:
            self.visible, self.options = {}, []
            return {"message": self.warning + "没有找到满足条件的版本。可以更改年份、来源或放宽画质和大小限制。",
                    "media": bool(self.media)}
        best = self.versions[0]
        if self.ingest and best["safe"]:
            self.stage, self.options, self.visible = "version", [], {}
            return await self.prepare(best, progress)
        message = f"找到 {len(self.versions)} 个版本。请选择一个预览文件。"
        if self.ingest and not best["safe"]:
            message = "请先核对版本或合集范围，再选择要预览的资源。"
        return self.menu("version", self.versions, self.warning + message)

    def unavailable(self, row, exc):
        result = {"message": clean(exc.message, 350), "versions": bool(self.versions),
                  "media": bool(self.media), "retry": self.selected is row and bool(self.media or self.link)}
        if row["kind"] == "share" and result["retry"]:
            self.password_required = result["password_required"] = True
            result["message"] += " 如需提取码，可以回复「提取码 xxxx」。"
        # Only hand off a whole resource when the user did not request a subset.
        if self.criteria.get("season") is None and not self.criteria.get("episodes"):
            result["manual"] = {k: row.get(k) for k in (
                "key", "kind", "title", "link", "password", "resolution", "sources")}
            if self.media:
                result["manual"]["media"] = {"type": self.media["type"], "id": self.media["id"]}
            result["message"] += " 手动入库可能处理整包，请核对范围。"
        return result

    async def prepare(self, row, progress):
        self.password_required = False
        self.selected = row
        if not self.media:
            return self.unavailable(row, Problem("请先关联 TMDB 作品，或使用手动入库。"))
        try:
            self.target = await self.destination(progress)
            progress("正在读取磁力文件清单" if row["kind"] == "magnet" else "正在展开 115 分享目录")
            self.prepared = await self.agent.preview.prepare(row, self.media, self.criteria, progress)
        except Problem as exc:
            return self.unavailable(row, exc)
        self.draft_id, self.revision = uuid.uuid4().hex, 1
        return self.review()

    def category(self):
        if self.criteria.get("media_type") == "anime" or (
            self.media["type"] == "tv" and 16 in self.media.get("genre_ids", [])
        ):
            return "anime"
        return self.media["type"]

    def target_key(self):
        return "agent_last_" + self.category()

    async def destination(self, progress):
        progress("正在核对可用的分类目录")
        settings = self.agent.store.settings()
        root = settings["media_root"]
        requested = self.criteria.get("directory")
        category = self.category()
        if not requested:
            saved = settings.get(self.target_key()) or (settings["anime_target"] if category == "anime" else "")
            if saved:
                try:
                    return await self.agent.directory(saved)
                except Problem:
                    pass
        name = requested or CATEGORIES[category]
        try:
            parents = [root]
            rows = await self.agent.openlist.entries(root, refresh=False)
            if requested and name != CATEGORIES[category]:
                if any(r.get("is_dir") and r["name"] == CATEGORIES[category] for r in rows):
                    parents.append(str(PurePosixPath(root) / CATEGORIES[category]))
            for parent in parents:
                if parent != root:
                    rows = await self.agent.openlist.entries(parent, refresh=False)
                if any(r.get("is_dir") and r["name"] == name for r in rows):
                    return target_path(str(PurePosixPath(parent) / name), root)
        except Problem:
            pass
        return ""

    def card(self):
        row, plan = self.selected, self.prepared
        poster = self.media.get("poster") or ""
        return {"id": self.draft_id, "revision": self.revision, "title": media_label(self.media),
                "original_title": clean(self.media.get("original_title")),
                "poster": poster if poster.startswith("/api/v1/tmdb/images/") else None,
                "year": self.media.get("year"), "media_type": self.media["type"], "media_id": self.media["id"],
                "season": self.criteria.get("season"), "resource": clean(row["title"]),
                "kind": row["kind"], "size": plan["size"], "zh": plan["zh"],
                "reason": row.get("reason", "使用你提供的链接"), "target": self.target, "naming": plan["naming"]}

    def review(self):
        note = "请核对文件和目录，点击「确认入库」后才会创建任务。"
        if not self.target:
            note = "没有匹配到分类目录，请先选择保存位置。"
        elif self.prepared["naming"]["errors"]:
            note = "有文件需要调整，请先核对命名和季集。"
        return {"message": self.warning + note, "draft": self.card(), "versions": bool(self.versions), "media": True}

    async def status(self, title):
        if self.last_task and not title:
            rows = [self.agent.store.task(self.last_task)]
        else:
            rows = await blocking(self.agent.store.tasks)
            if title:
                name = normalize_title(title)
                rows = [r for r in rows if name in normalize_title(r["payload"].get("title", ""))
                        or name in aliases((r["payload"].get("naming") or {}).get("media") or {})]
        tasks = [{"id": r["id"], "title": clean(r["payload"].get("title")) or "入库任务", "state": r["state"],
                  "progress": r["progress"], "error": clean(r["error"])} for r in rows[:5]]
        return {"message": "以下是当前任务进度。" if tasks else "没有找到相关入库任务。", "tasks": tasks}
