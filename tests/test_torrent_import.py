"""Local .torrent uploads and TorBT results share one trusted preview and task."""
import hashlib
import json
from pathlib import Path, PurePosixPath
from unittest.mock import AsyncMock

import httpx
import libtorrent as lt
from medialink.core import SEARCH_SOURCE_IDS, resource_key
from medialink.torrent_files import MAX_TORRENT_BYTES
from test_magnet_selection import TREE, TreeOpenList
from test_medialink import authenticate, drive
from test_torbt import page, row

pytest_plugins = ["test_medialink"]
ENDPOINT = "/api/v1/magnets/torrent"
MIME = {"Content-Type": "application/x-bittorrent"}


def sample_torrent():
    files = [{b"path": [s.encode() for s in f["path"].split("/")[1:]], b"length": f["size"]} for f in TREE]
    info = {b"name": "合集".encode(), b"files": files, b"piece length": 16384,
            b"pieces": hashlib.sha1(bytes(sum(f["size"] for f in TREE))).digest()}
    return lt.bencode({b"announce": b"https://tracker.example/private-token", b"info": info})


def test_upload_validation_and_stream_limit(client, store):
    assert client.post(ENDPOINT, content=b"bad", headers=MIME).status_code == 401
    authenticate(client)
    assert client.post(ENDPOINT, content=b"bad", headers={**MIME, "Origin": "https://other.example"}).status_code == 403
    assert client.post(ENDPOINT, json={"url": "https://example.org/demo.torrent"}).status_code == 415
    for body in [b"", b"this-is-not-a-torrent"]:
        assert client.post(ENDPOINT, content=body, headers=MIME).status_code == 422
    for body in [bytes(MAX_TORRENT_BYTES + 1), iter([bytes(MAX_TORRENT_BYTES), b"x"])]:
        assert client.post(ENDPOINT, content=body, headers=MIME).status_code == 413
    with store.connect() as db:
        assert not db.execute("SELECT 1 FROM metadata_cache WHERE key LIKE 'magnet-preview:%'").fetchall()
    assert not store.tasks()


async def test_torrent_preview_selection_and_ingest_with_simulated_115(client, store, monkeypatch):
    authenticate(client)
    app = client.app.state
    app.magnets.resolve = AsyncMock(side_effect=AssertionError("unexpected DHT lookup"))
    remote = TreeOpenList()
    remote.offline = AsyncMock(wraps=remote.offline)
    app.worker.openlist = remote
    notify = AsyncMock()
    monkeypatch.setattr("medialink.worker.refresh_emby", notify)
    response = client.post(ENDPOINT, content=sample_torrent(), headers=MIME)
    assert response.status_code == 200
    result = response.json()
    preview, link = result["preview"], result["link"]
    assert result["title"] == preview["root"] == "合集"
    assert link == "magnet:?xt=urn:btih:" + preview["infohash"]
    assert "private-token" not in response.text
    assert len(preview["files"]) == len(TREE)
    assert not store.tasks()
    assert client.post("/api/v1/magnets/preview", json={"link": link + "&dn=Other"}).json() == preview
    app.magnets.resolve.assert_not_awaited()
    assert not app.magnets.engines
    with store.connect() as db:
        assert "private-token" not in db.execute("SELECT data FROM metadata_cache WHERE key LIKE 'magnet-preview:%'").fetchone()[0]
    chosen = [preview["files"][i]["id"] for i in (0, 1, 3)]
    payload = {"title": result["title"], "link": link, "target": "/115/infuse",
               "magnet_selection": {"preview_id": preview["preview_id"], "selected_ids": chosen}}
    assert client.post("/api/v1/tasks", json={**payload, "link": "magnet:?xt=urn:btih:" + "b"*40}).status_code == 409
    task = client.post("/api/v1/tasks", json=payload).json()
    assert task["state"] == "queued" and task["selection"]["selected_count"] == 3
    assert client.post("/api/v1/tasks", json={**payload, "link": link + "&dn=Other"}).json()["id"] == task["id"]
    assert len(store.tasks()) == 1
    remote.offline.assert_not_awaited()
    checked = await drive(app.worker, task, "scanning", iterations=100)
    assert checked["state"] == "scanning"
    assert checked["payload"]["retained_count"] == 2
    remote.offline.assert_awaited_once()
    assert remote.offline.await_args.args[0] == link
    assert {i["size"] for i in await app.worker.file_manifest("/115/infuse")} == {100, 30, 150}
    for video in checked["payload"]["videos"]:
        strm = Path(store.settings()["strm_local"]) / "infuse" / PurePosixPath(video).with_suffix(".strm")
        strm.parent.mkdir(parents=True, exist_ok=True)
        strm.write_text("simulated")
    assert (await drive(app.worker, checked))["state"] == "completed"
    notify.assert_awaited_once()


def test_six_sources_torbt_sse_dedup_and_local_torrent(client, store, monkeypatch):
    authenticate(client)
    state = client.app.state
    result = client.post(ENDPOINT, content=sample_torrent(), headers=MIME).json()
    digest = result["preview"]["infohash"]
    saved = client.patch("/api/v1/settings", json={"torbt_url": "https://torbt.example/"})
    assert saved.json()["torbt_url"] == "https://torbt.example"
    accessed = []

    def respond(request):
        accessed.append(str(request.url))
        return httpx.Response(200, text=page(row("Example.2025.2160p", "/magnet/" + digest)))

    monkeypatch.setattr(state.torbt, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    for src in (state.knaben, state.limetorrents, state.telegram, state.nyaa):
        src.search = AsyncMock(return_value=[])
    state.nyaa.search.return_value = [{
        "key": resource_key(result["link"]), "link": result["link"] + "&dn=test", "title": "Example",
        "kind": "magnet", "sources": [{"provider": "nyaa", "name": "Nyaa", "url": "https://example.org/1"}],
    }]
    job = client.post("/api/v1/search", json={"query": "Example", "sources": list(SEARCH_SOURCE_IDS),
                                              "use_tmdb": False}).json()
    events = client.get("/api/v1/search/" + job["id"] + "/events").text
    assert accessed == ["https://torbt.example/search/Example"]
    resources = json.loads(events.split("event: done\ndata: ")[1].splitlines()[0])["results"]
    assert len(resources) == 1
    assert {s["provider"] for s in resources[0]["sources"]} == {"torbt", "nyaa"}
    assert client.post("/api/v1/magnets/preview", json={"link": resources[0]["link"]}).json() == result["preview"]
    assert not store.tasks()
