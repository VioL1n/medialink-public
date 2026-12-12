"""Shared navigation, dark controls and small-screen access to actions."""

import os

import pytest
from playwright.sync_api import expect, sync_playwright
from test_settings_browser import browser_app, sign_in  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("MEDIALINK_BROWSER_TESTS") != "1",
                                reason="requires installed Chromium and frontend build")


def test_navigation_and_mobile_actions(browser_app):  # noqa: F811
    base, _, store, _ = browser_app
    name = "测试剧集." + "Long.Title." * 12 + "S01E07"
    store.create_task("magnet:" + "b" * 40, "/115/剧集", {"kind": "magnet", "title": name})
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(reduced_motion="reduce")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        sign_in(page, base, setup=True)
        nav = page.get_by_role("navigation", name="主导航")
        expect(nav.get_by_role("button")).to_have_count(6)

        for width, height in [(1440, 900), (768, 1024), (375, 812)]:
            page.set_viewport_size({"width": width, "height": height})
            for label in ["入库任务", "Telegram 频道", "追番订阅", "资源搜索"]:
                button = nav.get_by_role("button", name=label, exact=True)
                button.click()
                expect(button).to_have_attribute("aria-current", "page")
                expect(button).to_be_in_viewport(ratio=1)
                expect(page.get_by_role("heading", name=label, exact=True)).to_be_visible()
                if label == "入库任务":
                    expect(page.get_by_text(name, exact=True)).to_be_visible()
                    expect(nav.locator(".nav-count")).to_have_text("1")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

            page.get_by_role("button", name="粘贴链接").click()
            dialog = page.get_by_role("dialog", name="粘贴资源链接")
            expect(dialog.get_by_role("button", name="选择入库目录")).to_be_in_viewport(ratio=1)
            expect(dialog.locator("textarea")).to_have_css("color-scheme", "dark")
            dialog.get_by_role("button", name="关闭弹窗").click()
            expect(dialog).to_have_count(0)
            nav.get_by_role("button", name="设置", exact=True).click()
            logout = page.get_by_role("button", name="退出登录", exact=True)
            expect(logout).to_be_in_viewport(ratio=1)

        logout.click()
        expect(page.get_by_role("button", name="登录 MediaLink")).to_be_visible()
        expect(page.get_by_label("个人访问密码")).to_be_empty()
        assert not errors
        browser.close()
