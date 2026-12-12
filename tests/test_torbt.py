from urllib.parse import quote

import httpx
import pytest
from medialink.core import Problem, resource_key
from medialink.sources import extract_resources, merge_results
from medialink.torbt import TorBT, torbt_origin

BASE = "https://example.org"
HASH = "ab12" * 10


def row(title, href=f"/magnet/{HASH}", size="5.3 GB", before=""):
    return f'''<div class="torrent-file"><div class="pure-g torrent-info">
      <div class="pure-u-4-5 pure-u-md-7-8 name-padding">{before}<a class="to-mark" href="{href}">{title}</a></div>
      <div class="pure-u-1-5 pure-u-md-1-8">{size}</div>
    </div></div>'''


def page(*rows):
    return f'''<div class="search-result"><h1>"film" results</h1>
      <div class="torrent-files"><div class="torrent-file">
        <div class="pure-g torrent-info"><div>Name</div><div>Size</div></div>
      </div>{"".join(rows)}</div></div>'''


def test_parse_result_metadata_and_deduplication():
    body = page(
        row("星<em>际</em>穿越.Interstellar.2014.2160p", BASE + "/magnet/" + HASH.upper()),
        row("星际穿越 duplicate"),
        row("星际穿越", "/magnet/" + "f" * 40, "bad"),
    )
    results = TorBT.parse(body, BASE + "/", "星际穿越")
    assert len(results) == 2
    first = results[0]
    assert first["title"] == "星际穿越.Interstellar.2014.2160p"
    assert first["size"] == "5.3 GB" and first["resolution"] == "2160P"
    assert first["kind"] == "magnet" and not first["password"]
    assert first["seeders"] is first["published"] is None
    assert first["link"] == "magnet:?xt=urn:btih:" + HASH
    assert first["key"] == resource_key(first["link"])
    assert first["sources"] == [{"provider": "torbt", "name": "TorBT", "url": BASE + "/magnet/" + HASH}]
    assert results[1]["size"] is results[1]["resolution"] is None
    other = extract_resources("Film", [first["link"] + "&dn=Film"], {"provider": "other"})
    assert len(merge_results([first] + other)[0]["sources"]) == 2


def test_parse_ignores_other_links_and_untrusted_text():
    fake = "e" * 40
    malicious = [
        f"https://evil.example/magnet/{fake}", f"//example.org/magnet/{fake}", f"/magnet/{fake}#fragment",
        f"https://example.org@other.example/magnet/{fake}", f"/magnet/{fake}?ad=1", f"/other/magnet/{fake}",
        f"/magnet/{fake}/next", f"/magnet/{fake[:-1]}", f"/magnet/{fake}1", "/magnet/" + "g" * 40,
        "/magnet/" + "0" * 40, f"javascript:/magnet/{fake}", f"magnet:?xt=urn:btih:{fake}",
    ]
    body = row("Film ad", f"/magnet/{fake}") + page(
        *(row("Film ad", link) for link in malicious),
        row(f"Film magnet:?xt=urn:btih:{fake} https://115.com/s/fake",
            before=f'<a href="https://evil.example/magnet/{fake}">advertisement</a>'),
    )
    assert [r["key"] for r in TorBT.parse(body, BASE, "Film")] == ["magnet:" + HASH]


@pytest.mark.parametrize(("query", "title"), [
    ("三体", "三体.S01E03.1080p"),
    ("剧集 第二季", "剧集[高清].第二季"),
    ("Film & TV 2021", "Film.and.TV.Directors.Cut.2021"),
    ("Clarkson’s Farm S01", "Clarkson's.Farm.2021.S01E02"),
    ("Ｆａｔｅ/stay night", "Fate.Stay.Night.720p"),
])
def test_normalized_query_excludes_irrelevant_fallbacks(query, title):
    body = page(row("Unknown software 2021", "/magnet/" + "a" * 40), row(title))
    assert [r["title"] for r in TorBT.parse(body, BASE, query)] == [title]
    assert TorBT.parse(page(row("Unrelated title")), BASE, query) == []


def test_no_results_and_invalid_pages():
    assert TorBT.parse('<div class="search-result"><h1>Nothing Found For "film"</h1></div>', BASE, "film") == []
    with pytest.raises(Problem, match="页面结构"):
        TorBT.parse("<h1>Unknown page</h1>", BASE, "film")
    with pytest.raises(Problem, match="人机验证"):
        TorBT.parse("<title>Just a moment...</title>", BASE, "film")
    assert len(TorBT.parse(page(*(row("Film", f"/magnet/{i:040x}") for i in range(1, 26))), BASE, "film")) == 20


async def test_encoded_path_one_request_and_cache():
    requests = []
    query = "星际 / Film & A+B?#"

    def handler(request):
        requests.append(request)
        return httpx.Response(200, text=page(row(query)))

    settings = {"torbt_url": BASE + "/", "proxy": ""}
    source = TorBT(lambda: settings)
    source.client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert await source.search("..") == []
    assert len(await source.search(query)) == 1
    assert len(await source.search(query)) == 1 and len(requests) == 1
    assert requests[0].url.raw_path == ("/search/" + quote(query, safe="")).encode()
    settings["torbt_url"] = "https://example.net"
    assert len(await source.search(query)) == 1 and len(requests) == 2
    assert requests[1].url.host == "example.net"


@pytest.mark.parametrize(("status", "headers", "message"), [
    (302, {"location": "https://elsewhere.example/secret"}, "无法访问"),
    (403, {"cf-mitigated": "challenge"}, "人机验证"),
    (503, {}, "无法访问"),
])
async def test_no_redirect_no_error_cache_or_response_leaks(status, headers, message):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(status, text="secret", headers=headers)

    source = TorBT(lambda: {"torbt_url": BASE, "proxy": ""})
    source.client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    for _ in range(2):
        with pytest.raises(Problem, match=message) as error:
            await source.search("Film")
        assert "secret" not in str(error.value)
    assert len(requests) == 2 and all(r.url.host == "example.org" for r in requests)


async def test_oversized_page_is_not_parsed_or_cached(monkeypatch):
    monkeypatch.setattr("medialink.torbt.MAX_PAGE_BYTES", 64)
    source = TorBT(lambda: {"torbt_url": BASE, "proxy": ""})
    source.client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text=page(row("Film")))))
    with pytest.raises(Problem, match="页面过大"):
        await source.search("Film")
    assert not source.cache


def test_origin_normalization():
    assert torbt_origin("HTTPS://Example.ORG/") == BASE
    assert torbt_origin("http://[::1]:8090/") == "http://[::1]:8090"
    assert torbt_origin("https://例子.com") == "https://xn--fsqu00a.com"


@pytest.mark.parametrize("value", [
    None, "file:///tmp", "", "https://", "https://user:pass@host", "https://@host", "https://host:0",
    "https://host:65536", "https://host:", "https://host:bad", "https://[invalid", "https://host\\evil",
    "https://host?q=1", "https://host?", "https://host/#", "https://host/#x", "https://host//",
    "https://host/path", " https://host", "https://host\n", "https://ho st", "https://a..b",
])
def test_reject_invalid_origin(value):
    with pytest.raises(Problem, match="TorBT") as error:
        torbt_origin(value)
    assert error.value.code == 422
