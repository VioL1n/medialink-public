import asyncio
import json
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from medialink.app import MediaSelection, SearchRequest, create_app
from medialink.core import Store, resource_key
from medialink.home import RESOURCE_INDEX_KEY
from medialink.home_resources import RESOURCE_WINDOW, home_resources
from medialink.search_jobs import SearchEngine
from medialink.sources import extract_resources
from test_medialink import MemoryVault, authenticate
from test_tmdb import movie, resource

MOVIE = MediaSelection(type="movie", id=100)


def release(char="a", source="yts", **changes):
    return {"hash": char * 40, "source": source, "item": "imdb:tt1234567", "title": "Interstellar", "year": 2014,
            "published": time.time() - 10, "quality": "2160P", "kind": "movie", "rating": 8.5, **changes}


def index(store, media, rows, refs=()):
    store.record_releases(rows, 0)
    entries = [{"source": r["source"], "hash": r["hash"], "season": r.get("season")} for r in rows]
    store.cache_metadata(RESOURCE_INDEX_KEY, {media: entries + list(refs)}, 1800)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "state.db")


def test_freshness_identity_seasons_and_origin(store):
    rows = [release("a", "eztv", season=0), release("b", "mikan", season=2), release("c", "mikan"),
            release("d", "eztv", season=2, published=time.time()-RESOURCE_WINDOW-10)]
    index(store, "tv/100", rows, [{"hash": "e"*40, "source": "eztv"}, {"hash": "bad", "source": "yts"}])

    def read(season=None):
        return home_resources(store, MediaSelection(type="tv", id=100, season_number=season), [])

    assert not home_resources(store, MOVIE, [])
    assert {resource_key(item["link"]) for item in read()} == {"magnet:" + c * 40 for c in "abc"}
    assert len(read(0)) == len(read(2)) == 1 and not read(1)
    assert read(2)[0]["sources"][0]["name"] == "蜜柑计划"
    assert read(0)[0]["key"] == "magnet:" + "a" * 40
    assert not home_resources(store, None, [])


def test_telegram_requires_selection_enabled_channel_and_unchanged_resource(store):
    with store.connect() as db:
        db.execute("INSERT INTO channels(id,peer,title) VALUES ('1','example','Example')")
    published = datetime.now(timezone.utc).isoformat()
    post = "Interstellar 2014\nhttps://115.com/s/abc?password=xy12\nmagnet:?xt=urn:btih:"+"a"*40
    origin = {"provider": "telegram", "name": "Example", "url": "https://t.me/example/10"}
    resources = extract_resources(post, origin=origin, published=published)
    store.put_message("1", 10, post, resources, published)
    refs = [{"source": "telegram", "channel_id": "1", "message_id": 10, "key": r["key"]} for r in resources]
    index(store, "movie/100", [release()], refs)

    def read(sources=("telegram",)):
        return home_resources(store, MOVIE, sources)

    assert len(read([])) == 1 and "telegram" not in str(read([]))
    merged = {item["kind"]: item for item in read()}
    assert len(read()) == 2 and merged["share"]["password"] == "xy12"
    assert {s["provider"] for s in merged["magnet"]["sources"]} == {"home", "telegram", "yts"}
    store.configure({"enabled_search_sources": []})
    assert len(read()) == 1
    store.configure({"enabled_search_sources": ["telegram"]})
    store.channel("1", enabled=0)
    assert len(read()) == 1
    store.channel("1", enabled=1)
    changed = extract_resources("Updated\nhttps://115.com/s/different", origin=origin, published=published)
    store.put_message("1", 10, "edited", changed, published)
    assert len(read()) == 1
    store.put_message("1", 10, post, resources, "2000-01-01T00:00:00Z")
    assert len(read()) == 1
    store.put_message("1", 10, None, [], None)
    assert len(read()) == 1


async def test_archived_hits_precede_slow_metadata_then_merge_with_live_hits(store):
    index(store, "movie/100", [release()])
    wait = asyncio.Event()

    async def delayed(*args):
        await wait.wait()
        return movie()

    tmdb = AsyncMock()
    tmdb.state.return_value = {"tmdb_configured": True}
    tmdb.detail.side_effect = delayed
    source = AsyncMock()
    source.search.return_value = [{**resource(), "resolution": None, "size": "1 GiB"}, resource(suffix="b")]
    engine = SearchEngine({"knaben": source}, tmdb, store)
    request = SearchRequest(query="Interstellar", media=MOVIE, sources=["knaben"], include_home=True)
    job = {"events": [], "results": [], "done": False}
    running = asyncio.create_task(engine.execute(request, job))
    async with asyncio.timeout(3):
        while not job["events"]:
            await asyncio.sleep(0.005)
        assert job["events"][0]["provider"] == "home" and job["results"][0]["resolution"] == "2160P"
        assert not job["done"] and not source.search.await_count
        wait.set()
        await running
    assert len(job["results"]) == 2 and job["done"]
    merged = job["results"][0]
    assert merged["size"] == "1 GiB" and merged["resolution"] == "2160P" and merged["published"]
    assert merged["match"]["status"] == "matched"
    assert {s["provider"] for s in merged["sources"]} == {"home", "knaben", "yts"}


async def test_unavailable_metadata_or_index_keeps_the_other_results(store, monkeypatch):
    index(store, "movie/100", [release()])
    tmdb, source = AsyncMock(), AsyncMock()
    tmdb.state.side_effect = TimeoutError
    source.search.return_value = [resource(suffix="b")]
    engine = SearchEngine({"knaben": source}, tmdb, store)
    request = SearchRequest(query="Interstellar", media=MOVIE, sources=["knaben"], include_home=True)
    job = {"events": []}
    await engine.execute(request, job)
    assert job["done"] and len(job["results"]) == 2
    assert job["metadata"]["status"] == "error"

    def unavailable(*args):
        raise OSError("cannot read database")

    monkeypatch.setattr("medialink.search_jobs.home_resources", unavailable)
    job = {"events": []}
    await engine.execute(request, job)
    assert job["done"] and [item["key"] for item in job["results"]] == ["magnet:" + "b"*40]
    assert any(e.get("provider") == "home" and e["status"] == "error" for e in job["events"])


def test_home_only_search_round_trip_from_feed_to_sse(store):
    store.configure({"enabled_search_sources": []})
    app = create_app(store, MemoryVault(), start_workers=False)
    year = datetime.now().year
    app.state.home.douban = None
    app.state.home.local.yts.latest = AsyncMock(return_value=[release(year=year)])
    app.state.home.local.eztv.latest = AsyncMock(return_value=[])
    app.state.home.local.anime.schedule = AsyncMock(return_value={"days": []})
    app.state.tmdb.find_imdb = AsyncMock(return_value={"type": "movie", "id": 100})
    app.state.tmdb.detail = AsyncMock(return_value={**movie(year=year), "popularity": 50})
    body = {"query": "Interstellar", "sources": [], "include_home": True}
    with TestClient(app) as client:
        authenticate(client)
        refreshed = client.post("/api/v1/home/refresh")
        assert refreshed.status_code == 200 and "resource_index" not in refreshed.text and "a"*40 not in refreshed.text
        assert client.post("/api/v1/search", json=body).status_code == 422
        body["media"] = refreshed.json()["sections"][0]["items"][0]["media"]
        app.state.tmdb.state = AsyncMock(return_value={"tmdb_configured": True})
        app.state.tmdb.detail = AsyncMock(side_effect=TimeoutError)
        response = client.post("/api/v1/search", json=body)
        assert response.status_code == 200
        text = client.get("/api/v1/search/"+response.json()["id"]+"/events").text
        result = json.loads(text.split("event: done\ndata: ")[1].split("\n")[0])["results"]
        assert len(result) == 1 and result[0]["key"] == "magnet:"+"a"*40
        assert client.post("/api/v1/search", json={**body, "sources": ["telegram"]}).status_code == 422
