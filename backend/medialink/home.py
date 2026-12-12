"""Independent Douban recommendations and local release index."""

import asyncio
import re
import time

from .core import Problem, blocking
from .douban import DOUBAN_KEY, douban_page
from .tmdb import normalize_title

REFRESH_SECONDS = 30 * 60
RETRY_SECONDS = 5 * 60
TICK_SECONDS = 60
LOCAL_KEY = "home:local"
RESOURCE_INDEX_KEY = "home:resource_index"
LOCAL_RANKING_VERSION = 1
SECTION_SIZE = 12
LOCAL_MESSAGE = "自建首页结合近期资源、TMDB 周榜和地区热度选片"
DOUBAN_MESSAGE = "按豆瓣热门榜单选片，最近更新按本地资源收录时间排列"
SOURCE_KEYS = {"local": LOCAL_KEY, "douban": DOUBAN_KEY}
SOURCE_LABELS = {"local": "本地索引", "douban": "豆瓣榜单"}
LOCAL_TIMEOUT_MESSAGE = "首页资源整理超时，请检查代理或稍后重试"
MATCH_TTL, MISS_TTL = 30 * 86400, 86400
# Titles that only have trailers are left off the homepage.
HIDDEN_STATUSES = {"预告"}
SEASON = re.compile(r"\s*(?:第[一二三四五六七八九十百\d]+(?:[季部期]|クール)|年番\d*|\d+(?:st|nd|rd|th)\s*Season|Season\s*\d+"
                    r"|S\d{1,2})\s*$", re.I)


def base_title(title):
    return SEASON.sub("", title).strip() or title


def match_tmdb(item, candidates):
    """Pick the TMDB summary whose title matches exactly and whose year is plausible."""
    kinds = {"movie": {"movie"}, "tv": {"tv"}}.get(item["kind"], {"movie", "tv"})
    wanted = {normalize_title(value) for value in (item["title"], base_title(item["title"]),
                                                   item.get("english_title")) if value} - {""}
    # Other names (bgm.tv aliases) may be short abbreviations; single characters are too ambiguous.
    wanted |= {value for name in item.get("names", ()) for value in map(normalize_title, (name, base_title(name)))
               if len(value) > 1}
    year, found = item.get("year"), []
    for candidate in candidates:
        if candidate.get("type") not in kinds:
            continue
        names = {normalize_title(candidate.get(key)) for key in
                 ("title", "chinese_title", "english_title", "original_title") if candidate.get(key)}
        if not wanted & names:
            continue
        dated = candidate.get("year")
        if year and dated:
            # A later season of a show is dated by the season, not the first air date.
            if dated > year + 1 or (candidate["type"] == "movie" and dated < year - 1):
                continue
        found.append(candidate)
    if not found:
        return None
    # Remakes share the original's title: the closest year wins, an undated entry counts as a year off.
    distances = {(c["type"], c["id"]): abs(c["year"] - year) if year and c.get("year") else 1
                 for c in found}
    closest = min(distances.values())
    matches = [key for key, distance in distances.items() if distance == closest]
    if len(matches) != 1:
        return None
    kind, media_id = matches[0]
    return {"type": kind, "id": media_id}


async def search_tmdb(tmdb, item, queries):
    for query in dict.fromkeys(base_title(q) for q in queries if q):
        match = match_tmdb(item, (await tmdb.search(query))["items"])
        if match:
            return match
    return None


async def link_tmdb(store, tmdb, key, item, network, names=None, version=1):
    """Cached TMDB link for a listed title; without network only cached links are used.

    `names` lazily supplies other names of the title (original name first) for when its own titles miss;
    misses cached before `version` are searched again.
    """
    cached = await blocking(store.cached_metadata, key)
    if cached and cached["expires"] > time.time() and (cached["data"].get("media")
                                                         or cached["data"].get("version", 1) >= version):
        return cached["data"].get("media")
    if not network:
        return None
    tried = [item["title"], item.get("english_title")]
    match, searched = await search_tmdb(tmdb, item, tried), version
    if not match and names:
        try:
            others = await names()
        except Problem:
            # Retry the other names on the next pass.
            others, searched = [], 1
        tried = {normalize_title(base_title(q)) for q in tried if q}
        if others:
            item = {**item, "names": others}
            match = await search_tmdb(tmdb, item, [q for q in others
                                                   if normalize_title(base_title(q)) not in tried][:2])
    await blocking(store.cache_metadata, key, {"media": match, "version": searched},
                   MATCH_TTL if match else MISS_TTL)
    return match


def visible(item):
    counts = item.get("counts") or {}
    return item.get("status") not in HIDDEN_STATUSES and (counts.get("magnet") or counts.get("cloud"))


def public_sections(data, *, allow_search=True):
    def listed(item):
        if visible(item):
            return True
        if data.get("origin") != "local" or item.get("search_only") is not True:
            return False
        # Douban subjects have their own details even when live providers are disabled.
        return item.get("origins") == ["douban"] or (
            allow_search and item.get("media") and item.get("origins") == ["tmdb"]
        )

    result = []
    for section in data.get("sections", []):
        items = [item for item in section["items"] if listed(item)]
        if items:
            result.append({**section, "items": items[:SECTION_SIZE], "more_items": items[SECTION_SIZE:]})
    return result


class HomeFeed:
    """Refresh each source independently so a failed fetch does not block the other."""

    def __init__(self, store, local, douban=None):
        self.store, self.local = store, local
        self.douban = douban
        self.lock = asyncio.Lock()
        self.wakeup = asyncio.Event()
        self.error = None
        self.retry_after = {}
        self.stopped = False
        self.failures = {}
        self.dirty = set()
        self.revision = dict.fromkeys(SOURCE_KEYS, 0)

    def active_sources(self):
        return ("douban", "local") if self.douban else ("local",)

    @property
    def retry_at(self):
        return min(self.retry_after.values(), default=0)

    def invalidate(self, source=None):
        if source is None or source in self.active_sources():
            self.error = None
        for name in ([source] if source else self.revision):
            self.revision[name] += 1
            self.failures.pop(name, None)
            self.retry_after.pop(name, None)
            self.dirty.add(name)
        self.wakeup.set()

    async def cached(self, source):
        return await blocking(self.store.cached_metadata, SOURCE_KEYS[source])

    async def feed(self):
        names = self.active_sources()
        snapshots = {}
        warnings = []
        for name in names:
            cached = await self.cached(name)
            if cached:
                snapshots[name] = cached
                warnings.extend(cached["data"].get("errors", []))
            if len(names) > 1 and name in self.failures:
                fallback = "，保留上次内容" if cached else ""
                warnings.append(f"{SOURCE_LABELS[name]}更新失败{fallback}：{self.failures[name]}")
        data = snapshots.get("local", {}).get("data", {})
        if "douban" in snapshots:
            data = douban_page(snapshots["douban"]["data"], data)
        message = DOUBAN_MESSAGE if "douban" in snapshots else LOCAL_MESSAGE
        updates = {name: snapshot["updated"] for name, snapshot in snapshots.items()}
        stale = (any(name in self.failures or updated < time.time() - 2 * REFRESH_SECONDS
                     for name, updated in updates.items())
                 or any(section.get("stale") for section in data.get("sections", [])))
        # Empty snapshots count as ready. Retries in backoff should not keep clients polling.
        pending = any(
            (name in self.dirty or name not in snapshots)
            and self.retry_after.get(name, 0) <= time.time()
            for name in names
        )
        allow_search = bool(self.store.settings()["enabled_search_sources"])
        featured = [c for c in data.get("featured", []) if allow_search or not c.get("search_only")
                    or "douban" in snapshots]
        return {
            "source": "local", "status": "ready", "message": message, "error": self.error,
            "warnings": list(dict.fromkeys(warnings)), "source_updates": updates,
            "updated": updates.get("douban") or max(updates.values(), default=None),
            "refreshing": self.lock.locked(), "pending": pending,
            "stale": stale, "featured": featured, "sections": public_sections(data, allow_search=allow_search),
        }

    async def refresh_source(self, name, force):
        revision = self.revision[name]
        cached = await self.cached(name)
        if (cached and not force and name not in self.dirty and name not in self.failures
                and cached["updated"] > time.time() - REFRESH_SECONDS
                and (name != "local" or cached["data"].get("ranking_version") == LOCAL_RANKING_VERSION)):
            return None
        try:
            if name == "douban":
                data = await self.douban.home(cached["data"] if cached else {})
            else:
                data = await self.local.home()
        except TimeoutError:
            if name == "douban":
                return Problem("豆瓣请求超时", 502)
            return Problem(LOCAL_TIMEOUT_MESSAGE, 502)
        except Problem as exc:
            return exc
        if revision != self.revision[name]:
            return None
        if name == "douban":
            await blocking(self.store.cache_metadata, DOUBAN_KEY, data, REFRESH_SECONDS)
        else:
            # Never put private channel references, resource keys or hashes on the public feed.
            public = {k: v for k, v in data.items() if k != "resource_index"}
            await blocking(self.store.cache_metadata_batch, {
                LOCAL_KEY: {**public, "indexed": True, "ranking_version": LOCAL_RANKING_VERSION},
                RESOURCE_INDEX_KEY: data.get("resource_index", {}),
            }, REFRESH_SECONDS)
        if revision == self.revision[name]:
            self.dirty.discard(name)
        return None

    async def refresh(self, force=False, *, scheduled=False):
        # Concurrent explicit refreshes share one pass instead of queueing full rebuilds.
        # A woken scheduler must re-check revisions after an obsolete manual pass.
        if not scheduled and self.lock.locked():
            async with self.lock:
                return
        async with self.lock:
            active = self.active_sources()
            names = [name for name in active if not scheduled or self.retry_after.get(name, 0) <= time.time()]
            if not names:
                return
            revisions = self.revision.copy()
            results = await asyncio.gather(*(self.refresh_source(name, force) for name in names))
            failures = []
            for name, result in zip(names, results):
                if self.revision[name] != revisions[name]:
                    continue
                if result is not None:
                    failures.append(result)
                    self.failures[name] = result.message
                    self.retry_after[name] = time.time() + RETRY_SECONDS
                else:
                    self.failures.pop(name, None)
                    self.retry_after.pop(name, None)
            self.error = None
            if failures and all(name in self.failures for name in active):
                self.error = "；".join(dict.fromkeys(self.failures[name] for name in active))
                raise Problem(self.error, failures[0].code)

    async def run(self):
        while not self.stopped:
            self.wakeup.clear()
            try:
                await self.refresh(scheduled=True)
            except Problem:
                pass
            if not self.stopped:
                try:
                    await asyncio.wait_for(self.wakeup.wait(), timeout=TICK_SECONDS)
                except TimeoutError:
                    pass
