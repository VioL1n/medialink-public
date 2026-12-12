"""Douban discovery lists. A subject is independently displayable without a TMDB identity."""

import asyncio
import json
import re
import time
from collections import Counter, OrderedDict

import httpx

from .core import Problem
from .tmdb import normalize_title, text

DOUBAN_KEY = "home:douban"
API = "https://m.douban.com/rexxar/api/v2/subject/recent_hot"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Referer": "https://movie.douban.com/",
}
# The TV endpoint silently returns variety shows for some invalid categories. Check its reply.
LISTS = {
    "movie": ("热门电影", "movie", "热门", "全部"),
    "tv": ("热门剧集", "tv", "tv", "tv"),
    "anime": ("热门动漫", "tv", "tv", "tv_animation"),
    "show": ("热门综艺", "tv", "show", "show"),
}
LIMIT = 40
MAX_LIST = 512 * 1024
POSTER = re.compile(r"https://(img[0-9]?)\.doubanio\.com/view/photo/m_ratio_poster/public/(p[0-9]{1,16}\.jpg)")
MAX_IMAGE = 2 * 1024 * 1024
IMAGE_BUDGET = 24 * 1024 * 1024


async def download(client, url, mime, limit, params=None):
    """Bound the decoded response, including chunked and compressed upstream data."""
    async with client.stream("GET", url, params=params) as response:
        response.raise_for_status()
        if response.headers.get("content-type", "").split(";")[0].strip().lower() != mime:
            raise ValueError("unexpected Douban content type")
        buf = bytearray()
        async for chunk in response.aiter_bytes():
            if len(buf) + len(chunk) > limit:
                raise ValueError("oversized Douban response")
            buf.extend(chunk)
        return bytes(buf)


def parse_item(row, kind):
    if not isinstance(row, dict) or row.get("type") != LISTS[kind][1]:
        return None
    subject = str(row.get("id", ""))
    title = text(row.get("title"))
    if not re.fullmatch(r"[1-9][0-9]{0,14}", subject) or not title or len(title) > 200:
        return None
    pic = row.get("pic")
    poster = POSTER.fullmatch(text(pic.get("large"))) if isinstance(pic, dict) else None
    rating = row.get("rating")
    rating = rating if isinstance(rating, dict) else {}
    value, votes = rating.get("value"), rating.get("count")
    score = value if type(value) in (int, float) and 0 < value <= 10 else None
    votes = votes if type(votes) is int and 0 < votes < 10**10 else None
    fields = [part.strip() for part in text(row.get("card_subtitle"))[:500].split("/")]
    year = int(fields[0]) if re.fullmatch(r"(?:19|20)[0-9]{2}", fields[0]) else None
    tags = [tag for field in fields[1:3] for tag in field.split()][:5]
    return {
        "id": f"douban/{subject}", "detail": f"https://movie.douban.com/subject/{subject}/",
        "kind": kind, "title": title, "year": year, "tags": tags,
        "poster": f"/api/v1/douban/posters/{poster[1]}/{poster[2]}" if poster else None,
        "ratings": {"douban": score} if score else {}, "heat": str(votes) if votes else None,
        "broadcast": text(row.get("episodes_info"))[:40] or None,
        "credits": " / ".join(part for part in fields[3:] if part),
        "origins": ["douban"], "search_only": True, "media": None,
        "counts": {"cloud": 0, "magnet": 0, "online": 0}, "qualities": [],
    }


def parse_list(data, kind):
    title, _, category, subtype = LISTS[kind]
    if (not isinstance(data, dict) or data.get("category") != category or data.get("type") != subtype
            or not isinstance(data.get("items"), list)):
        raise ValueError("unexpected Douban category")
    items = {}
    for row in data["items"][:LIMIT]:
        item = parse_item(row, kind)
        if item:
            items.setdefault(item["id"], item)
    if not items:
        raise ValueError("missing Douban subjects")
    return {"key": "douban_" + kind, "title": title, "items": list(items.values()), "updated": time.time()}


class Douban:
    def __init__(self, settings):
        self.settings = settings
        self.images = OrderedDict()
        self.image_bytes = 0
        self.downloads = asyncio.Semaphore(5)

    def client(self):
        return httpx.AsyncClient(headers=HEADERS, timeout=5, proxy=self.settings()["proxy"] or None,
                                 trust_env=False, follow_redirects=False)

    async def home(self, previous):
        """Keep each board's last good data on partial failure. Never cache an empty error page."""
        saved = {section["key"]: section for section in previous.get("sections", [])}
        sections, failed = [], []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 12
        async with self.client() as client:
            for kind, (title, path, category, subtype) in LISTS.items():
                if loop.time() < deadline:
                    try:
                        async with asyncio.timeout_at(deadline):
                            body = await download(client, f"{API}/{path}", "application/json", MAX_LIST, {
                                "category": category, "type": subtype, "start": 0, "limit": LIMIT,
                            })
                        sections.append(parse_list(json.loads(body), kind))
                        continue
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code in {403, 418, 429}:
                            deadline = 0
                    except (httpx.HTTPError, TimeoutError, ValueError):
                        pass
                failed.append(title)
                if old := saved.get("douban_" + kind):
                    sections.append({**old, "stale": True})
        if len(failed) == len(LISTS):
            raise Problem("暂时无法获取豆瓣热门榜单", 502)
        errors = ["豆瓣" + "、".join(failed) + "更新失败"] if failed else []
        return {"sections": sections, "errors": errors}

    async def poster(self, host, name):
        """Only reconstruct fixed Douban poster URLs. No cookies, redirects or user-supplied URLs."""
        url = f"https://{host}.doubanio.com/view/photo/m_ratio_poster/public/{name}"
        if not POSTER.fullmatch(url):
            raise Problem("海报地址无效", 404)
        async with self.downloads:
            if url in self.images:
                self.images.move_to_end(url)
                return self.images[url]
            try:
                async with asyncio.timeout(10), self.client() as client:
                    buf = await download(client, url, "image/jpeg", MAX_IMAGE)
                    if not buf.startswith(b"\xff\xd8\xff"):
                        raise ValueError
            except (httpx.HTTPError, TimeoutError, ValueError):
                raise Problem("暂时无法加载豆瓣海报", 502) from None
            if url not in self.images:
                self.images[url] = buf
                self.image_bytes += len(buf)
                while self.image_bytes > IMAGE_BUDGET:
                    self.image_bytes -= len(self.images.popitem(last=False)[1])
            return self.images[url]


def title_key(item):
    return item["kind"], item.get("year"), normalize_title(item["title"])


def decorate(item, index):
    """Only attach counts for a unique same-kind, same-year title. Never strip season suffixes."""
    hit = index.get(title_key(item))
    if not hit:
        return item
    return {
        **item, "media": hit["media"], "origins": ["douban", *hit.get("origins", [])],
        "poster": item["poster"] or hit.get("poster"), "backdrop": hit.get("backdrop"),
        "overview": hit.get("overview"), "ratings": {**hit.get("ratings", {}), **item["ratings"]},
        "counts": hit["counts"], "qualities": hit.get("qualities", []), "updated": hit.get("updated"),
        "status": hit.get("status"), "search_only": False,
    }


def douban_page(boards, local):
    """Overlay the public local snapshot only. The private resource index stays keyed by media ID."""
    index, recent = {}, []
    subjects = Counter(title_key(c) for section in boards["sections"] for c in section["items"])
    for section in local.get("sections", []):
        for card in section["items"]:
            if card.get("search_only") or not card.get("media") or not any(card.get("counts", {}).values()):
                continue
            recent.append(card)
            key = title_key(card)
            if key[1] and key[2] and subjects[key] == 1:
                index[key] = card if key not in index else None

    sections = []
    anime = {c["id"] for s in boards["sections"] if s["key"] == "douban_anime" for c in s["items"]}
    for section in boards["sections"]:
        items = [decorate(c, index) for c in section["items"]
                 if section["key"] != "douban_tv" or c["id"] not in anime]
        if items:
            sections.append({**section, "items": items})
    # Feature the first pick of each list. A missing wide image must not exclude a title.
    featured = [s["items"][0] for s in sections][:3]
    if recent:
        recent.sort(key=lambda card: card.get("updated") or 0, reverse=True)
        sections.append({"key": "recent", "title": "最近更新", "items": recent})
    return {"origin": "local", "featured": featured, "sections": sections}
