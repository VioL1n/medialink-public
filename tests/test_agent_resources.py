"""Offline tests for ranking and the assistant's read-only ingestion proposals."""
import asyncio

import pytest
from medialink.agent_preview import AgentPreview
from medialink.agent_resources import clean, direct, rank
from medialink.app import TaskRequest
from medialink.core import Problem
from medialink.magnets import preview_snapshot
from medialink.naming import bind_confirmed_preview, file_id
from test_magnet_selection import TREE, create_worker
from test_medialink import MAGNET, drive
from test_naming import MOVIE, TV
from test_naming_previews import SHARE, service

pytest_plugins = ["test_medialink"]

FILM = {**MOVIE, "year": 2014}
SERIES = {**TV, "seasons": [{"number": 1, "episodes": 5}, {"number": 2, "episodes": 8}]}


def resource(label, kind="share", **extra):
    return {"title": label, "kind": kind, "link": SHARE if kind == "share" else MAGNET,
            "sources": [{"provider": "telegram" if kind == "share" else "nyaa"}], **extra}


def test_local_link_parsing_keeps_credentials_out_of_titles():
    text = f"星际穿越 2014 {SHARE}，提取码：aB12"
    share = direct(text)
    assert share["password"] == "aB12" and share["link"] == SHARE
    assert clean(text) == share["title"] == "星际穿越 2014"
    assert direct(f"{SHARE}?password=xy12 口令 abcd")["password"] == "xy12"
    for suffix in ("提取码是：aB12", " 提取码：【aB12】", " 密码为：aB12", "，aB12，", ",aB12 ", "\naB12\n"):
        message = f"{SHARE}{suffix}帮我入库星际穿越"
        parsed = direct(message)
        assert parsed["password"] == "aB12" and parsed["link"] == SHARE
        assert clean(message) == parsed["title"] == "帮我入库星际穿越"
    assert clean(f"{SHARE} 2014年的星际穿越") == "2014年的星际穿越"
    assert not direct(f"{SHARE} API key: abandon-me")["password"]
    assert direct(MAGNET + "&dn=My%20Film")["title"] == "My Film"
    assert not clean(f"{MAGNET} https://example.org/path?s=1 share:abc btih:{'a'*40} 访问码 1234")
    assert direct("找一下《星际穿越》") is None
    for invalid in ("https://115.com.evil.com/s/abc", "magnet:?xt=unknown", f"{SHARE} {MAGNET}"):
        with pytest.raises(Problem):
            direct(invalid)


def test_ranking_prefers_verified_media_and_never_relaxes_strict_conditions():
    top = resource("Interstellar.2014.2160p.BluRay.REMUX.中英双字", size="19 GiB")
    other = resource("星际穿越 2014 4K WEB-DL", "magnet", size="22 GB")
    low = resource("星际穿越 2014 1080P 简体中文", size="6G")
    rows = [resource("星际穿越 2 2014 4K"), resource("星际穿越 2014 预告"), resource("星际穿越 2014 HDCAM"),
            resource("星际穿越 2023 4K"), resource("其他电影 2014 4K"), low, other, top]
    ranked = rank(rows, FILM, {})
    assert [r["title"] for r in ranked] == [row["title"] for row in (top, other, low)]
    assert ranked[0]["safe"] and ranked[0]["zh"] == "标有中文字幕"
    assert rank(rows, FILM, {"filters": {"source": "nyaa"}})[0]["kind"] == "magnet"
    hard = {"quality": "4K", "format": "remux", "chinese": True, "strict": ["quality", "format", "chinese"]}
    assert len(rank(rows, FILM, {"filters": hard})) == 1
    assert not rank(rows, FILM, {"filters": {"max_gb": 4}})
    assert rank(rows, FILM, {"filters": {"max_gb": 4, "strict": []}})
    assert not rank([resource("Interstellar 2014 国语")], FILM, {"filters": {"chinese": True, "strict": ["chinese"]}})


def test_episode_and_pack_ranking():
    ranked = rank([resource("绝命毒师 第一季 4K"), resource("绝命毒师 S02E01"), resource("绝命毒师 S02E04"),
                   resource("绝命毒师 第二季 全8集 1080P")], SERIES, {"season": 2, "episodes": [1]})
    assert len(ranked) == 2
    assert next(r for r in ranked if not r["pack"])["safe"]
    assert not next(r for r in ranked if r["pack"])["safe"]
    for label in ["S01-S05 全集", "全五季", "第一至五季"]:
        rows = [resource("绝命毒师 " + label)]
        assert not rank(rows, SERIES, {"season": 2})[0]["safe"]
        assert not rank(rows, SERIES, {"season": 6})


def confirm(svc, result):
    data = TaskRequest(**result["payload"], target="/115/infuse").model_dump()
    reference = data["naming_preview"]
    return svc.confirm(reference["preview_id"], reference["revision"], data)


async def test_nested_share_selects_only_requested_roots_and_episodes(store):
    svc = service(store, [{"path": name, "size": 20} for name in (
        "Show/S02/E01.mkv", "Show/S02/E01.zh.srt", "Show/S02/E02.mkv", "Show/S01/E01.mkv", "Other.mkv")])
    svc.p115.share_entries.return_value = [{"id": "1", "name": "Show"}, {"id": "2", "name": "Other.mkv"}]
    store.configure({"llm_enabled": False})
    agent = AgentPreview(svc)
    criteria = {"season": 2, "episodes": [1]}
    result = await agent.prepare(direct(SHARE + "?password=ab12"), SERIES, criteria)
    assert result["payload"]["selected_ids"] == ["1"]
    assert not result["naming"]["errors"]
    assert [f["source"] for f in result["naming"]["files"]] == ["Show/S02/E01.mkv", "Show/S02/E01.zh.srt"]
    naming, _ = confirm(svc, result)
    assert len(naming["files"]) == 4 and bind_confirmed_preview(naming)[1]
    assert not store.tasks()
    svc.llm.suggest.assert_not_awaited()
    with store.connect() as db:
        raw = str([dict(row) for row in db.execute("SELECT * FROM metadata_cache")])
    assert SHARE not in raw and "ab12" not in raw
    change = [{"id": file_id("Show/S02/E02.mkv"), "included": True}]
    invalid = await agent.correct(result, change, criteria)
    assert invalid["naming"]["errors"]
    with pytest.raises(Problem):
        confirm(svc, invalid)
    with pytest.raises(Problem):
        await agent.correct(result, change, criteria)
    repaired = await agent.correct(invalid, [{**change[0], "included": False}], criteria)
    assert not repaired["naming"]["errors"]
    assert bind_confirmed_preview(confirm(svc, repaired)[0])[1]


@pytest.mark.parametrize("strip", [True, False])
async def test_magnet_subset_survives_download_and_root_mapping(store, strip):
    worker, task, cloud = create_worker(store, strip=strip)
    svc = service(store)
    svc.magnets.remember(preview_snapshot("a" * 40, "合集", TREE))
    agent = AgentPreview(svc)
    result = await agent.prepare(direct(MAGNET), SERIES, {"season": 1, "episodes": [1]})
    assert not result["naming"]["errors"]
    naming, chosen = confirm(svc, result)
    assert len(chosen["files"]) == 2
    task = worker.update(task, naming=naming, magnet_selection=chosen, pipeline=2)
    completed = await drive(worker, task, "scanning", iterations=100)
    assert completed["state"] == "scanning"
    files = await worker.file_manifest("/115/infuse/绝命毒师 [tmdbid=1396]")
    assert {f["path"] for f in files} == {"Season 01/绝命毒师 S01E01.mkv", "Season 01/绝命毒师 S01E01.zh.srt"}


async def test_direct_link_constraints_require_file_evidence_and_recheck_after_edit(store):
    svc = service(store, [{"path": "S01/Film.1080p.mkv", "size": 4 * 1024**3}])
    agent = AgentPreview(svc)
    criteria = {"filters": {"quality": "4K", "chinese": True, "max_gb": 3, "strict": ["quality", "chinese", "max_gb"]}}
    result = await agent.prepare(direct(SHARE + " 只要4K中字"), FILM, criteria)
    assert result["naming"]["errors"]
    result = await agent.correct(result, [{"id": file_id("S01/Film.1080p.mkv"), "included": True}], criteria)
    assert "清晰度" in str(result["naming"]["errors"]) and "大小" in str(result["naming"]["errors"])
    assert "中文字幕" in str(result["naming"]["errors"]) and "未核实" in result["zh"]
    with pytest.raises(Problem):
        confirm(svc, result)


async def test_missing_quality_is_editable_without_model_and_bad_revisions_are_rejected(store):
    svc = service(store, [{"path": "S01/Film.mkv", "size": 20}])
    store.configure({"llm_enabled": False})
    agent = AgentPreview(svc)
    result = await agent.prepare(direct(SHARE), FILM, {})
    assert result["naming"]["errors"]
    correction = {"id": file_id("S01/Film.mkv"), "resolution": "4K"}
    fixed = await agent.correct(result, [correction], {})
    assert "2160P" in fixed["naming"]["files"][0]["destination"]
    assert bind_confirmed_preview(confirm(svc, fixed)[0])[1]
    with pytest.raises(Problem):
        confirm(svc, result)
    svc.llm.suggest.assert_not_awaited()


async def test_cancel_during_analysis_discards_draft(store):
    svc = service(store)
    entered = asyncio.Event()

    async def slow(*_args):
        entered.set()
        await asyncio.Event().wait()

    svc.llm.suggest.side_effect = slow
    task = asyncio.create_task(AgentPreview(svc).prepare(direct(SHARE), SERIES, {"season": 1}))
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with store.connect() as db:
        assert not list(db.execute("SELECT * FROM metadata_cache WHERE key LIKE 'naming-preview:%'"))


@pytest.mark.parametrize("suffix", ["提取码：　ABCD", "提取码　ABCD", "访问码=ABCD", "code=ABCD", "ABCD", "（密码 ABCD）"])
def test_code_variants_are_local_only(suffix):
    raw = f"{SHARE} {suffix}"
    assert direct(raw)["password"] == "ABCD"
    assert "ABCD" not in clean(raw) and "ABCD" not in direct(raw)["title"]


async def test_hard_subtitle_requirement_covers_each_selected_video(store):
    agent = AgentPreview(service(store, [{"path": name, "size": 3000} for name in (
        "S01/E01.1080p.mkv", "S01/E01.1080p.zh.srt", "S01/E02.1080p.mkv", "S01/E02.1080p.en.srt")]))
    row = resource("绝命毒师 S01 1080P 中字")
    criteria = {"season": 1, "filters": {"chinese": True, "strict": ["chinese"]}}
    result = await agent.prepare(row, SERIES, criteria)
    assert "1/2" in result["zh"] and "中文字幕" in str(result["naming"]["errors"])
    with pytest.raises(Problem):
        confirm(agent.service, result)
    result = await agent.correct(result, [{"id": file_id("S01/E02.1080p.mkv"), "included": False}], criteria)
    assert result["zh"] == "已发现独立中文字幕文件" and not result["naming"]["errors"]
    assert bind_confirmed_preview(confirm(agent.service, result)[0])[1]
    result = await agent.correct(result, [{"id": file_id("S01/E01.1080p.zh.srt"), "included": False}], criteria)
    assert "仅标题标注" in result["zh"] and "中文字幕" in str(result["naming"]["errors"])
    result = await agent.prepare(row, SERIES, {"season": 1, "filters": {"chinese": True, "strict": []}})
    assert not result["naming"]["errors"]


@pytest.mark.parametrize("suffix,expected", [(".en", False), ("", False), (".zh", True), (".chs.forced", True)])
async def test_subtitle_language_does_not_inherit_video_title(store, suffix, expected):
    stem = "S01/Test.中字.1080p"
    svc = service(store, [{"path": name, "size": 3000} for name in (stem + ".mkv", stem + suffix + ".srt")])
    criteria = {"filters": {"chinese": True, "strict": ["chinese"]}}
    result = await AgentPreview(svc).prepare(direct(SHARE), FILM, criteria)
    if expected:
        assert result["zh"] == "已发现独立中文字幕文件" and not result["naming"]["errors"]
        assert bind_confirmed_preview(confirm(svc, result)[0])[1]
    else:
        assert "仅标题标注" in result["zh"] and "中文字幕" in str(result["naming"]["errors"])
        with pytest.raises(Problem):
            confirm(svc, result)


async def test_movie_quality_filter_cannot_borrow_another_films_subtitles(store):
    svc = service(store, [{"path": name, "size": 3000} for name in (
        "A/Interstellar.2014.2160p.mkv", "B/Other.2020.1080p.mkv", "B/Other.2020.1080p.zh.srt")])
    svc.p115.share_entries.return_value = [{"name": "A", "id": "1"}, {"name": "B", "id": "2"}]
    criteria = {"filters": {"quality": "4K", "chinese": True, "strict": ["quality", "chinese"]}}
    result = await AgentPreview(svc).prepare(direct(SHARE), FILM, criteria)
    assert result["payload"]["selected_ids"] == ["1"]
    assert [item["source"] for item in result["naming"]["files"]] == ["A/Interstellar.2014.2160p.mkv"]
    assert "未核实" in result["zh"] and "中文字幕" in str(result["naming"]["errors"])
    with pytest.raises(Problem):
        confirm(svc, result)


async def test_movie_collection_keeps_only_the_selected_movies_sidecars_after_edit(store):
    keep = "S01/Interstellar.2014.2160p"
    other = "S01/Other.2020.1080p"
    svc = service(store, [{"path": name, "size": 3000} for name in (
        keep + ".mkv", keep + ".zh.srt", other + ".mkv", other + ".en.srt")])
    agent = AgentPreview(svc)
    result = await agent.prepare(direct(SHARE), FILM, {})
    assert "多个正片" in str(result["naming"]["errors"])
    result = await agent.correct(result, [{"id": file_id(other + ".mkv"), "included": False}], {})
    assert [item["source"] for item in result["naming"]["files"]] == [keep + ".mkv", keep + ".zh.srt"]
    assert result["zh"] == "已发现独立中文字幕文件"
    naming, approved = bind_confirmed_preview(confirm(svc, result)[0])
    assert approved and {item["source"] for item in naming["plan"]} == {keep + ".mkv", keep + ".zh.srt"}


async def test_file_format_conflict_wins_over_release_label(store):
    svc = service(store, [{"path": "Film BluRay/Film.WEB-DL.2160p.mkv", "size": 10}])
    svc.p115.share_entries.return_value = [{"name": "Film BluRay", "id": "1"}]
    result = await AgentPreview(svc).prepare(resource("星际穿越 2014 4K BluRay"), FILM,
                                              {"filters": {"format": "bluray", "strict": ["format"]}})
    assert "格式" in str(result["naming"]["errors"])
    with pytest.raises(Problem):
        confirm(svc, result)


async def test_unverified_season_requires_an_explicit_edit(store):
    svc = service(store, [{"path": "Series/E02.mkv", "size": 100}])
    svc.p115.share_entries.return_value = [{"name": "Series", "id": "1"}]
    criteria = {"season": 2, "episodes": [2]}
    agent = AgentPreview(svc)
    result = await agent.prepare(direct(SHARE), SERIES, criteria)
    video = result["naming"]["files"][0]
    assert video["season_number"] is None and "季数" in str(result["naming"]["errors"])
    result = await agent.correct(result, [{"id": video["id"], "season_number": 2}], criteria)
    assert not result["naming"]["errors"] and bind_confirmed_preview(confirm(svc, result)[0])[1]
