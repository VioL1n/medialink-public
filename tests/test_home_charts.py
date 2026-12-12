import asyncio
import time
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from medialink import home_charts
from medialink.core import Problem
from medialink.home_charts import load_charts
from medialink.tmdb import summary

TODAY = date(2026, 12, 12)


def movie(mid, **changes):
    return {"id": mid, "title": "测试影片", "original_title": "Film", "release_date": "2026-12-12",
            "original_language": "zh", "genre_ids": [18], "popularity": 42, "adult": False,
            "vote_count": 80, "vote_average": 7.8, "poster_path": "/film.jpg", **changes}


def tv(mid, **changes):
    return {"id": mid, "name": "长篇剧集", "first_air_date": "2018-01-02", "genre_ids": [18],
            "origin_country": ["CN"], "original_language": "zh", "popularity": 10.4, **changes}


def reply(*rows, stale=False):
    return {"data": {"results": list(rows)}, "stale": stale}


async def test_exact_chart_queries_no_individual_lookups():
    client = SimpleNamespace(fetch=AsyncMock(return_value=reply()))
    assert await load_charts(client, TODAY) == {}
    week = {"language": "zh-CN", "page": 1}
    popular = {**week, "include_adult": False, "sort_by": "popularity.desc"}
    films = {**popular, "primary_release_date.gte": "2026-08-04", "primary_release_date.lte": "2026-12-12"}
    shows = {**popular, "air_date.gte": "2026-10-28", "air_date.lte": "2026-12-12"}
    drama = {**shows, "without_genres": "16,10763,10764,10766,10767"}
    anime = {**shows, "with_genres": "16"}
    assert client.fetch.await_args_list == [
        call("/trending/movie/week", week, 1800),
        call("/trending/tv/week", week, 1800),
        call("/discover/movie", {**films, "with_original_language": "zh"}, 1800),
        call("/discover/tv", {**drama, "with_original_language": "zh"}, 1800),
        call("/discover/tv", {**anime, "with_original_language": "zh"}, 1800),
        call("/discover/tv", {**anime, "with_original_language": "ja"}, 1800),
        call("/discover/tv", {**drama, "with_original_language": "ko"}, 1800),
    ]


async def test_preserves_positions_and_merges_ranks_by_type_and_id():
    film = movie(9, media_type="movie")
    client = SimpleNamespace(fetch=AsyncMock(side_effect=[
        reply(movie(3, adult=True), film, film), reply(tv(9)),
        reply(movie(9)), reply(tv(11), tv(9)), reply(), reply(), reply(),
    ]))
    charts = await load_charts(client, TODAY)
    assert set(charts) == {("movie", 9), ("tv", 9), ("tv", 11)}
    assert charts["movie", 9] == {
        **summary(film), "genre_ids": [18], "countries": [], "original_language": "zh",
        "popularity": 42.0, "premiered": "2026-12-12", "weekly_rank": 2, "regional_rank": 1,
    }
    assert type(charts["movie", 9]["popularity"]) is float
    assert charts["tv", 9]["weekly_rank"] == 1 and charts["tv", 9]["regional_rank"] == 2
    assert charts["tv", 11]["premiered"] == "2018-01-02"  # recent broadcast of an older series
    assert charts["tv", 11]["countries"] == ["CN"]
    assert charts["tv", 11]["weekly_rank"] is None and charts["tv", 11]["regional_rank"] == 1


async def test_invalid_rows_never_shift_or_extend_top_twenty():
    rows = [
        None, {}, "film", movie(0), movie(True), movie(-1), movie("7"), movie(8, media_type="person"),
        movie(9, media_type="tv"), movie(10, release_date="2026-12-13"), movie(11, release_date="2026-02-30"),
        movie(12, release_date=""), movie(13, vote_average=11), movie(14, vote_count=-1),
        movie(15, popularity=float("nan")), movie(16, popularity=float("inf")), movie(17, popularity=10**400),
        movie(18, popularity="20"), movie(19, title="", original_title=""), movie(20), movie(21),
    ]
    client = SimpleNamespace(fetch=AsyncMock(side_effect=[
        reply(*rows), reply(tv(1, first_air_date="2026-12-13"), tv(2, genre_ids=[16, None, True, "18"],
                                                                  origin_country=["JP", None, "bad"])),
        reply(), reply(), reply(), reply(), reply(),
    ]))
    charts = await load_charts(client, TODAY)
    assert set(charts) == {("movie", 20), ("tv", 2)}
    assert charts["movie", 20]["weekly_rank"] == 20 and charts["movie", 20]["regional_rank"] is None
    assert charts["tv", 2]["genre_ids"] == [16] and charts["tv", 2]["countries"] == ["JP"]


async def test_malformed_stale_or_unavailable_lists_leave_other_lists_intact():
    assert await load_charts(object(), TODAY) == {}
    client = SimpleNamespace(fetch=AsyncMock(side_effect=[
        reply(movie(1)), reply(tv(1), stale=True), Problem("不可用", 502), {"data": None},
        {"data": {"results": None}}, TimeoutError(), reply(tv(2, original_language="ko")),
    ]))
    charts = await load_charts(client, TODAY)
    assert set(charts) == {("movie", 1), ("tv", 2)}
    assert charts["tv", 2]["regional_rank"] == 1


@pytest.mark.parametrize("code, message", [
    (401, "认证失败"), (403, "禁止访问"), (429, "限流"), (503, "未配置"), (502, "TMDB 凭据无效"),
])
async def test_authentication_or_rate_limit_stops_after_previous_successes(code, message):
    client = SimpleNamespace(fetch=AsyncMock(side_effect=[reply(movie(1)), Problem(message, code)]))
    assert set(await load_charts(client, TODAY)) == {("movie", 1)}
    assert client.fetch.await_count == 2


async def test_stale_cache_returned_during_rate_limit_stops_other_requests():
    client = SimpleNamespace(wait_until=0)

    async def limited(*args):
        client.wait_until = time.time() + 60
        return reply(movie(1), stale=True)

    client.fetch = AsyncMock(side_effect=limited)
    assert await load_charts(client, TODAY) == {}
    assert await load_charts(client, TODAY) == {}
    assert client.fetch.await_count == 1


async def test_individual_timeout_continues_but_total_budget_stops(monkeypatch):
    async def fetch(path, *_):
        if path == "/trending/tv/week":
            return reply(tv(1))
        await asyncio.Event().wait()

    client = SimpleNamespace(fetch=AsyncMock(side_effect=fetch))
    monkeypatch.setattr(home_charts, "REQUEST_TIMEOUT", .01)
    assert set(await load_charts(client, TODAY)) == {("tv", 1)}
    assert client.fetch.await_count == 7
    client.fetch.reset_mock()
    monkeypatch.setattr(home_charts, "TOTAL_TIMEOUT", .01)
    monkeypatch.setattr(home_charts, "REQUEST_TIMEOUT", 1)
    assert await load_charts(client, TODAY) == {}
    assert client.fetch.await_count == 1


async def test_homepage_cancellation_is_not_swallowed():
    client = SimpleNamespace(fetch=AsyncMock(side_effect=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        await load_charts(client, TODAY)
