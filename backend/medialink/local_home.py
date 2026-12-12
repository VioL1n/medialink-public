"""Build MediaLink's recently updated titles and their private resource references.

Reserve separate TMDB lookup budgets, then merge releases by verified media identity.
Rank recent releases by audience and chart evidence. Keep live searches out of the private index.
"""

import asyncio
import json
import re
import time
from collections import Counter, deque
from datetime import datetime, timezone
from itertools import islice

from .anime import MIKAN_TIME, release_episode, release_resolution
from .core import Problem, blocking
from .douban import DOUBAN_KEY
from .home import LOCAL_KEY, RESOURCE_INDEX_KEY, SECTION_SIZE, base_title, link_tmdb
from .home_charts import load_charts
from .home_ranking import blend, release_score, spotlight, supplements
from .home_resources import RESOURCE_WINDOW
from .naming import EXPLICIT_EPISODE, check_episode, episode_info, season_numbers
from .search_jobs import QUALITY_ORDER
from .sources import resolution
from .tmdb import TMDB, normalize_title

FEATURED_WINDOW = 7 * 86400
# A busy day of television releases must not monopolize the lookup budget.
LINK_QUOTAS = {"movie": 80, "tv": 50, "anime": 30}
MAX_LINKED = sum(LINK_QUOTAS.values())
# Beyond the normal lookup budget, only inspect exact cache keys for recent releases.
MAX_CACHED_PER_KIND = 160
MAX_CONSECUTIVE_FAILURES = 4
RECENT_YEARS = 3
MIN_RATING, RATED_VOTES = 6, 20
# TMDB popularity tends to undervalue Chinese titles, so curated channel posts get a
# lower floor than titles seen only on YTS, EZTV or Mikan.
POPULARITY_TIERS = (20, 10, 5, 3)
# Long-running shows seen only on EZTV need an audience; this skips daytime TV that started decades ago.
ESTABLISHED_VOTES = 100
ANIMATION = 16
# Exclude news, reality, soap and talk shows from the drama selection.
HIDDEN_GENRES = {10763, 10764, 10766, 10767}
ANIME_ORIGINS, ANIME_LANGUAGES = {"JP", "CN", "KR"}, {"ja", "zh", "ko"}
# Mikan feeds are read for the most recently updated shows, at most this often unless the show updates again.
MIKAN_FEED_TTL = 6 * 3600
# Mikan serializes all requests and waits three seconds between them.
MIKAN_FEED_BUDGET = 4
MIKAN_REFRESH_SECONDS = 16
MIKAN_FAILURE_LIMIT = 2
SECTIONS = (("movie", "最近更新的电影"), ("tv", "最近更新的剧集"), ("anime", "最近更新的动漫"))
# TMDB leaves some series genres untranslated.
GENRES = {"Sci-Fi & Fantasy": "科幻", "War & Politics": "战争", "Action & Adventure": "动作冒险", "Kids": "儿童"}
COUNTRIES = {"CN": "大陆", "HK": "香港", "TW": "台湾", "US": "美国", "GB": "英国", "JP": "日本", "KR": "韩国",
             "FR": "法国", "DE": "德国", "IN": "印度", "TH": "泰国", "CA": "加拿大", "ES": "西班牙", "IT": "意大利",
             "AU": "澳大利亚", "RU": "俄罗斯"}
# Channel posts open with "🎬 片名 (2026) …" for films and "📺 片名 (2026) S01E16 …" or "… 第1季 更新至第7集"
# for series; some prefix the category, as in "📺 电视剧｜片名 (2023) …".
POST = re.compile(r"^\s*(?P<icon>🎬|📺)?\s*(?:(?P<category>电视剧|电影|动漫|动画|综艺|纪录片)\s*[｜|]\s*)?"
                  r"(?P<title>[^\n(（]{1,80}?)\s*[(（](?P<year>(?:19|20)\d{2})[)）](?P<rest>[^\n]*)")
EPISODE = re.compile(r"(?<![A-Za-z0-9])S(\d{1,2})E(\d{1,4})(?!\d)", re.I)
SEASON = re.compile(r"第\s*([零一二三四五六七八九十\d]{1,3})\s*季|(?<![A-Za-z0-9])S(\d{1,2})(?![\dE])", re.I)
NUMBER = re.compile(r"(?:更新至|第)\s*(\d{1,4})\s*[集话話]")
TOTAL = re.compile(r"全\s*(\d{1,4})\s*[集话話]")
TMDB_ID = re.compile(r"\{tmdbid-(\d{1,9})\}")
DIGITS = "零一二三四五六七八九"
CAM = re.compile(r"(?<![A-Za-z])(?:HD)?(?:CAM|TS|TC)(?:RIP)?(?![A-Za-z])|枪版", re.I)
DOLBY_VISION = re.compile(r"杜比视界|Dolby\s*Vision|(?<![A-Za-z])(?:DoVi|DV)(?![A-Za-z])", re.I)


def numeral(value):
    """Arabic or Chinese season numbers up to 99."""
    if value.isdigit():
        return int(value)
    tens, ten, ones = value.partition("十")
    try:
        return (DIGITS.index(tens or "一") * 10 + (DIGITS.index(ones) if ones else 0) if ten
                else DIGITS.index(value) if len(value) == 1 else None)
    except ValueError:
        return None


def parse_post(body):
    """Title, year and release details of a channel post, or None for posts in other formats such as ads.

    ``episode`` is ``(season, number)``; a season pack without an episode number has number 0.
    """
    first = next((line for line in (body or "").splitlines() if line.strip()), "")
    match = POST.match(first)
    title = re.sub(r"^[\W_]+", "", match["title"]).strip() if match else ""
    if not title:
        return None
    rest = match["rest"]
    episode, total, tmdb_id = EPISODE.search(rest), TOTAL.search(rest), TMDB_ID.search(rest)
    season, number = SEASON.search(rest), NUMBER.search(rest)
    season = (numeral(season[1]) if season[1] else int(season[2])) if season else None
    if episode:
        season = int(episode[1])
        episode = (season, int(episode[2]))
    elif number or season is not None:
        episode = (1 if season is None else season, int(number[1]) if number else 0)
    if episode or total or match["icon"] == "📺" or match["category"] == "电视剧":
        kind = "tv"
    else:
        kind = "movie" if match["icon"] == "🎬" or match["category"] == "电影" else None
    return {"title": title[:80], "year": int(match["year"]), "kind": kind, "episode": episode,
            "total": int(total[1]) if total else None, "tmdb_id": (int(tmdb_id[1]) or None) if tmdb_id else None,
            "season": season,
            "quality": resolution(rest), "dv": bool(DOLBY_VISION.search(rest)), "cam": bool(CAM.search(rest))}


def timestamp(value, zone=timezone.utc):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=zone)).timestamp()


def best(*qualities):
    return max(qualities, key=lambda quality: QUALITY_ORDER.get(quality or "", 0))


def entry(key, **values):
    return {"key": key, "title": None, "year": None, "kind": None, "media": None, "imdb": None, "tmdb_id": None,
            "time": 0, "magnets": set(), "shares": set(), "quality": None, "episode": None,
            "rating": None, "real": False, "anime": False, "curated": False, "releases": [], **values}


def merge(target, source):
    target["magnets"] |= source["magnets"]
    target["shares"] |= source["shares"]
    target["releases"].extend(source["releases"])
    target["time"] = max(target["time"], source["time"])
    target["quality"] = best(target["quality"], source["quality"])
    for key in ("real", "anime", "curated"):
        target[key] = target[key] or source[key]
    # Aggregate values here are for cheap eligibility checks only. The card uses
    # individual releases, so it cannot combine a previous season's pack and a new episode.
    if (source["episode"] or ()) > (target["episode"] or ()):
        target["episode"] = source["episode"]
    for key in ("rating", "tmdb_id", "imdb", "media", "title", "year"):
        target[key] = target[key] or source[key]


def telegram_entries(messages, since):
    """One entry per titled post group; each 115 share or magnet in a post counts once."""
    entries = {}
    for message in messages:
        published, post = timestamp(message["published"]), parse_post(message["body"])
        if not post or not message["resources"] or not published or published < since:
            continue
        # Keep films and series apart until both links have resolved to the same TMDB identity.
        key = f"tg:{normalize_title(base_title(post['title']))}:{post['year']}:{post['kind'] or 'any'}"
        if post["tmdb_id"]:
            key += f":{post['tmdb_id']}"
        if post["cam"] and key in entries:
            continue
        found = entry(key, title=post["title"], year=post["year"], kind=post["kind"], tmdb_id=post["tmdb_id"],
                      time=published, quality=post["quality"], real=not post["cam"],
                      episode=post["episode"], curated=True)
        for resource in message["resources"]:
            if post["cam"]:
                continue
            if resource["kind"] == "share":
                found["shares"].add(resource["key"])
            else:
                found["magnets"].add(resource["key"].removeprefix("magnet:").lower())
            found["releases"].append({
                "ref": {"source": "telegram", "channel_id": message.get("channel_id"),
                        "message_id": message.get("message_id"), "key": resource["key"]},
                "season": post["season"], "episode": (post["episode"] or (0, 0))[1] or None,
                "total": post["total"], "quality": post["quality"], "dv": post["dv"], "explicit": True,
            })
        if key in entries and entries[key]["real"]:
            merge(entries[key], found)
        else:
            entries[key] = found
    return entries


def release_entries(rows, mikan_seasons=None):
    """One entry per title of the torrents recorded from YTS, EZTV and Mikan."""
    entries = {}
    for row in rows:
        episode, season = row.get("episode"), row.get("season")
        source = row.get("source") or {"movie": "yts", "tv": "eztv", "anime": "mikan"}.get(row.get("kind"))
        title = row.get("title") or ""
        if source == "mikan" and season is None:
            # Older RSS rows only kept the episode. Recover OVA/SP (season 0) and
            # 2x11 from the original title before using the schedule's season.
            season, _, _, merged = episode_info(re.sub(r"[\\/]", " ", title) + ".mkv")
            if season is None:
                numbers = season_numbers(title)
                if merged and len(numbers) == 1:
                    season = next(iter(numbers))
                elif not numbers and not EXPLICIT_EPISODE.search(title):
                    season = (mikan_seasons or {}).get(row["item"])
        digest = row["hash"].lower()
        found = entry(row["item"], title=row.get("title"), year=row.get("year"), kind=row.get("kind"),
                      imdb=row["item"].removeprefix("imdb:") if row["item"].startswith("imdb:") else None,
                      time=row["published"], magnets={digest}, quality=row.get("quality"),
                      episode=(season if season is not None else 1, episode) if episode else None, rating=row.get("rating"),
                      real=True, anime=row["item"].startswith("mikan:"))
        found["releases"].append({
            "ref": {"source": source, "hash": digest}, "season": season, "episode": episode or None,
            "total": None, "quality": row.get("quality"), "dv": source != "yts" and bool(DOLBY_VISION.search(title)),
            "explicit": source != "mikan" or bool(EXPLICIT_EPISODE.search(title)),
        })
        if row["item"] in entries:
            merge(entries[row["item"]], found)
        else:
            entries[row["item"]] = found
    return entries


def worth_linking(found, year):
    """Cheap checks before any TMDB lookup, so obscure torrents and old reposts do not use up the budget."""
    if not (found["magnets"] or found["shares"]):
        return False
    if found["imdb"] and found["kind"] == "movie":
        if found["year"] and found["year"] <= year - RECENT_YEARS:
            return False
        if found["rating"]:
            return found["rating"] >= MIN_RATING
        # A new movie may not have an IMDb rating yet.
        return (found["year"] or 0) >= year - 1 and (
            len(found["magnets"]) >= 2 or QUALITY_ORDER.get(found["quality"], 0) >= QUALITY_ORDER["1080P"]
        )
    if found["imdb"]:
        # Episodes of watched shows come in several releases; one-off uploads are mostly niche.
        return len(found["magnets"]) >= 2
    return found["anime"] or not found["year"] or found["year"] > year - RECENT_YEARS or bool(found["episode"])


def votes_label(votes):
    # Only display vote counts for titles with a sufficient audience.
    return (f"{votes / 10000:.1f}万" if votes >= 10000 else str(votes)) if votes >= ESTABLISHED_VOTES else None


def progress_label(season, number, complete):
    if season is None:
        return None
    label = f"第{season}季" if season else "特别篇"
    if complete:
        return ("" if season == 1 else label) + f"全{number}集"
    if not number:
        return label
    return ("更新至" if season == 1 else label) + f"第{number}集"


def release_summary(found, media, detail):
    """Validate release numbering, then take badges only from the furthest confirmed episode."""
    seasons = {s["number"]: s.get("episodes") for s in detail.get("seasons") or []}
    regular = [n for n in seasons if n > 0]
    season_count = detail.get("season_count")
    refs, versions = [], []
    for release in found["releases"]:
        season, episode, total = release["season"], release["episode"], release["total"]
        if media["type"] != "tv":
            season = episode = total = None
        else:
            if season is None and (episode or total):
                if len(regular) == 1:
                    season = regular[0]
                elif not seasons and season_count == 1:
                    season = 1
            if episode:
                # "更新至第3集 全12集" describes a release and the season length, not a pack.
                total = None
            if season is not None:
                episode, _, error = check_episode(seasons, season, episode, release["explicit"])
                if (error or (seasons and season not in seasons)
                        or (not seasons and season_count and season > season_count)):
                    # Retain it for whole-series searches only, never invent a TMDB season.
                    season = episode = total = None
                elif total and seasons.get(season) and total != seasons[season]:
                    total = None
        refs.append({**release["ref"], "season": season, "episode": episode})
        position = (season if season is not None else -1, max(total or 0, episode or 0) if season is not None else 0)
        versions.append((position, release, bool(total)))
    position = max(p for p, _, _ in versions)
    current = [(release, pack) for p, release, pack in versions if p == position]
    quality = best(*(release["quality"] for release, _ in current))
    dv = any(release["dv"] and QUALITY_ORDER.get(release["quality"]) == QUALITY_ORDER.get(quality)
             for release, _ in current)
    status = progress_label(position[0] if position[0] >= 0 else None, position[1], any(pack for _, pack in current))
    return refs, status, quality, dv


def day(moment):
    return datetime.fromtimestamp(moment, MIKAN_TIME).date()


def rank(found):
    return day(found["time"]), bool(found["shares"]), found["time"]


def candidates(entries, year, full, *, overflow=None, priority=frozenset()):
    """Reserve slots for each kind, then lend unused slots to categories still short on titles."""
    def lookup_order(item):
        return not priority.isdisjoint(item["magnets"]), rank(item)

    pools = {kind: deque() for kind in LINK_QUOTAS}
    for item in sorted(entries, key=lookup_order, reverse=True):
        if worth_linking(item, year):
            kind = "anime" if item["anime"] else item["kind"] or "movie"
            pools[kind].append(item)
    spent = Counter()
    for _ in range(MAX_LINKED):
        available = [kind for kind, pool in pools.items() if pool]
        if not available:
            return
        short = [kind for kind in available if full[kind] < SECTION_SIZE]
        reserved = [kind for kind in short or available if spent[kind] < LINK_QUOTAS[kind]]
        kind = max(reserved or short or available, key=lambda k: rank(pools[k][0]))
        spent[kind] += 1
        yield pools[kind].popleft()
    if overflow is not None:
        for kind in ("movie", "tv"):
            overflow.extend(islice((item for item in pools[kind] if item["imdb"]), MAX_CACHED_PER_KIND))


class _CachedTMDB(TMDB):
    """Reuse the normal IMDb and detail parsers, never fetching missing or expired responses."""

    def __init__(self, store):
        self.store = store

    async def fetch(self, path, params=None, ttl=86400):
        key = "tmdb:" + path + ":" + json.dumps(params or {}, sort_keys=True, ensure_ascii=False)
        cached = await blocking(self.store.cached_metadata, key)
        if not cached or cached["expires"] <= time.time() or not isinstance(cached["data"], dict):
            # detail() handles a missing optional English response without losing the main one.
            raise Problem("没有可复用的 TMDB 缓存", 404)
        return self.envelope(cached)


def popularity_tier(found, detail):
    popularity = detail.get("popularity") or 0
    for tier, minimum in enumerate(POPULARITY_TIERS):
        if popularity >= minimum:
            return 0 if found["curated"] else tier
    return None


def eligible(found, media, detail, now):
    """Return the final section, priority tier and recency year, or None when filtered out."""
    if not found["real"] or not (found["magnets"] or found["shares"]):
        return None
    this_year = day(now).year
    aired = detail.get("last_air_date") if media["type"] == "tv" else None
    year = int(aired[:4]) if aired and aired[:4].isdigit() else detail.get("year")
    if not year or year <= this_year - RECENT_YEARS or year > this_year:
        return None
    if (detail.get("premiered") or "") > day(now).isoformat():
        return None
    rating, votes = detail.get("rating") or 0, detail.get("votes") or 0
    # New Chinese series often have only a handful of TMDB votes; their score is not meaningful yet.
    if votes >= RATED_VOTES and rating < MIN_RATING or HIDDEN_GENRES & set(detail.get("genre_ids") or []):
        return None
    tier = popularity_tier(found, detail)
    if tier is None:
        return None
    if (not found["curated"] and media["type"] == "tv" and votes < ESTABLISHED_VOTES
            and (detail.get("year") or 0) <= this_year - RECENT_YEARS):
        return None
    kind = "anime" if found["anime"] else section_kind(media["type"], detail)
    return kind, tier, year


def section_kind(media_type, detail):
    if ANIMATION in (detail.get("genre_ids") or []) and (
            detail.get("original_language") in ANIME_LANGUAGES
            or ANIME_ORIGINS.intersection(detail.get("countries") or [])):
        return "anime"
    return media_type


def card_metadata(media, detail, kind):
    countries = detail.get("countries") or []
    rating, votes = detail.get("rating") or 0, detail.get("votes") or 0
    original = detail.get("original_title")
    ratings = {"tmdb": round(rating, 1)} if rating and votes else {}
    return {
        "id": f"{media['type']}/{media['id']}", "detail": f"https://www.themoviedb.org/{media['type']}/{media['id']}",
        "kind": kind, "title": detail["title"],
        "english_title": detail.get("english_title") or (original if original != detail["title"] else None),
        "year": detail.get("year"), "popularity": detail.get("popularity") or 0,
        "tags": ([COUNTRIES[countries[0]]] if countries and countries[0] in COUNTRIES else [])
        + [GENRES.get(genre, genre) for genre in (detail.get("genres") or [])[:3]],
        "poster": detail.get("poster"), "backdrop": detail.get("backdrop"),
        "overview": (detail.get("overview") or "")[:600],
        "ratings": ratings, "heat": votes_label(votes), "media": media,
    }


def card(found, media, detail, kind, updated_year):
    refs, status, quality, dv = release_summary(found, media, detail)
    metadata = card_metadata(media, detail, kind)
    if found["rating"]:
        metadata["ratings"]["imdb"] = round(found["rating"], 1)
    return {
        **metadata, "updated_year": updated_year, "origins": sorted({ref["source"] for ref in refs}),
        "counts": {"magnet": len(found["magnets"]), "cloud": len(found["shares"]), "online": 0},
        "qualities": [label for label in ("4K" if quality == "2160P" else quality, "DV" if dv else None)
                      if label],
        "status": status, "updated": found["time"],
    }, refs


# Chart rows contain genre IDs, not translated genre names.
CHART_GENRES = {28: "动作", 12: "冒险", 16: "动画", 35: "喜剧", 80: "犯罪", 99: "纪录", 18: "剧情",
                10751: "家庭", 14: "奇幻", 27: "恐怖", 9648: "悬疑", 10749: "爱情", 878: "科幻",
                53: "惊悚", 10759: "动作冒险", 10765: "科幻", 10768: "战争"}


def search_candidates(groups, charts, today):
    """Never turn a rejected release, a future title or an unverified match into an indexed card."""
    pools = {key: [] for key, _ in SECTIONS}
    for key, item in charts.items():
        if key in groups or not item.get("poster") or HIDDEN_GENRES.intersection(item["genre_ids"]):
            continue
        if (item.get("rating") or 0) < MIN_RATING:
            continue
        kind = section_kind(item["type"], item)
        # Returning anime can have a very old premiere. Its regional list requires a recent airing.
        if item["year"] <= today.year - RECENT_YEARS and not (
                kind == "anime" and item["type"] == "tv" and item["regional_rank"]):
            continue
        # Chinese and Korean releases have smaller voting populations on TMDB.
        regional = item["regional_rank"] and item["regional_rank"] <= 8 and item["popularity"] >= 10
        if item["votes"] < (5 if regional else RATED_VOTES):
            continue
        pools[kind].append(item)
    return pools


def search_card(item, kind):
    media = {"type": item["type"], "id": item["id"]}
    genres = [CHART_GENRES[g] for g in item["genre_ids"] if g in CHART_GENRES]
    metadata = card_metadata(media, {**item, "genres": genres}, kind)
    return {**metadata, "search_only": True, "origins": ["tmdb"], "qualities": [],
            "counts": {"magnet": 0, "cloud": 0, "online": 0}}


def build_page(groups, charts, now, errors):
    cards, resource_index, tiers = [], {}, {}
    today = day(now)
    ranked = [group for group in groups.values() if group[3]]
    if charts:
        def score(group):
            found, media, detail, place = group
            signal = charts.get((media["type"], media["id"]), {})
            age = today.year - (detail.get("year") or today.year) if place[0] == "tv" else 0
            return release_score(found, detail, signal, now, series_age=age), rank(found)
        ranked.sort(key=score, reverse=True)
    else:
        # During chart outages retain the original, resource-only tier and freshness order.
        ranked.sort(key=lambda group: (-group[3][1], *rank(group[0])), reverse=True)
    for found, media, detail, (kind, tier, updated_year) in ranked:
        shown, refs = card(found, media, detail, kind, updated_year)
        cards.append(shown)
        resource_index[shown["id"]] = refs
        tiers[shown["id"]] = tier

    pools = search_candidates(groups, charts, today)
    sections, films = [], []
    for kind, title in SECTIONS:
        indexed = [item for item in cards if item["kind"] == kind]
        if not indexed:
            continue
        extra = [search_card(item, kind) for item in supplements(kind, pools[kind], len(indexed))]
        if kind == "movie":
            films = extra
        sections.append({"key": kind, "title": title, "items": blend(indexed, extra)})
    recent = [item for item in cards if item["updated"] >= now - FEATURED_WINDOW]
    if not charts:
        recent.sort(key=lambda item: (-tiers[item["id"]], item["kind"] == "movie", item["popularity"]),
                    reverse=True)
    featured = spotlight(recent, films) if charts else [item for item in recent if item["backdrop"]][:3]
    return {"featured": featured, "sections": sections, "errors": list(dict.fromkeys(errors)),
            "origin": "local", "resource_index": resource_index}


class LocalHome:
    def __init__(self, store, tmdb, yts, eztv, anime):
        self.store, self.tmdb, self.yts, self.eztv, self.anime = store, tmdb, yts, eztv, anime

    def previous_hits(self):
        """Recheck first-page hits within the normal budget even after their detail cache expires."""
        page = self.store.cached_metadata(LOCAL_KEY)
        index = self.store.cached_metadata(RESOURCE_INDEX_KEY)
        if not page or not index or page["updated"] != index["updated"]:
            return set()
        return {
            ref["hash"] for section in page["data"].get("sections", [])
            for card in section["items"][:SECTION_SIZE]
            for ref in index["data"].get(card["id"], [])
            if ref.get("source") in {"yts", "eztv"} and ref.get("hash")
        }

    async def expanded_candidates(self, entries, year, full, *, priority=frozenset()):
        """Keep the regular quotas intact and recover titles crowded out by newer uploads."""
        overflow = []
        for item in candidates(entries, year, full, overflow=overflow, priority=priority):
            yield item, None
        cache = _CachedTMDB(self.store)
        since = time.time() - RESOURCE_WINDOW
        for item in overflow:
            if item["time"] < since:
                continue
            try:
                media = await cache.find_imdb(item["imdb"])
                if not media or media["type"] != item["kind"]:
                    continue
                detail = await cache.detail(media["type"], media["id"])
                if media["type"] == "movie" and detail.get("imdb_id") and detail["imdb_id"] != item["imdb"]:
                    continue
            except Problem:
                continue
            yield item, (media, detail)

    async def mikan_rows(self, items, since, errors, *, deadline=None):
        """Spend the RSS budget on distinct missing or changed feeds before periodic rechecks."""
        rows, mikan = [], self.anime.mikan
        loop = asyncio.get_running_loop()
        if deadline is None:
            deadline = loop.time() + MIKAN_REFRESH_SECONDS
        seen, missing, expired = set(), [], []
        base = mikan.base()
        for item in sorted(items, key=lambda item: item["updated"], reverse=True):
            if loop.time() >= deadline:
                break
            if item["id"] in seen:
                continue
            seen.add(item["id"])
            key = f"home:mikan:{base}:{item['id']}"
            cached = await blocking(self.store.cached_metadata, key)
            if not cached or cached["data"].get("updated") != item["updated"]:
                missing.append((item, key))
                if len(missing) == MIKAN_FEED_BUDGET:
                    break
            elif cached["expires"] <= time.time():
                expired.append((item, key))
        failures = 0
        for item, key in (missing + expired)[:MIKAN_FEED_BUDGET]:
            if loop.time() >= deadline:
                break
            try:
                async with asyncio.timeout_at(deadline):
                    releases = await mikan.feed(item["id"])
            except TimeoutError:
                errors.append("蜜柑计划请求超时")
                break
            except Problem as exc:
                errors.append(exc.message)
                failures += 1
                if exc.code in (401, 403, 429) or failures >= MIKAN_FAILURE_LIMIT:
                    break
                continue
            failures = 0
            for release in releases:
                published = timestamp(release["published"])
                if published and published >= since:
                    rows.append({"hash": release["hash"], "item": f"mikan:{item['id']}", "published": published,
                                 "source": "mikan", "title": release["title"], "kind": "anime",
                                 "quality": release_resolution(release["title"]),
                                 "episode": release_episode(release["title"])})
            await blocking(self.store.cache_metadata, key, {"updated": item["updated"]}, MIKAN_FEED_TTL)
        return rows

    async def search(self, found):
        """Link a channel title by name; a 🎬 post may still be a series, so films fall back to either kind."""
        item = {"title": found["title"], "year": found["year"], "kind": found["kind"] or "any"}
        key = f"home:tmdb:{normalize_title(base_title(found['title']))}:{found['year']}:"
        media = await link_tmdb(self.store, self.tmdb, key + item["kind"], item, True)
        if not media and found["kind"] == "movie":
            media = await link_tmdb(self.store, self.tmdb, key + "any", {**item, "kind": "any"}, True)
        return media

    async def resolve(self, found):
        """TMDB link and details of an entry, or None when it cannot be linked."""
        try:
            media = found["media"] or (await self.tmdb.find_imdb(found["imdb"]) if found["imdb"] else None)
            if not media and found["anime"]:
                # A cached RSS release can outlive its schedule. Do not submit a raw
                # release filename (with group names and codes) to TMDB as a title.
                cached = await blocking(self.store.cached_metadata, found["key"].replace("mikan:", "mikan:tmdb:", 1))
                media = cached["data"].get("media") if cached and cached["expires"] > time.time() else None
                if not media:
                    return None
            if not media and found["tmdb_id"]:
                guess = {"type": "tv" if found["kind"] == "tv" else "movie", "id": found["tmdb_id"]}
                try:
                    detail = await self.tmdb.detail(guess["type"], guess["id"])
                except Problem as exc:
                    if exc.code != 404:
                        raise
                    detail = {}
                names = {normalize_title(detail.get(key)) for key in
                         ("title", "chinese_title", "english_title", "original_title") if detail.get(key)}
                # The tag does not say whether the ID is a film or a series; trust it only when the title agrees.
                if normalize_title(base_title(found["title"])) in names:
                    return guess, detail
            if not media and found["title"] and not found["imdb"]:
                media = await self.search(found)
            return (media, await self.tmdb.detail(media["type"], media["id"])) if media else None
        except Problem as exc:
            if exc.code == 404:
                return None
            raise

    async def anime_releases(self, since):
        items, errors = [], []
        deadline = asyncio.get_running_loop().time() + MIKAN_REFRESH_SECONDS
        try:
            async with asyncio.timeout_at(deadline):
                schedule = await self.anime.schedule()
            if schedule.get("error"):
                errors.append(schedule["error"])
            items = [item for weekday in schedule["days"] for item in weekday["items"] if item.get("media")
                     and item.get("updated") and (timestamp(item["updated"], MIKAN_TIME) or 0) >= since]
            return items, await self.mikan_rows(items, since, errors, deadline=deadline), errors
        except Problem as exc:
            errors.append(exc.message)
        except TimeoutError:
            errors.append("蜜柑计划请求超时")
        return items, [], errors

    async def collect(self, since):
        async def latest(feed, name):
            try:
                return await feed.latest(), []
            except Problem as exc:
                return [], [exc.message]
            except TimeoutError:
                return [], [f"{name} 请求超时"]

        yts, eztv, mikan = await asyncio.gather(
            latest(self.yts, "YTS"), latest(self.eztv, "EZTV"), self.anime_releases(since),
        )
        anime, rows, errors = mikan
        rows = yts[0] + eztv[0] + rows
        errors = yts[1] + eztv[1] + errors
        await blocking(self.store.record_releases, rows, since)
        entries = telegram_entries(await blocking(self.store.recent_messages), since)
        seasons = {}
        for item in anime:
            numbers = season_numbers(item["title"])
            if len(numbers) == 1:
                seasons[f"mikan:{item['id']}"] = next(iter(numbers))
        entries.update(release_entries(await blocking(self.store.recent_releases, since), seasons))
        for item in anime:
            found = entries.get(f"mikan:{item['id']}")
            if found:
                # A schedule change queues an RSS read. Only confirmed releases advance the card.
                found["media"] = item["media"]
        return entries, errors

    async def home(self):
        now = time.time()
        entries, errors = await self.collect(now - RESOURCE_WINDOW)
        groups, full = {}, Counter()
        failures = 0
        priority = await blocking(self.previous_hits) if len(entries) > MAX_LINKED else set()
        async for found, cached in self.expanded_candidates(entries.values(), day(now).year, full, priority=priority):
            try:
                resolved = cached or await self.resolve(found)
            except (Problem, TimeoutError) as exc:
                if isinstance(exc, Problem):
                    if exc.code in (401, 403, 429) or "凭据" in exc.message:
                        raise
                    errors.append(exc.message)
                else:
                    errors.append("部分 TMDB 资料请求超时")
                # One bad title is skippable. During an outage, retain the old snapshot
                # instead of waiting for up to 160 timeouts or publishing a partial index.
                if isinstance(exc, TimeoutError) or exc.code >= 500:
                    failures += 1
                    if failures >= MAX_CONSECUTIVE_FAILURES:
                        raise Problem("TMDB 资料连续请求失败，请稍后重试", 502) from exc
                else:
                    failures = 0
                continue
            failures = 0
            if not resolved:
                continue
            media, detail = resolved
            group = (media["type"], media["id"])
            if group in groups:
                previous, _, _, old_place = groups[group]
                if old_place and old_place[1] == 0:
                    full[old_place[0]] -= 1
                merge(previous, found)
                found = previous
            place = eligible(found, media, detail, now)
            if place and place[1] == 0:
                full[place[0]] += 1
            groups[group] = (found, media, detail, place)
        if not any(place for _, _, _, place in groups.values()) and errors:
            raise Problem("；".join(dict.fromkeys(errors)), 502)
        # The Douban page supplies its own rankings. TMDB charts are used for the local fallback.
        charts = {}
        if groups and not await blocking(self.store.cached_metadata, DOUBAN_KEY):
            charts = await load_charts(self.tmdb, day(now))
        return build_page(groups, charts, now, errors)
