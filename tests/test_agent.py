"""Offline API tests with the real search engine, preview store and submission checks."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from medialink.agent_intent import AgentIntent
from medialink.app import create_app
from medialink.core import Problem, Store, resource_key
from medialink.magnets import preview_snapshot
from test_medialink import MAGNET, MemoryVault, authenticate
from test_naming import MOVIE, TV

ROOT = "/api/v1/agent"
FILM = {**MOVIE, "year": 2014, "updated": 1, "stale": False}
SERIES = {**TV, "year": 2008, "seasons": [{"number": 1, "episodes": 7}, {"number": 2, "episodes": 13}],
          "updated": 1, "stale": False}
SHARE = "https://115.com/s/privateshare"
TARGET = "/115/infuse/电影"


def release(title="星际穿越 2014 4K REMUX", link=MAGNET, size="52 GB"):
    key = resource_key(link)
    return {"title": title, "kind": key.split(":")[0], "link": link, "password": "c0de", "key": key,
            "sources": [{"provider": "nyaa", "name": "Nyaa", "url": "https://test.invalid/private-source"}],
            "size": size, "published": None}


def configure(app, store):
    store.configure({"llm_agent_enabled": True, "llm_model": "test", "enabled_search_sources": ["nyaa"]})
    app.state.llm.vault.set("llm-api-key", "test-secret")
    app.state.llm.agent_intent = AsyncMock(return_value=AgentIntent(action="ingest", title="星际穿越"))
    app.state.llm.suggest = AsyncMock(side_effect=AssertionError("naming LLM must be off"))
    app.state.tmdb.state = AsyncMock(return_value={"tmdb_configured": True})
    app.state.tmdb.search = AsyncMock(return_value={"items": [FILM], "total_pages": 1})
    app.state.tmdb.detail = AsyncMock(return_value=FILM)
    app.state.nyaa.search = AsyncMock(return_value=[release()])
    app.state.openlist.get = AsyncMock(return_value={"is_dir": True})
    app.state.openlist.entries = AsyncMock(return_value=[{"name": "电影", "is_dir": True}])
    app.state.openlist.offline = AsyncMock(side_effect=AssertionError("no real jobs"))
    app.state.p115.receive = AsyncMock(side_effect=AssertionError("no real transfers"))
    app.state.p115.share_entries = AsyncMock(return_value=[{"name": "Interstellar.2014.1080p.mkv", "id": "1",
                                                          "is_dir": False, "size": 10 * 1024**3}])
    app.state.magnets.resolve = AsyncMock(return_value=preview_snapshot("a" * 40, None, [
        {"path": "Interstellar.2014.2160p.mkv", "size": 50 * 1024**3},
        {"path": "Interstellar.2014.2160p.zh.srt", "size": 4000}]))


@pytest.fixture
def assistant(tmp_path):
    store = Store(tmp_path / "state.db")
    app = create_app(store, MemoryVault(), start_workers=False)
    configure(app, store)
    with TestClient(app) as client:
        authenticate(client)
        yield client, app.state, store
    app.state.openlist.offline.assert_not_awaited()
    app.state.p115.receive.assert_not_awaited()


def turn(client, text=None, session=None, *, failed=False, **kwargs):
    payload = {**kwargs, "session_id": session, "text": text}
    job = client.post(ROOT + "/turns", json=payload)
    assert job.is_success, job.text
    events = client.get(ROOT + f"/turns/{job.json()['id']}/events")
    assert events.is_success, events.text
    parts = [item.splitlines() for item in events.text.strip().split("\n\n") if item.startswith("event: ")]
    assert parts[-1][0] == "event: done"
    assert parts[-2][0] == ("event: failure" if failed else "event: result"), events.text
    return job.json()["session_id"], json.loads(parts[-2][1].removeprefix("data: "))


def path(card):
    return ROOT + "/drafts/" + card["id"]


def confirm(client, card):
    return client.post(path(card) + "/confirm", json={"revision": card["revision"]})


def test_prepare_edit_confirm_progress_and_replay(assistant):
    client, state, store = assistant
    session, result = turn(client, "帮我入库星际穿越 4K")
    card = result["draft"]
    assert card["target"] == TARGET and card["title"] == "星际穿越"
    assert len(card["naming"]["files"]) == 2 and not card["naming"]["errors"]
    assert not store.tasks() and "magnet:" not in str(result) and "private-source" not in str(result)
    assert client.patch(path(card), json={"revision": 1, "target": "/outside"}).status_code == 422
    assert client.post(path(card) + "/confirm", json={"revision": 1, "target": "/fake"}).status_code == 422
    sub = next(f for f in card["naming"]["files"] if f["kind"] == "subtitle")
    edit = client.patch(path(card), json={"revision": 1, "target": TARGET + "/科幻电影",
                                         "files": [{"id": sub["id"], "included": False}]})
    assert edit.is_success, edit.text
    updated = edit.json()
    assert updated["revision"] == 2 and len(updated["naming"]["files"]) == 1
    assert confirm(client, card).status_code == 409 and not store.tasks()
    task = confirm(client, updated)
    assert task.is_success, task.text
    assert task.json()["state"] == "queued" and task.json()["target"] == TARGET + "/科幻电影"
    assert confirm(client, updated).status_code == 409
    assert len(store.tasks()) == 1
    saved = store.tasks()[0]["payload"]
    assert saved["naming"]["preview"]["confirmed"] and len(saved["magnet_selection"]["files"]) == 1
    state.llm.suggest.assert_not_awaited()
    state.llm.agent_intent.return_value = AgentIntent(action="status")
    store.update_task(task.json()["id"], "needs_attention", error="需要处理")
    _, result = turn(client, "刚才那部下载到哪里了", session)
    assert result["tasks"][0]["state"] == "needs_attention" and result["tasks"][0]["error"] == "需要处理"
    assert client.delete(ROOT + "/sessions/" + session).status_code == 204
    assert len(store.tasks()) == 1


def test_ambiguous_then_refine_and_cancel(assistant):
    client, state, store = assistant
    state.tmdb.search.return_value["items"].append({**FILM, "id": 999, "year": 1990})
    state.nyaa.search.return_value.append(release("星际穿越 2014 1080P 中字", SHARE, "10 GB"))
    session, result = turn(client, "帮我找星际穿越入库")
    assert len(result["choices"]) == 2 and not store.tasks()
    state.nyaa.search.assert_not_awaited()
    _, first = turn(client, session=session, choice_id=result["choices"][0]["id"])
    assert first["draft"]["kind"] == "magnet"
    state.llm.agent_intent.return_value = AgentIntent(action="refine", filters={
        "max_gb": 30, "kind": "share", "strict": ["kind", "max_gb"]})
    _, second = turn(client, "换个 30GB 以内的，只要 115", session)
    assert second["draft"]["kind"] == "share" and "privateshare" not in str(second)
    assert confirm(client, first["draft"]).status_code == 409
    assert "c0de" not in str(state.llm.agent_intent.await_args)
    assert "private-source" not in str(state.llm.agent_intent.await_args)
    turn(client, session=session, action="cancel")
    assert confirm(client, second["draft"]).status_code == 409 and not store.tasks()


def test_choice_pages_and_partial_search(assistant):
    client, state, store = assistant
    store.configure({"enabled_search_sources": ["nyaa", "knaben"]})
    state.knaben.search = AsyncMock(side_effect=Problem("source error"))
    state.nyaa.search.return_value = [release(f"星际穿越 2014 1080p 版本{i}", SHARE + str(i)) for i in range(6)]
    state.llm.agent_intent.return_value = AgentIntent(action="search", title="星际穿越")
    session, first = turn(client, "搜一下星际穿越")
    assert len(first["choices"]) == 3 and first["more"] and "knaben" in first["message"]
    _, second = turn(client, session=session, action="more")
    turn(client, session=session, choice_id=first["choices"][0]["id"], failed=True)
    state.llm.agent_intent.return_value = AgentIntent(action="select", index=2)
    _, result = turn(client, "第二个怎么样", session)
    assert result["draft"]["resource"] == second["choices"][1]["label"]
    assert not store.tasks()


def test_ambiguous_season_and_limited_selection(assistant):
    client, state, store = assistant
    state.tmdb.detail.return_value = SERIES
    state.tmdb.search.return_value = {"items": [SERIES]}
    state.llm.agent_intent.return_value = AgentIntent(action="ingest", title="绝命毒师", episodes=[3])
    state.nyaa.search.return_value = [release("绝命毒师 S02 全13集 1080P", SHARE)]
    state.p115.share_entries.return_value = [
        {"name": f"Breaking.Bad.S02E0{i}.1080p.mkv", "is_dir": False, "size": 1000000, "id": str(i)}
        for i in range(1, 5)]
    session, first = turn(client, "绝命毒师第3集入库")
    assert [c["label"] for c in first["choices"]] == ["第 1 季", "第 2 季"]
    _, versions = turn(client, session=session, choice_id=first["choices"][1]["id"])
    _, result = turn(client, session=session, choice_id=versions["choices"][0]["id"])
    card = result["draft"]
    assert [f["episode_number"] for f in card["naming"]["files"]] == [3]
    assert not card["target"] and confirm(client, card).status_code == 422
    edit = client.patch(path(card), json={"revision": 1, "target": "/115/infuse/电视剧"})
    assert confirm(client, edit.json()).is_success
    assert store.tasks()[0]["payload"]["selected_ids"] == ["3"]


def test_direct_url_privacy_and_password(assistant):
    client, state, store = assistant
    session, result = turn(client, "《星际穿越》 " + SHARE + " 提取码：qz34")
    assert result["draft"]["kind"] == "share"
    assert "privateshare" not in str(state.llm.agent_intent.await_args)
    assert "qz34" not in str(state.llm.agent_intent.await_args)
    assert "qz34" not in str(result)
    assert state.p115.share_entries.await_args.args[1] == "qz34"
    turn(client, session=session, action="cancel")
    state.llm.agent_intent.reset_mock()
    session, result = turn(client, MAGNET)
    state.llm.agent_intent.assert_not_awaited()
    assert result["choices"][0]["label"] == "星际穿越 (2014)"
    _, card = turn(client, session=session, choice_id=result["choices"][0]["id"])
    assert card["draft"]["kind"] == "magnet" and not store.tasks()


def test_scope_expiry_and_old_logins(assistant):
    client, state, store = assistant
    session, result = turn(client, "星际穿越")
    card = result["draft"]
    original = client.cookies.get("medialink_session")
    client.cookies.clear()
    assert confirm(client, card).status_code == 401
    client.cookies.set("medialink_session", store.new_session())
    assert confirm(client, card).status_code == 409
    assert client.delete(ROOT + "/sessions/" + session).status_code == 404
    assert client.post(ROOT + "/turns", json={"session_id": session, "text": "测试"}).status_code == 404
    client.cookies.clear()
    client.cookies.set("medialink_session", original)
    assert client.post(ROOT + "/turns", json={"text": "测试"}, headers={"Origin": "https://other.invalid"}).status_code == 403
    client.post("/api/v1/auth/logout")
    assert not state.agent.sessions and not store.tasks()


def test_failed_provider_and_magnet_timeout_do_not_submit(assistant):
    client, state, store = assistant
    state.llm.agent_intent.side_effect = Problem("服务请求失败")
    session, result = turn(client, "测试", failed=True)
    assert "失败" in result["message"]
    state.llm.agent_intent.side_effect = None
    state.magnets.preview = AsyncMock(side_effect=Problem("磁力解析超时", 504))
    _, timeout = turn(client, "帮我入库星际穿越", session)
    assert timeout["manual"]["kind"] == "magnet" and timeout["retry"] and timeout["versions"]
    assert not store.tasks()


def test_delete_stops_a_pending_turn(assistant):
    client, state, store = assistant

    async def slow(*args):
        await asyncio.sleep(30)

    state.llm.agent_intent.side_effect = slow
    job = client.post(ROOT + "/turns", json={"text": "星际穿越"}).json()
    assert client.post(ROOT + "/turns", json={"text": "新请求", "session_id": job["session_id"]}).status_code == 409
    assert client.delete(ROOT + "/sessions/" + job["session_id"]).status_code == 204
    assert client.get(ROOT + f"/turns/{job['id']}/events").status_code == 404
    assert not store.tasks()


def test_filters_do_not_skip_season_question_or_episode_bounds(assistant):
    client, state, store = assistant
    state.tmdb.detail.return_value = SERIES
    state.tmdb.search.return_value = {"items": [SERIES]}
    state.llm.agent_intent.side_effect = [
        AgentIntent(action="ingest", title="绝命毒师"),
        AgentIntent(action="refine", filters={"quality": "4K"}),
        AgentIntent(action="refine", season=1, episodes=[8]),
    ]
    session, _ = turn(client, "帮我入库绝命毒师")
    _, menu = turn(client, "优先 4K", session)
    assert len(menu["choices"]) == 2
    _, bad = turn(client, "第一季第八集", session)
    assert "超出" in bad["message"]
    state.nyaa.search.assert_not_awaited()
    assert not store.tasks()


@pytest.mark.parametrize("reply", ["Y9t2", "用Y9t2再试试", "提取码是：Y9t2", "提取码：【Y9t2】"])
def test_supplementary_code_never_sent_and_search_after_link(assistant, reply):
    client, state, store = assistant
    entries = state.p115.share_entries.return_value
    state.p115.share_entries.side_effect = [Problem("缺少提取码"), entries, entries]
    session, result = turn(client, "帮我把星际穿越入库 " + SHARE)
    assert result["password_required"]
    _, result = turn(client, reply, session)
    assert "Y9t2" not in str(result) and state.llm.agent_intent.await_count == 1
    assert state.p115.share_entries.await_args.args[1] == "Y9t2"
    assert confirm(client, result["draft"]).is_success
    state.llm.agent_intent.return_value = AgentIntent(action="search", filters={"quality": "4K"})
    _, other = turn(client, "看看还有没有 4K 版本", session)
    assert other["choices"] and "Y9t2" not in str(state.llm.agent_intent.await_args)
    state.nyaa.search.assert_awaited()


def test_no_tmdb_direct_share_only_offers_manual_and_does_not_forward_code(assistant):
    client, state, store = assistant
    state.tmdb.state.return_value = {"tmdb_configured": False}
    session, result = turn(client, "《星际穿越》 " + SHARE)
    assert result["manual"]["kind"] == "share" and not result["retry"] and not result.get("password_required")
    _, reply = turn(client, "用Y9t2再试试", session)
    assert reply["keep_previous"] and "手动" in reply["message"]
    assert state.llm.agent_intent.await_count == 1
    state.p115.share_entries.assert_not_awaited()
    assert not store.tasks()


@pytest.mark.parametrize("change", ["new_turn", "logout", "clear"])
async def test_event_stream_rechecks_login_and_turn_between_buffered_events(assistant, change):
    client, state, store = assistant
    identifier, _ = turn(client, "星际穿越")
    session = state.agent.sessions[identifier]
    request = SimpleNamespace(cookies=dict(client.cookies), is_disconnected=AsyncMock(return_value=False))
    stream = state.agent.stream(request, session, session.turn)
    assert "event: progress" in await anext(stream)
    if change == "new_turn":
        turn(client, "再搜一下", identifier)
    elif change == "logout":
        client.post("/api/v1/auth/logout")
    else:
        assert client.delete(ROOT + "/sessions/" + identifier).status_code == 204
    remaining = "".join([frame async for frame in stream])
    assert ("event: auth_required" if change == "logout" else "event: failure") in remaining
    assert "event: result" not in remaining and "event: progress" not in remaining
    assert not store.tasks()


def test_no_hidden_indices_and_no_tmdb_manual(assistant):
    client, state, store = assistant
    state.nyaa.search.return_value.append(release("星际穿越 2014 1080P", SHARE))
    session, card = turn(client, "帮我入库星际穿越")
    assert card["draft"] and not card.get("choices")
    state.llm.agent_intent.return_value = AgentIntent(action="select", index=2)
    _, invalid = turn(client, "第二个", session, failed=True)
    assert "序号" in invalid["message"]
    _, choices = turn(client, session=session, action="versions")
    assert len(choices["choices"]) == 2
    assert confirm(client, card["draft"]).status_code == 409
    state.tmdb.state.return_value = {"tmdb_configured": False}
    state.llm.agent_intent.return_value = AgentIntent(action="search", title="星际穿越")
    new_session, plain = turn(client, "搜一下星际穿越")
    _, manual = turn(client, session=new_session, choice_id=plain["choices"][0]["id"])
    assert manual["manual"]["kind"] == "magnet" and not manual["retry"]
    assert not store.tasks()


def test_disabled_and_expiration(assistant, monkeypatch):
    client, state, store = assistant
    store.configure({"llm_agent_enabled": False})
    assert client.post(ROOT + "/turns", json={"text": "入库星际穿越"}).status_code == 409
    state.llm.agent_intent.assert_not_awaited()
    store.configure({"llm_agent_enabled": True})
    monkeypatch.setattr("medialink.agent.TTL", 0.2)
    session, result = turn(client, "入库星际穿越")
    client.portal.call(asyncio.sleep, 0.3)
    assert session not in state.agent.sessions
    assert confirm(client, result["draft"]).status_code == 409
    assert not store.tasks()


def test_real_intent_transport_preserves_user_choice_and_redacts_links(assistant, monkeypatch):
    import httpx
    from test_llm import install_transport

    client, state, store = assistant
    del state.llm.agent_intent
    responses = iter([
        {"action": "search", "title": "星际穿越", "filters": {"kind": "share", "strict": ["kind"]}},
        {"action": "select", "index": 1},
        {"action": "confirm", "target": "/115/infuse/任意目录"},
    ])
    sent = []

    def respond(request):
        assert request.url.path.endswith("/chat/completions")
        sent.append(json.loads(json.loads(request.content)["messages"][-1]["content"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(next(responses))}}]})

    install_transport(monkeypatch, respond)
    state.nyaa.search.return_value = [release("星际穿越 2014 1080P " + SHARE + " 提取码 c0de", SHARE)]
    session, results = turn(client, "搜索星际穿越，只要 115")
    assert len(results["choices"]) == 1
    _, result = turn(client, "选第一个", session)
    assert result["draft"]["target"] == TARGET
    _, error = turn(client, "确认入库", session, failed=True)
    assert error["keep_previous"] and not store.tasks()
    assert sent[1]["context"]["choices"] == ["星际穿越 2014 1080P"]
    assert not any(secret in str(sent) for secret in ["private-source", "privateshare", "c0de", "test-secret"])
    assert confirm(client, result["draft"]).is_success


def test_change_category_by_message_and_remember_only_confirmed(assistant):
    client, state, store = assistant
    session, result = turn(client, "星际穿越入库")
    state.openlist.entries.side_effect = lambda path, **kw: [
        {"name": "科幻电影" if path == TARGET else "电影", "is_dir": True}]
    state.llm.agent_intent.return_value = AgentIntent(action="refine", directory="科幻电影")
    _, updated = turn(client, "放到科幻电影目录", session)
    assert updated["draft"]["target"] == TARGET + "/科幻电影"
    assert not store.settings().get("agent_last_movie")
    assert confirm(client, result["draft"]).status_code == 409
    assert confirm(client, updated["draft"]).is_success
    state.llm.agent_intent.return_value = AgentIntent(action="ingest", title="星际穿越")
    _, new = turn(client, "星际穿越入库")
    assert new["draft"]["target"] == TARGET + "/科幻电影"
    assert confirm(client, new["draft"]).status_code == 409
    assert len(store.tasks()) == 1


def test_multi_movie_pack_requires_selection(assistant):
    client, state, store = assistant
    state.p115.share_entries.return_value.append(
        {"name": "Other.Movie.2020.2160p.mkv", "id": "2", "is_dir": False, "size": 15 * 1024**3})
    _, result = turn(client, "《星际穿越》 " + SHARE)
    card = result["draft"]
    assert "多个正片" in str(card["naming"]["errors"])
    assert confirm(client, card).status_code == 409
    other = next(f for f in card["naming"]["files"] if f["source"].startswith("Other"))
    corrected = client.patch(path(card), json={"revision": 1, "files": [{"id": other["id"], "included": False}]})
    assert confirm(client, corrected.json()).is_success
    assert store.tasks()[0]["payload"]["selected_ids"] == ["1"]
