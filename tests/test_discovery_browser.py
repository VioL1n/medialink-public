"""Browser coverage for discovery with a temporary database and no upstream calls."""

import os
from unittest.mock import AsyncMock

import pytest
from medialink.home import LOCAL_KEY
from playwright.sync_api import expect, sync_playwright
from test_settings_browser import browser_app, sign_in  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("MEDIALINK_BROWSER_TESTS") != "1",
                                reason="requires installed Chromium and frontend build")


def sample_feed():
    items = [{
        "id": f"movie/{i}", "media": {"type": "movie", "id": i}, "kind": "movie", "title": f"测试电影{i}",
        "year": 2025, "tags": ["剧情"], "origins": ["yts"], "updated": i,
        "ratings": {"tmdb": 8.5 if i == 13 else 7.1}, "qualities": ["4K", "DV"] if i == 13 else ["1080P"],
        "counts": {"magnet": i, "cloud": 1 if i == 13 else 0, "online": 0},
    } for i in range(1, 16)]
    return {"origin": "local", "featured": items[:3],
            "sections": [{"key": "movie", "title": "最近更新的电影", "items": items}]}


def test_local_posters_more_filters_and_category_options(browser_app):  # noqa: F811
    base, app, store, _ = browser_app
    store.cache_metadata(LOCAL_KEY, sample_feed(), 1800)
    app.state.home.local.home = AsyncMock(return_value=sample_feed())
    app.state.tmdb.filters = AsyncMock(return_value={
        "genres": [{"id": 18, "name": "剧情"}], "countries": [], "languages": [], "stale": False, "updated": 1,
    })
    app.state.tmdb.fetch = AsyncMock(return_value={
        "data": {"results": [], "total_pages": 0}, "stale": False, "updated": 1,
    })
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        expect(page.locator(".home-updated")).to_contain_text("自建首页")
        explanation = page.get_by_text("海报显示已收录的资源数量", exact=False)
        help_button = page.get_by_role("button", name="来源与排序说明")
        expect(explanation).to_be_hidden()
        help_button.click()
        expect(explanation).to_be_visible()
        help_button.click()
        expect(explanation).to_be_hidden()
        posters = page.locator(".home-card")
        expect(posters).to_have_count(12)
        page.get_by_role("button", name="查看更多", exact=True).click()
        expect(posters).to_have_count(15)
        page.get_by_role("button", name="收起", exact=True).click()
        expect(posters).to_have_count(12)

        # The only qualifying item is beyond the initial twelve posters.
        page.get_by_label("首页资源类型").select_option("cloud")
        page.get_by_label("首页画质").select_option("DV")
        page.get_by_label("首页最低评分").select_option("8")
        expect(posters).to_have_count(1)
        expect(posters).to_contain_text("测试电影13")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_label("首页画质").select_option("720P")
        page.get_by_role("button", name="清空筛选", exact=True).click()
        expect(posters).to_have_count(12)
        page.get_by_label("首页排序").select_option("recent")
        expect(posters.first).to_contain_text("测试电影15")

        page.get_by_role("button", name="分类浏览", exact=True).click()
        expect(page.locator(".browse-filter-panel")).to_be_visible()
        page.get_by_label("分类排序").select_option("rating")
        page.get_by_label("上映或播出状态").select_option("released")
        with page.expect_response(lambda r: "/tmdb/discover?" in r.url and "min_rating=7" in r.url):
            page.get_by_label("TMDB 最低评分").select_option("7")
        params = app.state.tmdb.fetch.await_args.args[1]
        assert params["sort_by"] == "vote_average.desc" and params["vote_average.gte"] == 7
        assert params["vote_count.gte"] == 20 and "primary_release_date.lte" in params
        page.get_by_role("button", name="剧集", exact=True).click()
        expect(page.get_by_label("上映或播出状态")).to_have_value("all")
        with page.expect_response(lambda r: "/tmdb/discover?" in r.url and "status=ended" in r.url):
            page.get_by_label("上映或播出状态").select_option("ended")
        params = app.state.tmdb.fetch.await_args.args[1]
        assert params["with_status"] == 3 and params["vote_average.gte"] == 7
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="一键重置").click()
        expect(page.get_by_label("上映或播出状态")).to_have_value("all")
        expect(page.get_by_label("TMDB 最低评分")).to_have_value("0")
        expect(page.get_by_label("分类排序")).to_have_value("popular")
        assert not errors
        browser.close()


def test_discovery_hero_and_first_poster_row_on_desktop_and_mobile(browser_app):  # noqa: F811
    base, _, store, tmp_path = browser_app
    feed = sample_feed()
    feed["featured"][0]["overview"] = "影片简介。" * 32
    feed["featured"][1]["title"] = "这是一部片名特别长的测试电影" * 4
    feed["sections"].append({"key": "tv", "title": "最近更新的剧集", "items": [{
        "id": "tv/1", "media": {"type": "tv", "id": 1}, "kind": "tv", "title": "测试剧集", "tags": ["剧情"],
        "year": 2022, "updated_year": 2025, "ratings": {"tmdb": 7.1, "douban": 8.2, "imdb": 9.4},
        "status": "第3季第12集", "qualities": ["4K", "DV"], "counts": {"magnet": 4, "cloud": 2},
    }]})
    store.cache_metadata(LOCAL_KEY, feed, 1800)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        hero = page.locator(".home-hero-main")
        expect(hero).to_be_visible()
        assert 320 <= hero.bounding_box()["height"] <= 360
        grid = page.locator("#home-grid-movie")
        posters = grid.locator(".home-card")
        expect(posters).to_have_count(12)
        assert posters.nth(5).bounding_box()["y"] == posters.first.bounding_box()["y"]
        assert posters.nth(6).bounding_box()["y"] > posters.first.bounding_box()["y"]
        tv = page.locator("#home-grid-tv")
        expect(tv.locator(".home-rating")).to_have_count(1)
        expect(tv.locator(".home-rating")).to_contain_text("7.1")
        expect(tv.locator(".home-quality")).to_have_text("4K DV")
        expect(tv.locator(".home-status")).to_have_text("第3季第12集")
        expect(tv.locator(".home-tags")).to_contain_text("2022 首播 · 2025 更新")
        quality = tv.locator(".home-quality").bounding_box()
        rating = tv.locator(".home-rating").bounding_box()
        status = tv.locator(".home-status").bounding_box()
        counts = tv.locator(".home-chip").first.bounding_box()
        assert quality["x"] + quality["width"] < rating["x"]
        assert counts["x"] < status["x"] and rating["y"] < status["y"]
        page.screenshot(path=str(tmp_path / "discovery-desktop.png"))

        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.get_by_role("button", name="继续轮播")).to_be_visible()
        page.locator(".home-featured button").nth(1).click()
        expect(hero).to_contain_text("片名特别长")
        assert hero.bounding_box()["height"] == 220
        assert posters.nth(1).bounding_box()["y"] == posters.first.bounding_box()["y"]
        assert posters.nth(2).bounding_box()["y"] > posters.first.bounding_box()["y"]
        # The first row should fit above the bottom navigation without scrolling.
        assert page.evaluate("window.scrollY === 0 && document.documentElement.scrollWidth <= innerWidth")
        box = posters.first.bounding_box()
        assert box["y"] + box["height"] <= page.locator(".sidebar").bounding_box()["y"]
        page.screenshot(path=str(tmp_path / "discovery-mobile.png"))
        filters = page.locator(".home-toolbar select")
        for width in (375, 320):
            page.set_viewport_size({"width": width, "height": 800})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert (filters.first.bounding_box()["y"] == filters.last.bounding_box()["y"]) == (width == 375)
        browser.close()


def test_all_anime_tabs_remain_available_on_mobile(browser_app):  # noqa: F811
    base, _, store, _ = browser_app
    store.cache_metadata(LOCAL_KEY, sample_feed(), 1800)
    labels = ["周日", "周一", "周二", "周三", "周四", "周五", "周六", "剧场版", "OVA"]
    schedule = {
        "seasons": [], "days": [
            {"weekday": day, "label": label, "items": [
                {"id": day + 1, "title": label + "测试番剧", "media": {"type": "tv", "id": day + 1}}
            ]} for day, label in enumerate(labels)
        ],
    }
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 320, "height": 700})
        page.route("**/api/v1/anime/schedule", lambda route: route.fulfill(json=schedule))
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        page.get_by_role("button", name="每日番剧", exact=True).click()
        days = page.get_by_role("tablist", name="放送星期")
        expect(days.get_by_role("tab")).to_have_count(9)
        days.get_by_role("tab", name="OVA").click()
        expect(page.get_by_role("heading", name="OVA测试番剧")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()


def test_empty_home_build_once_and_reload_cache_on_return(browser_app):  # noqa: F811
    base, app, store, _ = browser_app
    app.state.home.local.home = AsyncMock(return_value={"origin": "local", "featured": [], "sections": []})
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.clock.install()
        calls = []
        page.on("request", lambda r: calls.append(r.method) if "/api/v1/home" in r.url else None)
        sign_in(page, base, setup=True)
        assert not calls
        page.get_by_role("button", name="发现", exact=True).click()
        expect(page.get_by_text("暂时没有新收录的资源")).to_be_visible()
        assert calls == ["GET", "POST"]
        with page.expect_response(base + "/api/v1/home"):
            page.clock.fast_forward(310000)
        assert calls == ["GET", "POST", "GET"]

        page.get_by_role("button", name="资源搜索", exact=True).click()
        expect(page.locator(".home-feed")).to_be_hidden()
        page.clock.fast_forward(310000)
        assert calls == ["GET", "POST", "GET"]
        with page.expect_response(base + "/api/v1/home"):
            page.get_by_role("button", name="发现", exact=True).click()
        assert calls == ["GET", "POST", "GET", "GET"]
        with page.expect_response(base + "/api/v1/home"):
            page.reload()
        expect(page.get_by_text("暂时没有新收录的资源")).to_be_visible()
        store.cache_metadata(LOCAL_KEY, sample_feed(), 1800)
        with page.expect_response(base + "/api/v1/home"):
            page.clock.fast_forward(310000)
        expect(page.locator(".home-card")).to_have_count(12)
        assert calls.count("POST") == 1
        app.state.home.local.home.assert_awaited_once()
        browser.close()


def test_short_poll_while_local_refresh_is_pending(browser_app):  # noqa: F811
    base, app, store, _ = browser_app
    store.cache_metadata(LOCAL_KEY, sample_feed(), 1800)
    app.state.home.invalidate("local")
    updated = sample_feed()
    updated["sections"][0]["items"][0]["title"] = "新收录电影"
    app.state.home.local.home = AsyncMock(return_value=updated)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.clock.install()
        calls = []
        page.on("request", lambda r: calls.append(r.method) if "/api/v1/home" in r.url else None)
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        expect(page.locator(".home-updated")).to_contain_text("等待更新")
        assert calls == ["GET"]
        # Another client finishes the refresh while this page is waiting.
        assert page.request.post(base + "/api/v1/home/refresh").ok
        with page.expect_response(base + "/api/v1/home"):
            page.clock.fast_forward(6000)
        expect(page.locator(".home-card").filter(has_text="新收录电影")).to_be_visible()
        page.clock.fast_forward(12000)
        assert calls == ["GET", "GET"]
        browser.close()
