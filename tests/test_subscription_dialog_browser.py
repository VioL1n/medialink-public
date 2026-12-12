import os

import pytest
from playwright.sync_api import expect, sync_playwright
from test_settings_browser import browser_app, sign_in  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("MEDIALINK_BROWSER_TESTS") != "1",
                                reason="requires installed Chromium and frontend build")


def test_mobile_subscription_keyboard_and_submission(browser_app):  # noqa: F811
    base, _, _, _ = browser_app
    media = {"id": 23, "type": "tv"}
    show = {"id": 1, "title": "示例番剧", "media": media}
    groups = [{"id": i, "name": name, "releases": [{"hash": str(i), "episode": 1, "title": name + "发布"}]}
              for i, name in enumerate(["字幕组甲", "字幕组乙"], 1)]
    posts = []

    def subscriptions(route):
        if route.request.method == "POST":
            posts.append(route.request.post_data_json)
            route.fulfill(json={"title": show["title"], "episodes": []})
        else:
            route.fulfill(json=[])

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.route("**/api/v1/subscriptions", subscriptions)
        page.route("**/api/v1/anime/schedule*", lambda r: r.fulfill(json={
            "seasons": [], "days": [{"weekday": 1, "label": "周一", "items": [show]}]}))
        page.route("**/api/v1/anime/bangumi/1", lambda r: r.fulfill(json={
            **show, "target": "/示例/番剧", "subgroups": groups}))
        page.route("**/api/v1/tmdb/tv/23", lambda r: r.fulfill(json={"title": show["title"]}))
        page.route("**/api/v1/naming/layout*", lambda r: r.fulfill(json={"folder": show["title"]}))
        page.route("**/api/v1/directories*", lambda r: r.fulfill(json={
            "path": "/示例", "root": "/示例", "directories": [{"name": "番剧", "path": "/示例/番剧"}]}))
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="追番订阅", exact=True).click()
        page.get_by_role("button", name="去每日番剧订阅").click()
        subscribe = page.get_by_role("button", name="订阅", exact=True)
        subscribe.click()
        dialog = page.get_by_role("dialog", name="订阅番剧")
        first = dialog.get_by_role("radio", name="字幕组甲")
        expect(first).to_be_checked()
        page.keyboard.press("Escape")
        expect(subscribe).to_be_focused()
        subscribe.click()
        submit = dialog.get_by_role("button", name="订阅并自动入库")
        season = dialog.get_by_role("spinbutton", name="所选季数")
        expect(season).to_be_visible()
        assert season.evaluate("el => el.required")
        expect(submit).to_be_disabled()
        for width in (390, 320):
            page.set_viewport_size({"width": width, "height": 720})
            expect(submit).to_be_in_viewport(ratio=1)
            assert dialog.locator("form").evaluate("el => el.scrollWidth <= el.clientWidth")

        season.fill("3")
        expect(submit).to_be_enabled()
        first.press("ArrowRight")
        expect(dialog.get_by_role("radio", name="字幕组乙")).to_be_checked()
        expect(dialog.get_by_text("字幕组乙发布")).to_be_visible()
        assert not posts
        dialog.get_by_label("必须包含的关键词").fill("CHS, 简体")
        dialog.get_by_label("要排除的关键词").fill("HEVC")
        dialog.get_by_label("补齐已播出集数").uncheck()
        submit.click()
        expect(dialog).to_have_count(0)
        assert posts == [{"bangumi_id": 1, "subgroup_id": 2, "media": {**media, "season_number": 3},
                          "target": "/示例/番剧", "backfill": False,
                          "rules": {"resolution": "1080P", "include": ["CHS", "简体"], "exclude": ["HEVC"]}}]
        browser.close()
