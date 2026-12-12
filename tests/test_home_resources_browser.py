import os
from unittest.mock import AsyncMock

import pytest
from medialink.core import Problem
from medialink.home import LOCAL_KEY
from playwright.sync_api import expect, sync_playwright
from test_home_resources import index, release
from test_settings_browser import browser_app, sign_in  # noqa: F401
from test_tmdb import resource

pytestmark = pytest.mark.skipif(os.environ.get("MEDIALINK_BROWSER_TESTS") != "1",
                                reason="requires installed Chromium and frontend build")


@pytest.mark.parametrize("live", [False, True])
def test_resource_index_selection_and_dedup(browser_app, live):  # noqa: F811
    base, app, store, _ = browser_app
    store.configure({"enabled_search_sources": ["nyaa"] if live else []})
    index(store, "movie/100", [release(), release("b")])
    nyaa = {"provider": "nyaa", "name": "Nyaa", "url": "https://example.org/record"}
    app.state.nyaa.search = AsyncMock(return_value=[{**resource(), "sources": [nyaa]}])
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 390 if live else 1200, "height": 850})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(page, base, setup=True)
        page.goto(base+"/#/media/movie/100")
        toggle = page.get_by_role("checkbox", name="首页已收录")
        if live:
            expect(toggle).to_be_checked()
        else:
            expect(toggle).not_to_be_checked()
            expect(page.get_by_role("heading", name="尚未启用搜索源")).to_be_visible()
            toggle.check()
            page.get_by_role("button", name="搜索资源", exact=True).click()
        expect(page.get_by_role("button", name="重新搜索资源")).to_be_visible()
        expect(page.locator(".results-list .resource")).to_have_count(2)
        expect(page.get_by_text(f"首页已收录 2 条 · 实时命中 {int(live)} 条 · 去重后 2 条")).to_be_visible()
        expect(page.locator(".resource-sources").get_by_text("YTS", exact=True)).to_have_count(2)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        if live:
            select = page.get_by_label("资源来源")
            select.select_option("nyaa")
            expect(page.locator(".results-list .resource")).to_have_count(1)
            select.select_option("home")
            expect(page.locator(".results-list .resource")).to_have_count(2)
            toggle.uncheck()
            page.get_by_role("button", name="重新搜索资源").click()
            expect(page.locator(".results-list .resource")).to_have_count(1)
            expect(page.locator(".resource-sources").get_by_text("YTS", exact=True)).to_have_count(0)
        else:
            app.state.nyaa.search.assert_not_awaited()
        assert not errors
        browser.close()


def test_unavailable_tmdb_detail_uses_exact_home_card_and_retries(browser_app):  # noqa: F811
    base, app, store, _ = browser_app
    store.configure({"enabled_search_sources": ["nyaa"]})
    index(store, "movie/100", [release()])
    cards = [{"id": f"movie/{i}", "media": {"type": "movie", "id": i}, "kind": "movie",
              "title": f"首页影片{i}", "tags": [], "counts": {"magnet": 1}} for i in range(88, 101)]
    store.cache_metadata(LOCAL_KEY, {"featured": [], "origin": "local",
                                    "sections": [{"key": "movie", "title": "最近更新的电影", "items": cards}]}, 1800)
    app.state.tmdb.detail.side_effect = Problem("模拟详情服务不可用", 502)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        sign_in(page, base, setup=True)
        # Same numeric ID but wrong media type must not trigger a search.
        page.goto(base + "/#/media/tv/100")
        expect(page.get_by_role("heading", name="影片资料暂不可用")).to_be_visible()
        app.state.nyaa.search.assert_not_awaited()
        # The matching movie is the thirteenth card, outside the initial poster grid.
        page.goto(base + "/#/media/movie/100")
        expect(page.get_by_role("alert")).to_contain_text("TMDB 资料加载失败")
        expect(page.get_by_role("heading", name="首页影片100")).to_be_visible()
        expect(page.get_by_role("button", name="重新搜索资源")).to_be_visible()
        expect(page.locator(".resource-sources").get_by_text("YTS", exact=True)).to_be_visible()
        app.state.tmdb.detail.side_effect = None
        page.get_by_role("button", name="重试加载资料").click()
        expect(page.get_by_role("heading", name="Movie", exact=True)).to_be_visible()
        expect(page.get_by_role("alert")).to_have_count(0)
        browser.close()


def test_detail_search_includes_index_for_local_card(browser_app):  # noqa: F811
    base, _, store, _ = browser_app
    store.configure({"enabled_search_sources": ["nyaa"]})
    card = {"id": "movie/100", "kind": "movie", "title": "Movie", "tags": [],
            "media": {"type": "movie", "id": 100}, "counts": {"magnet": 1}}
    feed = {"featured": [], "sections": [{"key": "movie", "title": "电影", "items": [card]}]}
    store.cache_metadata(LOCAL_KEY, {**feed, "origin": "local", "indexed": True}, 1800)
    index(store, "movie/100", [release()])
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        expect(page.locator(".home-updated")).to_contain_text("自建首页")
        with page.expect_response(lambda r: r.url.endswith("/api/v1/search")) as search:
            page.locator(".home-card").first.click()
        assert search.value.status == 200
        assert search.value.request.post_data_json["include_home"] is True
        expect(page.get_by_role("button", name="重新搜索资源")).to_be_visible()
        expect(page.locator(".results-list .resource")).to_have_count(1)
        browser.close()


def test_compact_detail_ratings_and_resource_order(browser_app):  # noqa: F811
    base, app, store, _ = browser_app
    store.configure({"enabled_search_sources": ["nyaa"]})
    card = {"id": "movie/100", "kind": "movie", "title": "星际穿越", "tags": [],
            "media": {"type": "movie", "id": 100}, "counts": {"magnet": 1},
            "ratings": {"tmdb": 7.1, "douban": 9.4, "imdb": 8.7}}
    store.cache_metadata(LOCAL_KEY, {
        "origin": "local", "featured": [], "indexed": True,
        "sections": [{"key": "movie", "title": "电影", "items": [card]}],
    }, 1800)
    index(store, "movie/100", [release()])
    app.state.tmdb.detail.return_value.update({
        "title": "星际穿越", "english_title": "Interstellar", "year": 2014, "rating": 8.5, "votes": 1234,
        "runtime": 169, "genres": ["科幻", "冒险"], "creators": ["克里斯托弗·诺兰"],
        "overview": "宇航员穿过虫洞，探索遥远星系。" * 20,
        "cast": [{"name": "安妮·海瑟薇", "character": "布兰德"}],
    })
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        page.locator(".home-card").first.click()
        expect(page.get_by_role("heading", name="资源", exact=True)).to_be_visible()
        expect(page.locator(".identified-media")).to_have_count(0)
        expect(page.locator(".detail-scores b")).to_have_text(["8.5", "9.4", "8.7"])
        expect(page.locator(".results-list .resource").first).to_be_in_viewport()
        expect(page.locator(".resource-search ~ .cast-section")).to_be_visible()
        overview = page.locator(".detail-overview")
        line_count = "el => el.clientHeight / parseFloat(getComputedStyle(el).lineHeight)"
        assert overview.evaluate(line_count) == pytest.approx(3, abs=.1)
        page.get_by_role("button", name="展开简介").click()
        assert overview.evaluate(line_count) > 3
        page.get_by_role("button", name="收起简介").click()
        assert overview.evaluate(line_count) == pytest.approx(3, abs=.1)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        # Browser navigation can keep the previous poster selected. Equal movie/TV IDs are unrelated.
        app.state.tmdb.detail.return_value.update({"type": "tv", "title": "同编号剧集"})
        page.goto(base + "/#/media/tv/100")
        expect(page.get_by_role("heading", name="同编号剧集")).to_be_visible()
        expect(page.locator(".detail-scores b")).to_have_text(["8.5"])
        browser.close()
