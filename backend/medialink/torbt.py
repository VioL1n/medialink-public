"""TorBT search results already contain the BTIH. Never load linked pages or ads."""

import re
from urllib.parse import quote, urlsplit

from bs4 import BeautifulSoup

from .core import Problem, blocking
from .sources import merge_results, resolution
from .tmdb import normalize_title
from .web_sources import Website

MAX_PAGE_BYTES = 2 * 1024 * 1024


def torbt_origin(value: str) -> str:
    try:
        if not re.fullmatch(r"https?://(?:\[[a-f0-9:.]+\]|[\w.-]+)(?::[0-9]{1,5})?/?", value, re.I):
            raise ValueError
        parsed = urlsplit(value)
        host = parsed.hostname
        if not host or parsed.port == 0:
            raise ValueError
        if ":" in host:
            host = f"[{host}]"
        else:
            host = host.encode("idna").decode("ascii").lower()
            if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", part) for part in host.split(".")):
                raise ValueError
        return f"{parsed.scheme}://{host}" + (f":{parsed.port}" if parsed.port else "")
    except (TypeError, ValueError, UnicodeError):
        raise Problem("TorBT 地址必须是有效的 HTTP／HTTPS 网站首页地址", 422) from None


class TorBT(Website):
    name = "TorBT"
    setting = "torbt_url"
    page_message = "TorBT 搜索页面结构无法识别，站点可能已改版"
    challenge_message = "TorBT 要求人机验证，请稍后重试或暂时取消勾选此来源"

    @classmethod
    def parse(cls, body, base, query):
        base = torbt_origin(base)
        soup = BeautifulSoup(body, "html.parser")
        if (soup.select_one('#challenge-form, form[action*="/cdn-cgi/challenge-platform/"]')
                or any(re.match(r"just a moment|verify (?:that )?you are human|checking your browser",
                                t.get_text(strip=True), re.I) for t in soup.select("title,h1"))):
            raise Problem(cls.challenge_message, 502)
        heading = soup.select_one(".search-result h1")
        if heading and re.match(r"Nothing Found For\b", heading.get_text(strip=True), re.I):
            return []
        rows = soup.select(".search-result .torrent-files .torrent-info")
        if not rows:
            raise Problem(cls.page_message, 502)

        # A short query may return a generic list of unrelated torrents. Allow
        # release punctuation and extra tags between title, year and season.
        words = [key for part in query.split() if (key := normalize_title(part))]
        pattern = re.compile(rf"(?:{re.escape(base)})?/magnet/([0-9a-fA-F]{{40}})")
        results = []
        for row in rows:
            cells = row.find_all("div", recursive=False)
            for anchor in cells[0].select("a[href]") if cells else ():
                match = pattern.fullmatch(anchor["href"])
                if match and match[1] != "0" * 40:
                    break
            else:
                continue
            title = " ".join(anchor.get_text().split())
            normalized = normalize_title(title)
            if not words or not all(word in normalized for word in words):
                continue
            digest = match[1].lower()
            size = cells[1].get_text(" ", strip=True) if len(cells) > 1 else ""
            results.append({
                "key": "magnet:" + digest, "kind": "magnet", "link": "magnet:?xt=urn:btih:" + digest,
                "title": title[:220], "resolution": resolution(title), "password": "",
                "size": size if re.fullmatch(r"\d+(?:\.\d+)?\s*(?:[KMGTPE]i?)?B", size, re.I) else None,
                "seeders": None, "published": None,
                "sources": [{"provider": "torbt", "name": cls.name, "url": base + "/magnet/" + digest}],
            })
        return merge_results(results)[:20]

    async def fetch(self, client, query, base):
        if not normalize_title(query):
            return []
        url = torbt_origin(base) + "/search/" + quote(query.strip(), safe="")
        async with client.stream("GET", url, follow_redirects=False) as response:
            if response.headers.get("cf-mitigated", "").lower() == "challenge":
                raise Problem(self.challenge_message, 502)
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > MAX_PAGE_BYTES:
                    raise Problem("TorBT 搜索页面过大", 502)
                body.extend(chunk)
            return await blocking(self.parse, body.decode(response.encoding or "utf-8", "replace"), base, query)
