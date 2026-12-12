import asyncio
import json
import time
from collections import Counter
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from medialink import local_home
from medialink.core import Problem, Store
from medialink.home_resources import RESOURCE_WINDOW
from medialink.local_home import (
    MAX_CACHED_PER_KIND,
    MAX_LINKED,
    MIKAN_FAILURE_LIMIT,
    MIKAN_FEED_BUDGET,
    LocalHome,
    day,
    entry,
    release_entries,
    release_summary,
)
from medialink.tmdb import TMDB


def cache(store, path, data, ttl=3600, **params):
    key = "tmdb:" + path + ":" + json.dumps(params, sort_keys=True)
    store.cache_metadata(key, data, ttl)


def uploads(count, now):
    return [entry(f"new-{i}", time=now - i, kind="movie" if i < count // 2 else "tv", magnets={str(i)})
            for i in range(count)]


async def test_crowded_out_imdb_titles_only_use_verified_fresh_cache(tmp_path, monkeypatch):
    store = Store(tmp_path / "state.db")
    now = time.time()
    year = day(now).year
    rows = []
    for i in range(1, 10):
        imdb = f"tt{i:05}"
        published = now - (RESOURCE_WINDOW + 1 if i == 5 else 3600)
        rows.append({"hash": f"{i:040x}", "item": "imdb:" + imdb, "source": "yts", "published": published,
                     "kind": "movie", "year": year, "rating": 5 if i == 6 else 7, "quality": "1080P"})
        if i == 9:
            continue
        cache(store, "/find/" + imdb, {"movie_results": [{"id": i, "adult": i == 7}]},
              ttl=-1 if i == 2 else 3600, external_source="imdb_id")
        if i != 8:
            cache(store, f"/movie/{i}", {"id": 77 if i == 4 else i, "title": "热门影片", "popularity": 99},
                  ttl=-1 if i == 3 else 3600, language="zh-CN", append_to_response="translations,credits")
    # Two EZTV releases mapped through an episode ID still use normal season validation.
    for i in (10, 11):
        rows.append({"hash": f"{i:040x}", "item": "imdb:tt10000", "source": "eztv", "published": now - 4000,
                     "kind": "tv", "season": 9, "episode": 1})
    cache(store, "/find/tt10000", {"tv_episode_results": [{"show_id": 20}]}, external_source="imdb_id")
    cache(store, "/tv/20", {"id": 20, "name": "热门剧集", "seasons": [{"season_number": 1, "episode_count": 10}]},
          language="zh-CN", append_to_response="translations,credits")
    network = AsyncMock(side_effect=AssertionError("cache expansion cannot issue network requests"))
    monkeypatch.setattr(TMDB, "fetch", network)
    local = LocalHome(store, None, None, None, None)
    entries = uploads(MAX_LINKED, now) + list(release_entries(rows).values())
    candidates = [pair async for pair in local.expanded_candidates(entries, year, Counter())]
    assert [found["key"] for found, resolved in candidates if not resolved] == [f"new-{i}" for i in range(MAX_LINKED)]
    movie, show = candidates[MAX_LINKED:]
    assert movie[1][0] == {"type": "movie", "id": 1}
    assert movie[1][1]["popularity"] == 99
    refs, progress, _, _ = release_summary(show[0], *show[1])
    assert progress is None and len(refs) == 2 and all(ref["season"] is None for ref in refs)
    network.assert_not_awaited()


async def test_cache_expansion_has_a_finite_probe_budget():
    now = time.time()
    store = MagicMock()
    store.cached_metadata.return_value = None
    local = LocalHome(store, None, None, None, None)
    entries = uploads(MAX_LINKED, now)
    entries += [entry(str(i), imdb=f"tt{i:05}", time=now - 3600, rating=8, kind="movie", magnets={str(i)})
                for i in range(MAX_CACHED_PER_KIND + 30)]
    assert len([pair async for pair in local.expanded_candidates(entries, day(now).year, Counter())]) == MAX_LINKED
    assert store.cached_metadata.call_count == MAX_CACHED_PER_KIND


async def test_older_cached_hit_reaches_home_and_private_index_without_another_lookup(tmp_path, monkeypatch):
    store = Store(tmp_path / "state.db")
    local = LocalHome(store, None, None, None, None)
    now = time.time()
    year = day(now).year
    newest = entry("new", kind="movie", time=now, magnets={"a"})
    entries = release_entries([{"hash": "b" * 40, "item": "imdb:tt10001", "published": now - 86400,
                                "source": "yts", "kind": "movie", "year": year, "rating": 8}])
    local.collect = AsyncMock(return_value=({"new": newest, **entries}, []))
    local.resolve = AsyncMock(return_value=None)
    monkeypatch.setattr(local_home, "MAX_LINKED", 1)
    cache(store, "/find/tt10001", {"movie_results": [{"id": 10}]}, external_source="imdb_id")
    cache(store, "/movie/10", {"id": 10, "title": "热门影片", "release_date": f"{year}-01-01",
                               "vote_count": 8900, "vote_average": 8, "popularity": 99},
          language="zh-CN", append_to_response="translations,credits")
    result = await local.home()
    local.resolve.assert_awaited_once_with(newest)
    assert result["sections"][0]["items"][0]["id"] == "movie/10"
    assert result["resource_index"]["movie/10"][0]["hash"] == "b" * 40


@pytest.fixture
def mikan_home(tmp_path):
    anime = MagicMock()
    anime.mikan.base.return_value = "https://example.org"
    anime.mikan.feed = AsyncMock(return_value=[])
    return LocalHome(Store(tmp_path / "state.db"), None, None, None, anime)


async def test_mikan_advances_past_cached_shows_and_only_charges_unique_requests(mikan_home):
    home = mikan_home
    items = [{"id": i, "updated": "2026-03-15"} for i in range(24)]
    for item in items[:17]:
        home.store.cache_metadata(f"home:mikan:https://example.org:{item['id']}", {"updated": item["updated"]},
                                  -1 if item["id"] == 1 else 3600)
    items[0]["updated"] = "2026-03-16"
    items.insert(17, dict(items[17]))
    errors = []
    await home.mikan_rows(items, 0, errors)
    feed = home.anime.mikan.feed
    assert [call.args[0] for call in feed.await_args_list] == [0, 17, 18, 19]
    feed.reset_mock()
    await home.mikan_rows(items, 0, errors)
    assert [call.args[0] for call in feed.await_args_list] == [20, 21, 22, 23]
    feed.reset_mock()
    await home.mikan_rows(items, 0, errors)
    feed.assert_awaited_once_with(1)
    assert not errors


@pytest.mark.parametrize("code, attempts", [(429, 1), (502, MIKAN_FAILURE_LIMIT)])
async def test_mikan_stops_on_rate_limit_or_consecutive_errors(mikan_home, code, attempts):
    feed = mikan_home.anime.mikan.feed
    feed.side_effect = Problem("暂时不可用", code)
    items = [{"id": i, "updated": "2026-03-15"} for i in range(MIKAN_FEED_BUDGET + 1)]
    errors = []
    assert await mikan_home.mikan_rows(items, 0, errors) == []
    assert feed.await_count == attempts and errors


async def test_mikan_isolates_one_bad_feed_and_keeps_results_on_deadline(mikan_home, monkeypatch):
    now = datetime.now(timezone.utc).isoformat()
    items = [{"id": i, "updated": now, "media": {"id": i + 10, "type": "tv"}} for i in range(4)]
    mikan_home.anime.schedule = AsyncMock(return_value={"days": [{"items": items}]})

    async def release(show_id):
        if show_id == 0:
            raise Problem("单部异常", 502)
        if show_id == 2:
            await asyncio.Event().wait()
        return [{"hash": "1" * 40, "title": "示例 - 03 [1080P]", "published": now}]

    monkeypatch.setattr(local_home, "MIKAN_REFRESH_SECONDS", 0.2)
    mikan_home.anime.mikan.feed.side_effect = release
    _, rows, errors = await asyncio.wait_for(mikan_home.anime_releases(0), timeout=2)
    assert [row["item"] for row in rows] == ["mikan:1"]
    assert errors == ["单部异常", "蜜柑计划请求超时"]
    assert mikan_home.anime.mikan.feed.await_count == 3


async def test_mikan_schedule_alone_cannot_advance_a_resource_timestamp(mikan_home):
    home = mikan_home
    published = time.time() - 86400
    home.store.record_releases([{"hash": "a" * 40, "item": "mikan:1", "published": published,
                                "source": "mikan", "kind": "anime", "title": "示例 - 01"}], 0)
    home.yts = home.eztv = MagicMock(latest=AsyncMock(return_value=[]))
    media = {"type": "tv", "id": 1}
    home.anime.schedule = AsyncMock(return_value={"days": [{"items": [
        {"id": 1, "title": "示例", "media": media, "updated": datetime.now(timezone.utc).isoformat()}]}]})
    entries, errors = await home.collect(0)
    assert not errors and entries["mikan:1"]["media"] == media
    assert entries["mikan:1"]["time"] == published
