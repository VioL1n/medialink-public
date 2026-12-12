import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient
from medialink.app import create_app
from medialink.core import Problem, Store
from medialink.douban import DOUBAN_KEY, HEADERS, LISTS, Douban, douban_page, parse_item, parse_list
from medialink.home import LOCAL_KEY, HomeFeed, public_sections
from test_home_resources import index, release
from test_medialink import MemoryVault, authenticate
from test_tmdb import resource


def row(subject=123, title="云初令", **values):
    return {"id": str(subject), "type": "tv", "title": title, "rating": {"value": 0, "count": 0},
            "pic": {"large": "https://img2.doubanio.com/view/photo/m_ratio_poster/public/p123.jpg"},
            "card_subtitle": "2026 / 中国大陆 / 剧情 古装 / 导演 / 演员", "episodes_info": "更新至9集", **values}


def board(kind, *items):
    _, _, category, subtype = LISTS[kind]
    return parse_list({"category": category, "type": subtype, "items": list(items)}, kind)


def client_for(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=HEADERS)


def test_unrated_live_cards_only_publish_valid_fields_and_keep_order():
    items = [row(i, f"作品{i}", secret="private") for i in range(123, 137)]
    data = {"sections": [board("tv", None, row("bad"), *items, items[0])]}
    page = douban_page(data, {})
    section = public_sections(page, allow_search=False)[0]
    assert len(section["items"]) == 12 and len(section["more_items"]) == 2
    assert section["more_items"][-1]["title"] == "作品136"
    first = section["items"][0]
    assert first["ratings"] == {} and first["media"] is None and first["search_only"]
    assert first["broadcast"] == "更新至9集" and not first.get("status")
    assert first["tags"] == ["中国大陆", "剧情", "古装"]
    assert first["poster"] == "/api/v1/douban/posters/img2/p123.jpg"
    assert "private" not in json.dumps(page)
    assert parse_item(row(pic={"large": "https://evil.example/p123.jpg"}), "tv")["poster"] is None
    with pytest.raises(ValueError):
        parse_list({"category": "show", "type": "show", "items": [row()]}, "tv")
    with pytest.raises(ValueError):
        board("tv", row(type="movie"))


def test_rank_is_independent_of_index_and_only_unique_hits_share_counts():
    data = {"sections": [board("tv", row(), row(124, "新剧"), row(125, "新剧 第二季"), row(126, "动画")),
                         board("anime", row(126, "动画"))]}
    hit = {"id": "tv/77", "kind": "tv", "media": {"type": "tv", "id": 77}, "title": "新剧",
           "year": 2026, "counts": {"cloud": 3}, "status": "第5集", "updated": 42, "ratings": {"tmdb": 8}}
    local = {"sections": [{"items": [hit, {**hit, "title": "云初令", "year": 2020, "updated": 50},
                                     {**hit, "title": "榜外", "search_only": True}]}]}
    page = douban_page(data, local)
    drama, anime, recent = page["sections"]
    assert [i["title"] for i in drama["items"]] == ["云初令", "新剧", "新剧 第二季"]
    assert [i["title"] for i in anime["items"]] == ["动画"]
    assert [i["title"] for i in recent["items"]] == ["云初令", "新剧"]
    first, second, third = drama["items"]
    assert first["search_only"] and third["search_only"]
    assert second["id"] == "douban/124" and second["media"] == hit["media"] and second["counts"] == hit["counts"]
    assert second["status"] == "第5集" and second["broadcast"] == "更新至9集"
    local["sections"][0]["items"].append({**hit, "media": {"type": "tv", "id": 78}})
    assert douban_page(data, local)["sections"][0]["items"][1]["media"] is None


async def test_lists_keep_last_good_board_on_malformed_response_and_stop_on_429():
    d = Douban(None)
    requested = []

    def handle(req):
        requested.append(req)
        assert req.headers["referer"] == "https://movie.douban.com/" and "cookie" not in req.headers
        kind = req.url.params["type"]
        if kind == "tv":
            return httpx.Response(200, json={"type": "show", "category": "show", "items": [row()]})
        if kind == "tv_animation":
            return httpx.Response(429)
        return httpx.Response(200, json={"type": "全部", "category": "热门", "items": [row(type="movie")]})

    d.client = lambda: client_for(handle)
    old = board("tv", row(22, "旧榜剧集"))
    page = await d.home({"sections": [old]})
    assert len(requested) == 3 and page["errors"]
    assert page["sections"][0]["key"] == "douban_movie" and page["sections"][1] == {**old, "stale": True}
    d.client = lambda: client_for(lambda req: httpx.Response(418))
    with pytest.raises(Problem):
        await d.home(page)


async def test_partial_board_failure_marks_the_cached_section_and_preserves_its_date(tmp_path):
    store = Store(tmp_path / "db")
    d = Douban(store.settings)
    local = AsyncMock()
    local.home.return_value = {"origin": "local", "sections": []}
    feed = HomeFeed(store, local, d)
    old = {**board("tv", row()), "updated": 10}
    store.cache_metadata(DOUBAN_KEY, {"sections": [old]}, 1800)

    def handle(req):
        if req.url.path.endswith("/tv"):
            return httpx.Response(503)
        return httpx.Response(200, json={"type": "全部", "category": "热门", "items": [row(7, type="movie")]})

    d.client = lambda: client_for(handle)
    await feed.refresh(force=True)
    data = await feed.feed()
    assert data["warnings"] and data["stale"]
    movie, drama = data["sections"]
    assert not movie.get("stale") and drama["stale"] and drama["updated"] == 10


async def test_boards_publish_before_index_and_survive_tmdb_outage(tmp_path):
    store = Store(tmp_path / "store.db")
    local, douban = AsyncMock(), AsyncMock()
    feed = HomeFeed(store, local, douban)
    wait = asyncio.Event()

    async def slow():
        await wait.wait()
        raise Problem("TMDB 不可用", 503)

    local.home.side_effect = slow
    douban.home.return_value = {"sections": [board("tv", row())]}
    task = asyncio.create_task(feed.refresh())
    async with asyncio.timeout(3):
        while not store.cached_metadata(DOUBAN_KEY):
            await asyncio.sleep(.01)
    assert (await feed.feed())["sections"][0]["items"][0]["title"] == "云初令" and not task.done()
    wait.set()
    await task
    result = await feed.feed()
    assert not result["error"] and result["warnings"] and not result["pending"]
    assert result["featured"][0]["id"] == "douban/123"
    await feed.refresh(scheduled=True)
    douban.home.assert_awaited_once()
    local.home.side_effect = None
    local.home.return_value = {"origin": "local", "sections": [], "featured": []}
    douban.home.side_effect = Problem("豆瓣不可用", 502)
    await feed.refresh(force=True)
    result = await feed.feed()
    assert result["stale"] and result["sections"][0]["items"][0]["title"] == "云初令"
    assert store.cached_metadata(LOCAL_KEY)


async def test_no_douban_snapshot_falls_back_to_existing_feed(tmp_path):
    store = Store(tmp_path / "store.db")
    local, douban = AsyncMock(), AsyncMock()
    feed = HomeFeed(store, local, douban)
    local.home.return_value = {"origin": "local", "sections": [{"key": "movie", "items": [
        {"id": "movie/1", "title": "本地影片", "counts": {"cloud": 1}},
    ]}]}
    douban.home.side_effect = Problem("豆瓣超时", 502)
    await feed.refresh(force=True)
    result = await feed.feed()
    assert result["warnings"] and not result["error"]
    assert result["sections"][0]["items"][0]["id"] == "movie/1"


def test_poster_auth_limits_and_cache(tmp_path):
    app = create_app(Store(tmp_path / "db"), MemoryVault(), start_workers=False)
    calls = []

    def handle(req):
        calls.append(str(req.url))
        if req.url.path.endswith("p22.jpg"):
            return httpx.Response(302, headers={"location": "https://evil.example/image"})
        if req.url.path.endswith("p23.jpg"):
            return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"html")
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8\xffJPEG")

    app.state.home.douban.client = lambda: client_for(handle)
    path = "/api/v1/douban/posters/"
    with TestClient(app) as client:
        assert client.get(path + "img2/p12.jpg").status_code == 401
        authenticate(client)
        assert client.get(path + "bad.example/p12.jpg").status_code == 404
        for _ in range(2):
            assert client.get(path + "img2/p12.jpg").content == b"\xff\xd8\xffJPEG"
        assert len(calls) == 1
        assert client.get(path + "img2/p22.jpg").status_code == 502
        assert client.get(path + "img2/p23.jpg").status_code == 502
        assert len(calls) == 3 and all(url.startswith("https://img2.doubanio.com/") for url in calls)


def test_index_is_not_a_tmdb_selection_for_douban_search(tmp_path):
    store = Store(tmp_path / "db")
    app = create_app(store, MemoryVault(), start_workers=False)
    index(store, "movie/100", [release()])
    app.state.tmdb.state = AsyncMock(side_effect=AssertionError("unexpected TMDB lookup"))
    app.state.nyaa.search = AsyncMock(return_value=[resource(suffix="b")])
    body = {"query": "星际穿越", "sources": ["nyaa"], "include_home": True,
            "indexed_media": {"type": "movie", "id": 100}}
    with TestClient(app) as client:
        authenticate(client)
        assert client.post("/api/v1/search", json={**body, "media": body["indexed_media"]}).status_code == 422
        result = client.post("/api/v1/search", json=body)
        text = client.get("/api/v1/search/" + result.json()["id"] + "/events").text
        done = json.loads(text.split("event: done\ndata: ")[1].split("\n")[0])
        assert len(done["results"]) == 2
        app.state.nyaa.search.assert_awaited_once_with("星际穿越")
        app.state.tmdb.state.assert_not_awaited()
