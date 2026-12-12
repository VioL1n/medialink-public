from pathlib import Path
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from medialink.app import create_app
from medialink.core import Problem, Store
from medialink.episode_matching import conflicts, match_episodes
from medialink.local_metadata import LocalMetadata
from medialink.naming import build_plan, file_id
from medialink.sidecars import restore_local
from medialink.tmdb import TMDB, image_url
from test_curation import GB, MOVIE, TV, library
from test_medialink import MemoryVault, authenticate, drive
from test_placement import TARGET, create, write_strm

pytest_plugins = ["test_medialink"]
SOURCE = "Example.S03E04.The.Last.Volume.1080p.WEB-DL.mkv"
SERIES = {**TV, "seasons": {"1": 60, "0": 2}}
JPEG = b"\xff\xd8\xff" + b"picture"


def catalog(store):
    tmdb = TMDB(store, MemoryVault())
    tmdb.detail = AsyncMock(return_value={**SERIES, "overview": "A < B & C\x00", "poster": image_url("/show.jpg"),
                                          "backdrop": image_url("/back.jpg", "w1280")})
    tmdb.image = AsyncMock(return_value=(JPEG, "image/jpeg"))

    async def season(series, number, language="zh-CN"):
        assert series == TV["id"] and number == 1
        rows = {n: {"name": title, "id": 1000 + n, "season_number": number, "episode_number": n,
                    "still_path": f"/still{n}.jpg", "air_date": "2026-10-23"} for n, title in [
                        (1, "起点"), (2, "The Other"), (52, "最后一册" if language == "zh-CN" else "The Last Volume")]}
        return {"id": 989, "name": "第一季", "episodes": rows, "poster_path": "/season.jpg"}

    tmdb.season = AsyncMock(side_effect=season)
    return tmdb


def ready(store, media=SERIES, source="Show.S01E01.mkv", naming=None):
    naming = naming or library([{"path": source, "size": GB}], media, season_number=1)
    videos = [item["destination"] for item in naming["plan"] if item["kind"] == "video"]
    task = store.create_task(source, TARGET, {"kind": "magnet", "naming": naming, "pipeline": 2, "videos": videos})
    task = store.update_task(task["id"], "completed")
    write_strm(store, task)
    return task, Path(store.settings()["strm_local"]) / "infuse/电视剧" / Path(videos[0]).with_suffix(".strm")


async def test_move_scan_scrape_notify_recover_and_fill_only_missing(store, monkeypatch):
    worker, task, ol = create(store)
    tmdb = catalog(store)
    worker.metadata = LocalMetadata(store, tmdb)
    root = Path(store.settings()["strm_local"])
    notified = []

    async def notify(*args):
        assert len(list(root.rglob("*.nfo"))) == 4
        notified.append(True)

    monkeypatch.setattr("medialink.worker.refresh_emby", notify)
    task = await drive(worker, task, "scanning", iterations=65)
    assert not root.exists()
    write_strm(store, task)
    task = await drive(worker, task)
    report = task["payload"]["metadata"]
    assert report["status"] == "ready" and report["nfo"] == 4 and report["images"] == 5
    assert notified == [True] and tmdb.season.await_count == 1
    series = next(root.rglob("tvshow.nfo"))
    node = ET.parse(series)
    assert node.findtext("plot") == "A < B & C" and node.findtext("lockdata") == "true"
    assert node.findtext("uniqueid") == str(TV["id"]) and node.getroot().tag == "tvshow"
    episodes = list(root.rglob("*S01E*.nfo"))
    assert {ET.parse(file).findtext("episode") for file in episodes} == {"1", "2"}
    assert not list(root.rglob("*.ass.nfo"))
    # OpenList sync removes every non-source file. Recovery must work offline after restart.
    generated = {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and p.suffix != ".strm"}
    for file in generated:
        file.unlink()
    assert restore_local(Store(store.path)) == 9
    assert all(p.read_bytes() == content for p, content in generated.items())
    episodes[0].write_text("manual")
    episodes[1].unlink()
    assert restore_local(store) == 1 and episodes[0].read_text() == "manual"
    moves = list(ol.library_moves)
    assert (await worker.rescrape(task["id"]))["state"] == "scraping"
    result = await drive(worker, task)
    assert result["payload"]["metadata"]["existing"] == 4 and episodes[0].read_text() == "manual"
    assert moves == ol.library_moves and ol.offline_calls == 1 and len(notified) == 2
    for stream in root.rglob("*.strm"):
        stream.unlink()
    series.unlink()
    assert not restore_local(store) and not series.exists()


@pytest.mark.parametrize("separate", [True, False])
async def test_artwork_survives_removal_of_first_episode(store, separate):
    scraper = LocalMetadata(store, catalog(store))
    if separate:
        first, stream = ready(store)
        await scraper.scrape(first)
        second, _ = ready(store, source="Show.S01E02.mkv")
        await scraper.scrape(second)
    else:
        naming = library([{"path": f"Show.S01E0{n}.mkv", "size": GB} for n in (1, 2)], SERIES, season_number=1)
        task, stream = ready(store, naming=naming)
        await scraper.scrape(task)
    stream.unlink()
    posters = [stream.parent / "poster.jpg", stream.parent.parent / "poster.jpg"]
    for path in posters:
        path.unlink()
    assert restore_local(store) == 2
    assert all(path.read_bytes() == JPEG for path in posters)
    posters[0].unlink()
    posters[0].with_suffix(".png").write_bytes(b"custom")
    assert restore_local(store) == 0 and not posters[0].exists()


@pytest.mark.parametrize("existing", [True, False])
async def test_movie_compound_stream_existing_art_and_nfo(store, existing):
    task, stream = ready(store, MOVIE, "Movie.2160p.mkv")
    stream = stream.rename(stream.with_suffix(".mkv.strm"))
    tmdb = catalog(store)
    tmdb.detail.return_value = {**MOVIE, "cast": [{"name": "A & B", "character": "友人"}],
                                "poster": image_url("/movie.jpg")}
    if existing:
        (stream.parent / "movie.nfo").write_text("hand edited")
    (stream.parent / "poster.jpg").write_bytes(b"custom")
    result = await LocalMetadata(store, tmdb).scrape(task)
    assert result["status"] == "ready" and (stream.parent / "poster.jpg").read_bytes() == b"custom"
    if existing:
        assert (stream.parent / "movie.nfo").read_text() == "hand edited" and not stream.with_suffix(".nfo").exists()
    else:
        movie = ET.parse(stream.with_suffix(".nfo"))
        assert movie.getroot().tag == "movie" and movie.findtext("actor/name") == "A & B"
        assert movie.findtext("tmdbid") == str(MOVIE["id"])
    tmdb.season.assert_not_awaited()


async def test_fallback_does_not_block_or_repeat_cloud_work(store, monkeypatch):
    task, stream = ready(store)
    worker, _, ol = create(store)
    worker.tmdb.detail = AsyncMock(side_effect=Problem("TMDB 不可用", 502))
    notify = AsyncMock()
    monkeypatch.setattr("medialink.worker.refresh_emby", notify)
    await worker.rescrape(task["id"])
    task = await drive(worker, task)
    assert task["state"] == "completed" and task["payload"]["metadata"]["status"] == "fallback"
    notify.assert_awaited_once()
    assert not ol.offline_calls and not ol.library_moves and not stream.with_suffix(".nfo").exists()
    store.configure({"local_metadata": False})
    with pytest.raises(Problem):
        await worker.rescrape(task["id"])


async def test_no_write_through_symlinks_or_missing_strm(store, tmp_path):
    task, stream = ready(store)
    outside = tmp_path / "outside"
    stream.parent.rename(outside)
    stream.parent.symlink_to(outside)
    result = await LocalMetadata(store, catalog(store)).scrape(task)
    assert result["status"] == "fallback" and not list(outside.glob("*.nfo"))
    stream.parent.unlink()
    outside.rename(stream.parent)
    stream.unlink()
    assert (await LocalMetadata(store, catalog(store)).scrape(task))["status"] == "fallback"
    assert not list(stream.parent.parent.rglob("*.nfo"))


def conflict_plan(path=SOURCE):
    return library([{"path": path, "size": GB}], SERIES, season_number=1)


async def test_verify_translated_title_and_learn_existing_subscription_layout(store):
    tmdb = catalog(store)
    llm = AsyncMock()
    feed = {"id": "my-subscription", "episode": 52}
    naming = await match_episodes(conflict_plan(), tmdb, llm, feed)
    assert naming["plan"][0]["episode_number"] == 52 and not naming["errors"]
    for n in [1, 2]:
        task = store.create_task(str(n), TARGET, {"subscription": {**feed, "episode": n + 48},
            "naming": {"media": SERIES, "season_number": 3, "overrides": {"one": {"season_number": 3, "episode_number": n}}}})
        store.update_task(task["id"], "completed")
    naming = await match_episodes(conflict_plan(), tmdb, llm, feed)
    item = build_plan(naming)["plan"][0]
    assert (item["season_number"], item["episode_number"], item["tmdb_episode"]) == (3, 4, 52)
    assert not naming["errors"] and not item.get("match_review")
    llm.suggest.assert_not_awaited()
    task, path = ready(store, naming=naming)
    result = await LocalMetadata(store, tmdb).scrape(task)
    assert result["status"] == "ready" and "Season 03" in str(path)
    node = ET.parse(path.with_suffix(".nfo"))
    assert node.findtext("title") == "最后一册" and node.findtext("season") == "3" and node.findtext("episode") == "4"
    assert node.findtext("tmdbid") == "1052"
    assert not ET.parse(path.parent / "season.nfo").findtext("tmdbid")
    assert (await match_episodes(conflict_plan(), tmdb, llm, {**feed, "episode": 55}))["errors"]
    item["tmdb_episode_id"] = 9999
    path.with_suffix(".nfo").unlink()
    task["payload"]["naming"]["plan"][0] = item
    # A different library root has no cached assets.
    store.configure({"strm_local": str(store.path.parent / "new")})
    write_strm(store, task)
    assert (await LocalMetadata(store, tmdb).scrape(task))["status"] == "partial"
    assert not list((store.path.parent / "new").rglob("*S03E04.nfo"))


async def test_model_only_conflict_requires_review_and_valid_catalog_id(store):
    source = "Example.S03E04.Last.Book.1080p.mkv"
    worker, task, _ = create(store, media=SERIES, tree=[{"path": source, "size": GB}])
    store.configure({"llm_enabled": True})
    worker.tmdb = catalog(store)
    worker.llm.suggest = AsyncMock(return_value={file_id(source): {"episode_number": 52, "reason": "译名相似"}})
    naming = {**task["payload"]["naming"], "season_number": 1}
    store.update_task(task["id"], naming=naming)
    await drive(worker, task, "naming_analyzing")
    await worker.naming_jobs[task["id"]]
    latest = store.task(task["id"])
    assert latest["state"] == "naming_review"
    assert latest["payload"]["naming"]["plan"][0]["match_review"]
    assert "episode_titles" in worker.llm.suggest.call_args.args[0]["media"]
    worker.llm.suggest.return_value = {file_id(source): {"episode_number": 37}}
    assert (await match_episodes(conflict_plan(source), worker.tmdb, worker.llm))["errors"]
    assert not conflicts(conflict_plan("S03E04-E05.mkv"))
    assert not conflicts(conflict_plan("Season 2/S03E04.mkv"))


async def test_season_checks_identity_and_duplicate_numbers(store):
    tmdb = TMDB(store, MemoryVault())
    row = {"id": 123, "episode_number": 1, "season_number": 1}
    payload = {"id": 999, "season_number": 1, "episodes": [row, {**row, "show_id": 777}]}
    tmdb.fetch = AsyncMock(return_value={"data": payload, "stale": False})
    assert (await tmdb.season(99, 1))["episodes"] == {1: row}
    with pytest.raises(Problem):
        await tmdb.season(99, 2)
    payload["episodes"].append(row)
    with pytest.raises(Problem):
        await tmdb.season(99, 1)


def test_settings_and_task_api(store):
    task, _ = ready(store)
    path = "/api/v1/tasks/" + task["id"] + "/metadata"
    with TestClient(create_app(store, MemoryVault(), start_workers=False)) as client:
        assert client.post(path).status_code == 401
        authenticate(client)
        assert client.get("/api/v1/settings").json()["local_metadata"] is True
        assert client.patch("/api/v1/settings", json={"local_metadata": "yes"}).status_code == 422
        assert client.patch("/api/v1/settings", json={"strm_local": "relative"}).status_code == 422
        assert client.patch("/api/v1/settings", json={"local_metadata": False}).status_code == 200
        assert client.post(path).status_code == 409
        client.patch("/api/v1/settings", json={"local_metadata": True})
        store.configure({"mount_root": "/old-mount"})
        assert client.post(path).status_code == 409
        store.configure({"mount_root": "/115"})
        assert client.post(path).json()["state"] == "scraping"
        assert client.post(path).status_code == 409


def test_bulk_matching_excludes_pending_review_locked_or_unrelated_tasks(store):
    def add(key, **flags):
        task = store.create_task(key, TARGET, {"kind": "magnet", "pipeline": 2, "naming": {**conflict_plan(), **flags}})
        return store.update_task(task["id"], "needs_attention", resume_state="naming_planning")["id"]

    ids = [add("eligible"), add("manual", review_required=True), add("locked", locked=True),
           add("already_matched", llm={"status": "completed"}), add("approved", preview={"confirmed": True})]
    with TestClient(create_app(store, MemoryVault(), start_workers=False)) as client:
        authenticate(client)
        response = client.post("/api/v1/tasks/match-episodes", json=ids + ids)
        assert response.json() == {"queued": 1}
        assert store.task(ids[0])["state"] == "naming_planning"
        assert all(store.task(key)["state"] == "needs_attention" for key in ids[1:])
        assert client.post("/api/v1/tasks/match-episodes", json=ids).json() == {"queued": 0}


async def test_image_retry_smaller_size_does_not_block_metadata(store):
    task, stream = ready(store, MOVIE, "Movie.2160p.mkv")
    tmdb = catalog(store)
    tmdb.detail.return_value = {**MOVIE, "poster": image_url("/movie.jpg")}
    tmdb.image.side_effect = [Problem("网络错误", 502), (JPEG, "image/jpeg")]
    result = await LocalMetadata(store, tmdb).scrape(task)
    assert result["status"] == "ready" and result["images"] == 1
    assert (stream.parent / "poster.jpg").read_bytes() == JPEG
    assert [call.args[0] for call in tmdb.image.await_args_list] == ["w500", "w342"]
