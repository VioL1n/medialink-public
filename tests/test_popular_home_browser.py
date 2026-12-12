"""Popular picks in the discovery UI, using an isolated store and simulated sources."""

import os
import time

import pytest
from medialink.home import LOCAL_KEY
from playwright.sync_api import expect, sync_playwright
from test_settings_browser import browser_app, sign_in  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("MEDIALINK_BROWSER_TESTS") != "1",
                                reason="requires installed Chromium and frontend build")


def recommendation(media_id, title, live=False):
    card = {"id": f"movie/{media_id}", "kind": "movie", "title": title, "year": 2026,
            "media": {"type": "movie", "id": media_id}, "tags": ["日本", "剧情", "动画"],
            "ratings": {"tmdb": 7.5}, "origins": ["tmdb" if live else "yts"],
            "counts": {"magnet": 0 if live else 2, "cloud": 0, "online": 0}}
    if live:
        card["search_only"] = True
    else:
        card.update(qualities=["4K"], updated=media_id)
    return card


def feed(items):
    return {"source": "local", "updated": time.time(), "status": "ready", "stale": False, "refreshing": False,
            "featured": items, "sections": [{"key": "movie", "title": "电影", "items": items}]}


def test_live_recommendations_filter_carousel_and_open_details(browser_app):  # noqa: F811
    base, app, store, tmp_path = browser_app
    store.configure({"enabled_search_sources": ["nyaa"]})
    recent = recommendation(102, "近期收录")
    older = recommendation(101, "较早收录")
    live = recommendation(100, "热门推荐", live=True)
    data = feed([older, live, recent])
    data["featured"] = [older, recent, live]
    store.cache_metadata(LOCAL_KEY, {**data, "origin": "local"}, 1800)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        sort = page.get_by_label("首页排序")
        expect(sort.locator("option:checked")).to_have_text("热门优先")
        expect(sort.locator("option[value=popular]")).to_have_text("热度最高")
        info = page.get_by_role("button", name="来源与排序说明")
        info.click()
        expect(page.locator("#home-help")).to_contain_text("TMDB 周榜")
        expect(page.locator("#home-help")).to_contain_text("暂无收录记录")
        info.click()

        titles = page.locator(".home-card h3")
        picker = page.locator(".home-featured button")
        hero = page.locator(".home-hero-main")
        live_card = page.locator(".home-card").filter(has_text="热门推荐")
        expect(live_card.locator(".home-live")).to_have_text("实时搜")
        expect(live_card.locator(".home-chips,.home-quality")).to_have_count(0)
        expect(page.locator(".home-card .home-quality")).to_have_count(2)
        expect(titles).to_have_text(["较早收录", "热门推荐", "近期收录"])
        sort.select_option("recent")
        expect(titles).to_have_text(["近期收录", "较早收录", "热门推荐"])
        sort.select_option("default")
        picker.last.click()
        expect(hero.locator(".home-live")).to_have_text("实时搜")
        expect(hero).to_contain_text("热门推荐")
        page.set_viewport_size({"width": 375, "height": 812})
        page.screenshot(path=str(tmp_path / "popular-live.png"))

        # Filtering from the last slide must also reset the active index used by the switcher.
        resources = page.get_by_label("首页资源类型")
        resources.select_option(label="只看已收录")
        expect(titles).to_have_text(["较早收录", "近期收录"])
        expect(picker).to_have_count(2)
        expect(picker.first).to_have_attribute("aria-pressed", "true")
        expect(hero).to_contain_text("较早收录")
        expect(page.locator(".home-live")).to_have_count(0)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(tmp_path / "popular-indexed.png"))
        resources.select_option("all")
        expect(picker).to_have_count(3)
        expect(live_card).to_be_visible()
        calls = []
        page.on("request", lambda req: calls.append(req.url) if req.url in {
            base + "/api/v1/home", base + "/api/v1/search",
        } else None)
        with page.expect_response(base + "/api/v1/search") as response:
            live_card.click()
        assert response.value.request.post_data_json["media"] == {"id": 100, "type": "movie"}
        assert response.value.request.post_data_json["sources"] == ["nyaa"]
        assert not response.value.request.post_data_json.get("include_home")
        expect(page).to_have_url(base + "/#/media/movie/100")
        expect(page.get_by_role("checkbox", name="首页已收录")).to_have_count(0)
        expect(page.get_by_role("button", name="重新搜索资源")).to_be_visible()
        assert calls == [base + "/api/v1/search"]

        # Reload has no in-memory poster. Check its identity before the first and only search.
        calls.clear()
        with page.expect_response(base + "/api/v1/search") as response:
            page.reload()
        assert not response.value.request.post_data_json.get("include_home")
        expect(page.get_by_role("checkbox", name="首页已收录")).to_have_count(0)
        expect(page.get_by_role("button", name="重新搜索资源")).to_be_visible()
        assert calls == [base + "/api/v1/home", base + "/api/v1/search"]

        # A series with the same numeric ID is independent of the live-only movie.
        app.state.tmdb.detail.return_value.update({"type": "tv"})
        with page.expect_response(base + "/api/v1/search") as response:
            page.goto(base + "/#/media/tv/100")
        assert response.value.request.post_data_json["include_home"]
        expect(page.get_by_role("checkbox", name="首页已收录")).to_be_checked()
        assert not errors
        browser.close()


def test_live_only_empty_filter_and_refresh_with_indexed_titles(browser_app):  # noqa: F811
    base, _, _, _ = browser_app
    data = feed([recommendation(100, "热门推荐", live=True)])
    refreshed = feed([recommendation(101, "新收录影片")])
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 320, "height": 740})
        page.route("**/api/v1/home", lambda route: route.fulfill(json=data))
        page.route("**/api/v1/home/refresh", lambda route: route.fulfill(json=refreshed))
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        resources = page.get_by_label("首页资源类型")
        resources.select_option("indexed")
        expect(page.locator(".home-hero-main,.home-card")).to_have_count(0)
        page.get_by_role("button", name="清空筛选").click()
        expect(page.locator(".home-hero-main")).to_contain_text("热门推荐")
        page.get_by_label("首页画质").select_option("4K")
        expect(page.locator(".home-hero-main,.home-card")).to_have_count(0)
        page.get_by_role("button", name="清空筛选").click()
        resources.select_option("indexed")
        page.get_by_role("button", name="立即更新").click()
        expect(page.locator(".home-card")).to_contain_text("新收录影片")
        expect(resources.locator("option[value=indexed]")).to_have_count(0)
        expect(resources).to_have_value("all")
        browser.close()
