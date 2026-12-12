import asyncio
import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from medialink.app import create_app
from medialink.core import Problem, Store
from medialink.home import LOCAL_KEY, LOCAL_MESSAGE, RESOURCE_INDEX_KEY, HomeFeed, base_title, match_tmdb
from test_medialink import MemoryVault, authenticate


def media(type_, id_, title, year=None, **extra):
    return {"type": type_, "id": id_, "title": title, "year": year, **extra}


def test_match_tmdb_titles_types_seasons_and_years():
    movie = {"kind": "movie", "title": "魔法情缘", "year": 2026}
    assert match_tmdb(movie, [media("tv", 1, "魔法情缘", 2026), media("movie", 2, "魔法情缘", 1998),
                              media("movie", 3, "魔法情缘", 2026)]) == {"type": "movie", "id": 3}
    english = {"kind": "movie", "title": "蜘蛛侠：崭新之日", "english_title": "Spider-Man: Brand New Day", "year": 2026}
    assert match_tmdb(english, [media("movie", 9, "蜘蛛侠：英雄归来", 2026),
                                media("movie", 4, "Spider-Man: Brand New Day", 2026)]) == {"type": "movie", "id": 4}
    season = {"kind": "tv", "title": "足球教练 第四季", "year": 2026}
    assert base_title(season["title"]) == "足球教练" and base_title("仙逆 年番3") == "仙逆"
    assert match_tmdb(season, [media("tv", 5, "足球教练", 2020)]) == {"type": "tv", "id": 5}
    anime = {"kind": "anime", "title": "七龙珠超：比鲁斯", "year": 2026}
    assert match_tmdb(anime, [media("movie", 6, "七龙珠超：比鲁斯", 2025)]) == {"type": "movie", "id": 6}
    assert match_tmdb(movie, [media("movie", 7, "魔法", 2026), media("movie", 8, "魔法情缘", 2030)]) is None
    assert [base_title(t) for t in ("薬屋のひとりごと 第2期", "Dr.STONE 2nd Season", "某番 第2クール", "The Season")] == [
        "薬屋のひとりごと", "Dr.STONE", "某番", "The Season"]
    original = {"kind": "tv", "title": "用循环利息强制收回借出的魔力", "year": 2026,
                "names": ["貸した魔力は【リボ払い】で強制徴収 第2期", "魔", "Magic Repo Man"]}
    found = {**media("tv", 10, "借出去的魔力", 2026), "original_title": "貸した魔力は【リボ払い】で強制徴収"}
    assert match_tmdb(original, [media("tv", 11, "魔", 2026), found]) == {"type": "tv", "id": 10}
    assert match_tmdb({**original, "names": ["Magic Repo Man"]}, [{**media("tv", 12, "x", 2026),
                                                                  "english_title": "Magic Repo Man"}])["id"] == 12
    assert match_tmdb({**original, "names": []}, [found]) is None
    remake = {"kind": "tv", "title": "Keroro军曹☆", "year": 2026, "names": ["ケロロ軍曹☆"]}
    assert match_tmdb(remake, [{**media("tv", 13, "青蛙军曹", 2004), "original_title": "ケロロ軍曹"},
                               {**media("tv", 14, "Keroro", 2026), "original_title": "ケロロ軍曹☆"}])["id"] == 14
    assert match_tmdb(remake, [{**media("tv", 13, "青蛙军曹", 2004), "original_title": "ケロロ軍曹"},
                               {**media("tv", 15, "Keroro", None), "original_title": "ケロロ軍曹"}])["id"] == 15


@pytest.fixture
def feed(tmp_path):
    return HomeFeed(Store(tmp_path / "state.db"), AsyncMock())


async def test_failed_refresh_keeps_stale_cache_and_backs_off(feed):
    feed.local.home.return_value = local_sample()
    await feed.refresh()
    feed.local.home.side_effect = Problem("本地资源超时", 502)
    with pytest.raises(Problem):
        await feed.refresh(force=True)
    result = await feed.feed()
    assert result["stale"] and result["error"] == "本地资源超时" and result["sections"][0]["items"]
    assert feed.retry_at > time.time()
    await feed.refresh(scheduled=True)
    assert feed.local.home.await_count == 2
    feed.local.home.side_effect = None
    await feed.refresh(force=True)
    assert feed.retry_at == 0 and not (await feed.feed())["error"]


async def test_local_source_keeps_its_own_cache(feed):
    local = {"featured": [], "sections": [{"key": "tv", "title": "最近更新的剧集", "items": [
        {"id": "tv/1", "kind": "tv", "title": "嫁金钗", "counts": {"magnet": 0, "cloud": 3, "online": 0},
         "media": {"type": "tv", "id": 1}}]}], "errors": ["YTS 暂时无法访问或请求超时，请检查代理"], "origin": "local"}
    feed.local.home = AsyncMock(side_effect=lambda: local)
    await feed.refresh()
    result = await feed.feed()
    assert result["source"] == "local" and result["status"] == "ready" and result["message"] == LOCAL_MESSAGE
    assert result["sections"][0]["items"][0]["title"] == "嫁金钗" and result["warnings"] == local["errors"]
    assert (await asyncio.to_thread(feed.store.cached_metadata, LOCAL_KEY))["data"]["origin"] == "local"
    feed.local.home = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(Problem) as caught:
        await feed.refresh(force=True)
    assert caught.value.message.startswith("首页资源整理超时") and (await feed.feed())["stale"]


def test_home_api_defaults_to_local_and_invalidates_on_url_change(tmp_path):
    store = Store(tmp_path / "state.db")
    app = create_app(store, MemoryVault(), start_workers=False)
    app.state.home.douban = None
    app.state.home.local.home = AsyncMock(return_value={"featured": [], "sections": [], "errors": [],
                                                        "origin": "local"})
    with TestClient(app) as client:
        authenticate(client)
        local = client.get('/api/v1/home').json()
        assert local["source"] == "local" and local["status"] == "ready" and local["sections"] == []
        assert client.post('/api/v1/home/refresh').json()["updated"]
        assert client.patch('/api/v1/settings', json={"yts_url": "ftp://yts.example"}).status_code == 422
        app.state.home.error = "旧错误"
        saved = client.patch('/api/v1/settings', json={"eztv_url": "https://eztv.example"})
        assert saved.status_code == 200 and saved.json()["eztv_url"] == "https://eztv.example"
        assert app.state.home.error is None
        assert client.get('/api/v1/home').json()["pending"]


def test_home_api_requires_login_and_preserves_origin_protection(tmp_path):
    store = Store(tmp_path / "state.db")
    app = create_app(store, MemoryVault(), start_workers=False)
    app.state.home.douban = None
    app.state.home.local.home = AsyncMock(side_effect=local_sample)
    with TestClient(app) as client:
        assert client.get('/api/v1/home').status_code == 401
        authenticate(client)
        empty = client.get('/api/v1/home').json()
        assert empty["status"] == "ready" and empty["pending"]
        assert empty["featured"] == [] and empty["sections"] == [] and empty["updated"] is None
        assert client.post('/api/v1/home/refresh', headers={"Origin": "https://evil.example"}).status_code == 403
        refreshed = client.post('/api/v1/home/refresh').json()
        assert len(refreshed["featured"]) == 3 and refreshed["updated"] and not refreshed["stale"]


def test_ambiguous_identity_keeps_title_search():
    item = {"title": "同名", "year": 2026, "kind": "movie"}
    candidates = [media("movie", i, "同名", 2026) for i in (1, 2)]
    assert match_tmdb(item, candidates) is None
    assert match_tmdb(item, candidates[::-1]) is None


def local_sample():
    items = [{"id": f"movie/{i}", "media": {"type": "movie", "id": i},
              "kind": "movie", "title": "魔法情缘" if i == 42 else f"本地电影{i}",
              "year": 2026, "counts": {"magnet": 4, "cloud": 0, "online": 0},
              "origins": ["yts"], "ratings": {"tmdb": 7.8}, "qualities": ["4K"]}
             for i in range(42, 57)]
    return {"origin": "local", "featured": items[:3],
            "sections": [{"key": "movie", "title": "最近更新的电影", "items": items}],
            "resource_index": {"movie/42": [{"source": "yts", "hash": "a"*40}]}}


async def test_home_paginates_and_stores_private_index_separately(feed):
    page = local_sample()
    page["sections"][0]["items"].extend([
        {"id": "movie/1", "counts": {"magnet": 1}, "status": "预告"},
        {"id": "movie/2", "counts": {"magnet": 0, "cloud": 0}},
    ])
    feed.local.home.return_value = page
    await feed.refresh()
    result = await feed.feed()
    assert set(result["source_updates"]) == {"local"}
    assert not result["pending"] and not result["warnings"]
    assert [item["id"] for item in result["featured"]] == ["movie/42", "movie/43", "movie/44"]
    movies = result["sections"][0]
    assert len(movies["items"]) == 12 and len(movies["more_items"]) == 3
    assert movies["items"] + movies["more_items"] == local_sample()["sections"][0]["items"]
    assert "a"*40 not in str(result) and "resource_index" not in str(result)
    public = feed.store.cached_metadata(LOCAL_KEY)
    private = feed.store.cached_metadata(RESOURCE_INDEX_KEY)
    assert public["updated"] == private["updated"] and "resource_index" not in public["data"]
    assert private["data"] == local_sample()["resource_index"]
    await feed.refresh()
    feed.local.home.assert_awaited_once()


async def test_partial_failures_backoff_and_recovery(feed):
    feed.douban = AsyncMock()
    feed.local.home.return_value = local_sample()
    feed.douban.home.side_effect = TimeoutError
    await feed.refresh()
    result = await feed.feed()
    assert result["sections"] and not result["error"] and "豆瓣榜单更新失败" in result["warnings"][0]
    assert feed.retry_at > time.time()
    feed.douban.home.side_effect = None
    feed.douban.home.return_value = {"sections": []}
    await feed.refresh()
    assert not (await feed.feed())["warnings"] and feed.retry_at == 0
    feed.local.home.side_effect = Problem("本地资源超时", 502)
    await feed.refresh(force=True)
    result = await feed.feed()
    assert result["stale"] and "保留上次内容" in result["warnings"][0]
    feed.douban.home.side_effect = Problem("榜单超时", 502)
    with pytest.raises(Problem, match="榜单超时；本地资源超时"):
        await feed.refresh(force=True)
    assert (await feed.feed())["stale"]


async def test_manual_refresh_shares_running_build_and_ignores_invalidated_result(feed):
    started, finish = asyncio.Event(), asyncio.Event()

    async def slow():
        started.set()
        await finish.wait()
        return local_sample()

    feed.local.home.side_effect = slow
    first = asyncio.create_task(feed.refresh())
    await started.wait()
    second = asyncio.create_task(feed.refresh(force=True))
    await asyncio.sleep(0)
    assert (await feed.feed())["refreshing"]
    feed.invalidate("local")
    finish.set()
    await asyncio.gather(first, second)
    assert feed.local.home.await_count == 1 and (await feed.feed())["updated"] is None
    await feed.refresh()
    assert (await feed.feed())["updated"]


def test_cache_budgets_preserve_home_and_links_and_prefer_unexpired_data(tmp_path):
    store = Store(tmp_path / "test.db")
    store.cache_metadata(LOCAL_KEY, {}, 1)
    store.cache_metadata("home:resource_index", {}, 1)
    store.cache_metadata("tmdb:/find/tt123456", {}, 3600)
    store.cache_metadata_batch({f"tmdb:/movie/{i}": {} for i in range(1000)}, 3600)
    store.cache_metadata("tmdb:/search/expired", {}, -1)
    assert store.cached_metadata("tmdb:/search/expired") is None
    assert store.cached_metadata(LOCAL_KEY) and store.cached_metadata("home:resource_index")
    assert store.cached_metadata("tmdb:/find/tt123456") and store.cached_metadata("tmdb:/movie/0")
    now = time.time()
    row = {"source": "yts", "hash": "b"*40, "item": "imdb:tt0123456", "published": now, "rating": None}
    store.record_releases([row, {**row, "rating": 7.5}, row], now-1)
    assert store.recent_releases(now-1) == [{**row, "rating": 7.5}]


async def test_invalidate_wakes_scheduler_and_refreshes_cached_titles(feed, monkeypatch):
    monkeypatch.setattr("medialink.home.TICK_SECONDS", 3600)
    feed.local.home.return_value = local_sample()
    refreshed = asyncio.Event()
    refresh = feed.refresh

    async def observe(**kwargs):
        await refresh(**kwargs)
        refreshed.set()

    monkeypatch.setattr(feed, "refresh", observe)
    worker = asyncio.create_task(feed.run())
    try:
        await asyncio.wait_for(refreshed.wait(), 2)
        assert not (await feed.feed())["pending"]
        refreshed.clear()
        feed.invalidate()
        initial = await feed.feed()
        assert initial["source_updates"].keys() == {"local"}
        await asyncio.wait_for(refreshed.wait(), 2)
        result = await feed.feed()
        assert not result["pending"] and result["source_updates"].keys() == {"local"}
        assert feed.local.home.await_count == 2
    finally:
        feed.stopped = True
        feed.wakeup.set()
        await asyncio.wait_for(worker, 2)


async def test_pending_skips_retries_in_backoff_for_other_sources(feed):
    feed.local.home.return_value = {"origin": "local", "featured": [], "sections": []}
    feed.douban = AsyncMock()
    feed.douban.home.side_effect = TimeoutError
    assert (await feed.feed())["pending"]
    await feed.refresh(scheduled=True)
    retry = feed.retry_at
    assert retry > time.time() and not (await feed.feed())["pending"]
    feed.invalidate("local")
    assert (await feed.feed())["pending"]
    await feed.refresh(scheduled=True)
    feed.douban.home.assert_awaited_once()
    assert feed.local.home.await_count == 2
    result = await feed.feed()
    assert not result["pending"] and result["warnings"] and feed.retry_at == retry
