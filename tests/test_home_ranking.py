import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from medialink import local_home
from medialink.core import Problem, Store
from medialink.home import LOCAL_KEY, RESOURCE_INDEX_KEY, HomeFeed, public_sections
from medialink.local_home import LocalHome, build_page, eligible, release_entries, search_candidates
from test_local_home import NOON, YEAR, at, detail

NOW = NOON.timestamp()


def indexed(i, kind="movie", hours=1, **changes):
    media = {"type": kind, "id": i}
    row = {"hash": f"{i:040x}", "item": f"imdb:tt{i:06}", "published": at(hours).timestamp(),
           "kind": kind, "quality": "1080P", "year": YEAR}
    found = release_entries([row])[row["item"]]
    info = detail(f"本地{i}", **changes)
    return found, media, info, eligible(found, media, info, NOW)


def chart(i, kind="movie", weekly=1, regional=None, **changes):
    return {**detail(f"榜单{i}", **changes), "type": kind, "id": i, "weekly_rank": weekly, "regional_rank": regional}


def charts(*items):
    return {(item["type"], item["id"]): item for item in items}


def page_with_movies(count):
    groups = {("movie", i): indexed(i) for i in range(1, count + 1)}
    return build_page(groups, charts(*(chart(100 + i, weekly=i) for i in range(1, 8))), NOW, [])


def test_hit_beats_fresh_upload_and_local_identity_wins_over_trending():
    groups = {("movie", 1): indexed(1, hours=0, votes=2, rating=10),
              ("movie", 2): indexed(2, hours=72, votes=700, rating=7.8),
              ("movie", 3): indexed(3, hours=73, votes=700, rating=7.8),
              ("movie", 4): indexed(4, votes=500, rating=4)}
    page = build_page(groups, charts(chart(3), chart(4)), NOW, [])
    assert [x["title"] for x in page["sections"][0]["items"]] == ["本地3", "本地2", "本地1"]
    assert page["featured"][0]["origins"] == ["yts"]
    assert set(page["resource_index"]) == {"movie/1", "movie/2", "movie/3"}
    fallback = build_page(groups, {}, NOW, [])
    assert [x["title"] for x in fallback["sections"][0]["items"]] == ["本地1", "本地2", "本地3"]


def test_returning_drama_needs_current_heat_to_beat_a_premiere():
    groups = {("tv", 1): indexed(1, kind="tv", year=YEAR - 10, last=f"{YEAR}-01-01", votes=5000),
              ("tv", 2): indexed(2, kind="tv", votes=200)}
    regular = build_page(groups, charts(chart(1)), NOW, [])
    trending = build_page(groups, charts(chart(1, "tv")), NOW, [])
    assert regular["sections"][0]["items"][0]["id"] == "tv/2"
    assert trending["sections"][0]["items"][0]["id"] == "tv/1"


@pytest.mark.parametrize("count,positions", [(0, []), (1, []), (2, []), (3, [1]), (6, [1, 5]),
                                              (9, [1, 5, 9]), (16, [1, 5, 9])])
def test_live_slots_are_bounded_and_never_create_resources(count, positions):
    page = page_with_movies(count)
    rows = public_sections(page)
    items = rows[0]["items"] if rows else []
    assert [i for i, item in enumerate(items) if item.get("search_only")] == positions
    assert len(items) == min(12, count + len(positions))
    assert sum(bool(item.get("search_only")) for item in page["featured"]) == bool(positions)
    assert len(page["resource_index"]) == count
    for i in positions:
        item = items[i]
        assert not any(item["counts"].values()) and not item["qualities"]
        assert not {"status", "updated", "updated_year"}.intersection(item)
        assert item["id"] not in page["resource_index"] and item["origins"] == ["tmdb"]


def test_chart_thresholds_keep_regional_hits_and_airing_animation():
    pool = charts(chart(1, "tv"), chart(1), chart(2, votes=19), chart(3, rating=5.9),
                  chart(4, year=YEAR - 3), chart(5, "tv", genres=[10764]), {**chart(6), "poster": None},
                  chart(7, "tv", language="zh", regional=8, votes=5, popularity=10),
                  chart(8, "tv", language="ko", regional=9, votes=5),
                  chart(9, "tv", language="ja", regional=2, year=YEAR - 6, genres=[16]),
                  chart(10, "tv", language="ja", year=YEAR - 6, genres=[16]))
    pools = search_candidates({("movie", 1): indexed(1)}, pool, NOON.date())
    assert {k: [i["id"] for i in items] for k, items in pools.items()} == {"movie": [], "tv": [1, 7], "anime": [9]}


def test_chinese_and_korean_picks_survive_a_busy_global_tv_chart():
    groups = {("tv", i): indexed(i, "tv") for i in range(1, 10)}
    signals = charts(*(chart(i, "tv", weekly=i - 9) for i in range(10, 20)),
                     chart(20, "tv", language="zh", weekly=None, regional=3, votes=10),
                     chart(21, "tv", language="ko", weekly=None, regional=4, votes=10))
    page = build_page(groups, signals, NOW, [])
    assert {x["id"] for x in page["sections"][0]["items"] if x.get("search_only")} == {"tv/10", "tv/20", "tv/21"}


async def test_cached_page_upgrades_once_and_never_exposes_hashes(tmp_path):
    store = Store(tmp_path / "state.db")
    store.configure({"enabled_search_sources": ["nyaa"]})
    store.cache_metadata(LOCAL_KEY, {"indexed": True, "origin": "local"}, 1800)
    page = page_with_movies(16)
    local = SimpleNamespace(home=AsyncMock(return_value=page))
    feed = HomeFeed(store, local)
    await feed.refresh(scheduled=True)
    await feed.refresh(scheduled=True)
    local.home.assert_awaited_once()
    response = await feed.feed()
    assert "hash" not in json.dumps(response) and "resource_index" not in response
    assert sum(bool(c.get("search_only")) for c in response["sections"][0]["items"]) == 3
    assert len(store.cached_metadata(RESOURCE_INDEX_KEY)["data"]) == 16
    store.configure({"enabled_search_sources": []})
    resources = await feed.feed()
    assert "search_only" not in json.dumps(resources)
    assert len(resources["sections"][0]["items"]) == 12


async def test_recheck_previous_hits_without_reusing_stale_cards_or_raising_limit(tmp_path, monkeypatch):
    store = Store(tmp_path / "state.db")
    local = LocalHome(store, None, None, None, None)
    page = page_with_movies(1)
    store.cache_metadata_batch({LOCAL_KEY: {"sections": page["sections"]},
                                RESOURCE_INDEX_KEY: page["resource_index"]}, 1800)
    older = indexed(1, hours=10)[0]
    new = indexed(2, hours=0)[0]
    local.collect = AsyncMock(return_value=({"old": older, "new": new}, []))
    local.resolve = AsyncMock(return_value=None)
    monkeypatch.setattr(local_home, "MAX_LINKED", 1)
    assert not (await local.home())["sections"]
    local.resolve.assert_awaited_once_with(older)
    local.resolve.side_effect = Problem("限流", 429)
    with pytest.raises(Problem, match="限流"):
        await local.home()
