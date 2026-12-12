"""Exercise the real Vue, SSE and task flow against temporary offline services."""
import os

import pytest
from medialink.agent_intent import AgentIntent
from medialink.core import Problem
from medialink.home import LOCAL_KEY
from playwright.sync_api import expect, sync_playwright
from test_agent import SHARE, configure, release
from test_discovery_browser import sample_feed
from test_settings_browser import browser_app, sign_in  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("MEDIALINK_BROWSER_TESTS") != "1",
                                reason="requires isolated frontend build and Chromium")


def test_home_agent_card_to_task(browser_app):  # noqa: F811
    base, app, store, tmp = browser_app
    configure(app, store)
    store.cache_metadata(LOCAL_KEY, sample_feed(), 1800)
    app.state.nyaa.search.return_value.append(release("星际穿越 2014 1080P 中字", SHARE, "10 GB"))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 930}, reduced_motion="reduce")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        prompt = page.get_by_label("AI 入库请求")
        expect(prompt).to_be_visible()
        prompt.fill("帮我把《星际穿越》入库，优先 4K REMUX")
        prompt.press("Enter")
        panel = page.get_by_role("dialog", name="入库助手")
        expect(panel).to_be_visible()
        expect(panel.get_by_role("button", name="确认入库")).to_be_enabled()
        expect(panel.locator(".agent-review")).to_contain_text("2160P")
        page.screenshot(path=tmp / "agent-desktop.png")
        page.set_viewport_size({"width": 390, "height": 844})
        expect(panel.get_by_role("button", name="确认入库")).to_be_in_viewport()
        page.screenshot(path=tmp / "agent-confirm-mobile.png")
        page.set_viewport_size({"width": 1366, "height": 930})
        assert not store.tasks()
        panel.get_by_role("button", name="换版本").click()
        panel.get_by_role("button", name="星际穿越 2014 1080P 中字").click()
        expect(panel.locator(".agent-release")).to_contain_text("1080P")
        panel.get_by_role("button", name="查看和修改").click()
        panel.locator(".agent-file select").first.select_option("720P")
        app.state.llm.agent_intent.return_value = AgentIntent(action="status")
        panel.get_by_label("消息").fill("帮我看看有没有正在入库的任务")
        panel.get_by_role("button", name="发送").click()
        expect(panel).to_contain_text("没有找到相关入库任务")
        expect(panel.locator(".agent-file select").first).to_have_value("720P")
        panel.get_by_role("button", name="保存修改").click()
        expect(panel.locator(".agent-output")).to_contain_text("720P")
        assert not store.tasks()
        for width in [320, 390]:
            page.set_viewport_size({"width": width, "height": 844})
            assert panel.evaluate("e=>e.clientWidth===innerWidth && e.scrollWidth<=innerWidth")
            assert panel.locator(".agent-log").evaluate("e=>e.scrollWidth<=e.clientWidth")
        page.screenshot(path=tmp / "agent-mobile.png")
        panel.get_by_role("button", name="确认入库").click()
        expect(panel.locator(".agent-task")).to_contain_text("等待处理")
        assert len(store.tasks()) == 1
        panel.get_by_label("消息").fill("刚才的任务到哪了？")
        panel.get_by_role("button", name="发送").click()
        expect(panel.locator(".agent-task")).to_have_count(2)
        panel.get_by_role("button", name="查看详情").last.click()
        expect(panel).to_be_hidden()
        expect(page.get_by_role("heading", name="任务详情")).to_be_visible()
        page.get_by_role("dialog", name="任务详情").get_by_role("button", name="关闭弹窗").click()
        expect(panel).to_be_visible()
        expect(panel.locator(".agent-task")).to_have_count(2)
        assert not errors
        browser.close()


def test_mobile_agent_onboarding_and_clear(browser_app):  # noqa: F811
    base, app, store, tmp = browser_app
    store.cache_metadata(LOCAL_KEY, sample_feed(), 1800)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 375, "height": 812}, reduced_motion="reduce")
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        page.get_by_role("button", name="入库助手", exact=True).click()
        page.get_by_role("button", name="设置入库助手").click()
        expect(page.get_by_label("启用首页入库助手")).to_be_visible()
        configure(app, store)
        page.reload()
        page.get_by_role("button", name="发现", exact=True).click()
        page.get_by_role("button", name="入库助手", exact=True).click()
        panel = page.get_by_role("dialog", name="入库助手")
        panel.locator(".agent-example").first.click()
        expect(panel.get_by_label("消息")).to_have_value("帮我把《星际穿越》入库，优先 4K REMUX。")
        panel.get_by_label("消息").fill("《星际穿越》" + SHARE + " 提取码：x123")
        panel.get_by_role("button", name="发送").click()
        expect(panel.get_by_role("button", name="确认入库")).to_be_enabled()
        expect(panel).not_to_contain_text("x123")
        expect(panel).not_to_contain_text("privateshare")
        with page.expect_response(lambda r: "/agent/sessions/" in r.url and r.status == 204):
            panel.get_by_role("button", name="清空对话").click()
        expect(panel.locator(".agent-review")).to_have_count(0)
        assert not app.state.agent.sessions and not store.tasks()
        browser.close()


@pytest.mark.parametrize("from_home", [False, True])
def test_expired_turn_restores_input_without_resending(browser_app, from_home):  # noqa: F811
    base, app, store, _ = browser_app
    configure(app, store)
    store.cache_metadata(LOCAL_KEY, sample_feed(), 1800)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 930})
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        prompt = page.get_by_label("AI 入库请求")
        prompt.fill("帮我把星际穿越入库")
        prompt.press("Enter")
        panel = page.get_by_role("dialog", name="入库助手")
        expect(panel.get_by_role("button", name="确认入库")).to_be_enabled()
        assert app.state.llm.agent_intent.await_count == 1

        # Switching models elsewhere invalidates sessions without logging out this page.
        response = page.request.patch(base + "/api/v1/settings", data={"llm_agent_model": "replacement"},
                                      headers={"Origin": base})
        assert response.ok and not app.state.agent.sessions
        compose = panel.get_by_label("消息")
        if from_home:
            panel.get_by_role("button", name="关闭入库助手").click()
        field = prompt if from_home else compose
        request = "重新搜索星际穿越，优先 4K"
        field.fill(request)
        with page.expect_response(lambda r: r.url.endswith("/agent/turns") and r.status == 404):
            field.press("Enter")
        expect(panel.get_by_role("alert")).to_contain_text("已恢复输入")
        expect(compose).to_have_value(request)
        expect(panel.locator(".agent-review")).to_have_count(0)
        expect(panel.locator(".agent-message")).not_to_contain_text([request])
        assert not app.state.agent.sessions and app.state.llm.agent_intent.await_count == 1
        assert request not in page.evaluate("JSON.stringify([localStorage,sessionStorage])")

        panel.get_by_role("button", name="发送").click()
        expect(panel.get_by_role("button", name="确认入库")).to_be_enabled()
        expect(compose).to_have_value("")
        assert app.state.llm.agent_intent.await_count == 2
        assert app.state.llm.agent_intent.await_args.args[0] == request
        assert not store.tasks()
        browser.close()


def test_expired_password_prompt_keeps_code_local(browser_app):  # noqa: F811
    base, app, store, _ = browser_app
    configure(app, store)
    store.cache_metadata(LOCAL_KEY, sample_feed(), 1800)
    app.state.p115.share_entries.side_effect = Problem("请提供提取码", 422)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="发现", exact=True).click()
        page.get_by_role("button", name="入库助手", exact=True).click()
        panel = page.get_by_role("dialog", name="入库助手")
        compose = panel.get_by_label("消息")
        compose.fill(SHARE)
        compose.press("Enter")
        expect(panel.get_by_role("button", name="重试")).to_be_enabled()
        response = page.request.patch(base + "/api/v1/settings", data={"llm_agent_model": "replacement"},
                                      headers={"Origin": base})
        assert response.ok
        compose.fill("z123")
        compose.press("Enter")
        expect(compose).to_have_value("提取码 z123")
        expect(panel.get_by_role("alert")).to_contain_text("补上原分享链接")
        expect(panel.locator(".agent-log")).not_to_contain_text("z123")
        assert not app.state.agent.sessions and not store.tasks()
        app.state.llm.agent_intent.assert_not_awaited()
        browser.close()
