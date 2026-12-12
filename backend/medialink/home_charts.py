"""Optional TMDB list signals for the local homepage, without per-title requests."""

import asyncio
import math
import re
import time
from datetime import date, timedelta

from .core import Problem
from .tmdb import summary, text

CHART_TTL = 1800
REQUEST_TIMEOUT = 4
TOTAL_TIMEOUT = 12


def _charts(today):
    movie = {"primary_release_date.gte": str(today - timedelta(days=130)), "primary_release_date.lte": str(today)}
    # Continued seasons belong here even when the show first premiered years ago.
    tv = {"air_date.gte": str(today - timedelta(days=45)), "air_date.lte": str(today)}
    drama = {"without_genres": "16,10763,10764,10766,10767"}
    return (
        ("movie", None),
        ("tv", None),
        ("movie", {**movie, "with_original_language": "zh"}),
        ("tv", {**tv, "with_original_language": "zh", **drama}),
        ("tv", {**tv, "with_original_language": "zh", "with_genres": "16"}),
        ("tv", {**tv, "with_original_language": "ja", "with_genres": "16"}),
        ("tv", {**tv, "with_original_language": "ko", **drama}),
    )


def _candidate(row, kind, today):
    if not isinstance(row, dict) or row.get("adult") or row.get("media_type", kind) != kind:
        return None
    if type(row.get("id")) is not int or row["id"] <= 0:
        return None
    title_key = "title" if kind == "movie" else "name"
    if not (text(row.get(title_key)) or text(row.get("original_" + title_key))):
        return None
    premiered = text(row.get("release_date" if kind == "movie" else "first_air_date"))
    try:
        start = date.fromisoformat(premiered)
    except ValueError:
        return None
    if start.isoformat() != premiered or start > today:
        return None

    votes, rating = row.get("vote_count", 0), row.get("vote_average", 0)
    popularity = row.get("popularity", 0)
    if type(votes) is not int or votes < 0 or type(rating) not in (int, float) or not 0 <= rating <= 10:
        return None
    if type(popularity) not in (int, float) or popularity < 0:
        return None
    try:
        popularity = float(popularity)
    except OverflowError:
        return None
    if not math.isfinite(popularity):
        return None

    genres, countries = row.get("genre_ids", []), row.get("origin_country", [])
    if not isinstance(genres, list) or not isinstance(countries, list):
        return None
    return {
        **summary(row, kind),
        "genre_ids": [g for g in genres if type(g) is int and g > 0],
        "countries": [c for c in countries if isinstance(c, str) and re.fullmatch("[A-Z]{2}", c)],
        "original_language": text(row.get("original_language")),
        "popularity": popularity,
        "premiered": premiered,
        "weekly_rank": None,
        "regional_rank": None,
    }


async def load_charts(tmdb, today: date) -> dict[tuple[str, int], dict]:
    """Keep original chart positions and combine ranks only for identical TMDB type and ID."""
    fetch = getattr(tmdb, "fetch", None)
    if not callable(fetch):
        return {}
    charts = {}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + TOTAL_TIMEOUT
    for kind, options in _charts(today):
        # A 429 can also be returned as a stale cache hit. Respect the client's shared cooldown.
        cooldown = getattr(tmdb, "wait_until", 0)
        remaining = deadline - loop.time()
        if remaining <= 0 or (isinstance(cooldown, (int, float)) and cooldown > time.time()):
            break
        params = {"language": "zh-CN", "page": 1}
        path = f"/trending/{kind}/week"
        if options:
            path = f"/discover/{kind}"
            params.update({"include_adult": False, "sort_by": "popularity.desc", **options})
        try:
            async with asyncio.timeout(min(remaining, REQUEST_TIMEOUT)):
                reply = await fetch(path, params, CHART_TTL)
        except Problem as exc:
            if exc.code in (401, 403, 429, 503) or "凭据" in exc.message:
                break
            continue
        except (OSError, ValueError):
            # A timeout or a broken response on one optional list must not discard the others.
            continue
        if not isinstance(reply, dict) or reply.get("stale") or not isinstance(reply.get("data"), dict):
            continue
        rows = reply["data"].get("results")
        if not isinstance(rows, list):
            continue
        field = "regional_rank" if options else "weekly_rank"
        for rank, row in enumerate(rows[:20], 1):
            candidate = _candidate(row, kind, today)
            if candidate:
                item = charts.setdefault((kind, candidate["id"]), candidate)
                if item[field] is None or rank < item[field]:
                    item[field] = rank
    return charts
