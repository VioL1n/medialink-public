"""Check the Douban -> original-title search -> 115 dialog without external requests."""

import os

import pytest
from medialink.douban import DOUBAN_KEY, Douban
from medialink.home import LOCAL_KEY
from playwright.sync_api import expect, sync_playwright
from test_douban import board, row
from test_home_resources import index, release
from test_settings_browser import browser_app, sign_in  # noqa: F401
from test_tmdb import resource

pytestmark = pytest.mark.skipif(os.environ.get("MEDIALINK_BROWSER_TESTS") != "1",
                                reason="requires installed Chromium and frontend build")


@pytest.mark.parametrize("configured", [True, False])
def test_douban_home_and_resource_search_without_tmdb(browser_app, configured):  # noqa: F811
    base, app, store, _ = browser_app
    app.state.home.douban = Douban(store.settings)
    app.state.tmdb.state.return_value = {"tmdb_configured": configured}
    app.state.nyaa.search.return_value = [resource("新剧 S01E09", "b")]
    store.configure({"enabled_search_sources": ["nyaa"]})
    movie = row(101, "星际穿越", type="movie", rating={"value": 9.4, "count": 200}, episodes_info="")
    show = row(102, "新剧", pic=None)
    drama = {**board("tv", show), "stale": True}
    store.cache_metadata(DOUBAN_KEY, {"sections": [board("movie", movie), drama]}, 1800)
    local = {"id": "movie/100", "kind": "movie", "media": {"type": "movie", "id": 100}, "title": "星际穿越",
             "year": 2026, "counts": {"magnet": 1}, "ratings": {"tmdb": 7.9}, "tags": [],
             "backdrop": "/api/v1/tmdb/images/w1280/test.jpg"}
    store.cache_metadata(LOCAL_KEY, {"origin": "local", "sections": [{"items": [local]}]}, 1800)
    index(store, "movie/100", [release()])
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 375, "height": 812}, reduced_motion="reduce")
        page.route("**/api/v1/tmdb/images/**", lambda route: route.abort())
        page.route("**/api/v1/douban/posters/**", lambda route: route.fulfill(
            content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="20" height="30"/>'))
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        expect(page.locator(".home-section-heading h2")).to_contain_text(
            ["热门电影 1 部", "热门剧集 1 部 · 缓存", "最近更新 1 部"])
        expect(page.locator("#home-grid-douban_movie .home-rating")).to_contain_text("9.4")
        expect(page.locator(".hero-poster img")).to_have_attribute("src", "/api/v1/douban/posters/img2/p123.jpg")
        expect(page.locator("#home-grid-douban_tv .home-broadcast")).to_contain_text("播出 · 更新至9集")
        with page.expect_response(base + "/api/v1/search") as response:
            page.locator("#home-grid-douban_movie .home-card").click()
        body = response.value.request.post_data_json
        assert body["query"] == "星际穿越" and body["use_tmdb"] is False and "media" not in body
        assert body["indexed_media"] == local["media"] and body["include_home"]
        expect(page.locator(".resource-summary")).to_contain_text("首页已收录 1 条")
        page.get_by_label("影视资源关键词").fill("其他影片")
        expect(page.get_by_role("checkbox", name="首页已收录")).to_have_count(0)
        if configured:
            with page.expect_response(base + "/api/v1/search") as response:
                page.get_by_label("影视资源关键词").press("Enter")
            assert "indexed_media" not in response.value.request.post_data_json
            page.get_by_role("button", name="入库 115").click()
            expect(page.get_by_label("TMDB 影片关键词")).to_have_value("其他影片")
            page.get_by_role("dialog").get_by_role("button", name="关闭弹窗").click()
        page.get_by_text("返回海报墙").click()
        with page.expect_response(base + "/api/v1/search") as response:
            page.locator("#home-grid-douban_tv .home-card").click()
        assert response.value.request.post_data_json == {"query": "新剧", "sources": ["nyaa"], "use_tmdb": False}
        expect(page).to_have_url(base + "/#/douban/102")
        expect(page.locator(".douban-detail h1")).to_have_text("新剧")
        with page.expect_response(base + "/api/v1/search"):
            page.reload()
        expect(page.locator(".douban-detail h1")).to_have_text("新剧")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="入库 115").click()
        toggle = page.get_by_role("checkbox", name="自动规范命名")
        if configured:
            expect(toggle).to_be_checked()
            expect(page.get_by_label("TMDB 影片关键词")).to_have_value("新剧")
            toggle.uncheck()
        else:
            expect(toggle).not_to_be_checked()
        expect(page.get_by_role("button", name="确认入库")).to_be_enabled()
        app.state.tmdb.search.assert_not_awaited()
        app.state.tmdb.detail.assert_not_awaited()
        assert not errors
        browser.close()
