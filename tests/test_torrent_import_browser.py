import os
from unittest.mock import AsyncMock

import pytest
from medialink.torbt import TorBT
from medialink.torrent_files import parse_torrent
from playwright.sync_api import expect, sync_playwright
from test_settings_browser import sign_in
from test_torbt import page as results_page
from test_torbt import row
from test_torrent_import import sample_torrent

pytest_plugins = ["test_settings_browser"]
pytestmark = pytest.mark.skipif(os.environ.get("MEDIALINK_BROWSER_TESTS") != "1", reason="requires Chromium and built UI")


def test_search_and_torrent_import_share_preview(browser_app):
    base, app, store, tmp_path = browser_app
    store.configure({"enabled_search_sources": ["torbt"], "default_use_tmdb": False})
    sample = sample_torrent()
    local = parse_torrent(sample)
    digest = local["preview"]["infohash"]
    body = results_page(row("Movie.2020.1080p", "/magnet/" + digest))
    app.state.torbt.search.return_value = TorBT.parse(body, "https://torbt.example", "Movie")
    app.state.openlist.get = AsyncMock(return_value={"is_dir": True})
    app.state.openlist.entries = AsyncMock(return_value=[])
    app.state.openlist.offline = AsyncMock()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 910})
        errors, requests = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda r: requests.append(r.url) if r.method == "POST" else None)
        sign_in(page, base, setup=True)
        page.get_by_role("button", name="资源搜索", exact=True).click()
        expect(page.get_by_label("TorBT", exact=True)).to_be_checked()
        page.get_by_label("影视资源关键词").fill("Movie")
        page.get_by_role("button", name="搜索资源", exact=True).click()
        expect(page.locator(".resource-sources a")).to_have_attribute("href", "https://torbt.example/magnet/" + digest)
        page.get_by_role("button", name="导入种子").click()
        picker = page.get_by_label("选择种子文件")
        file = {"name": "Example.torrent", "mimeType": "application/x-bittorrent", "buffer": sample}
        picker.set_input_files({**file, "buffer": b"not a torrent"})
        expect(page.get_by_role("alert")).to_contain_text("种子文件")
        assert not store.tasks()
        picker.set_input_files(file)
        expect(page.get_by_text("种子内的文件", exact=True)).to_be_visible()
        assert not any(s.endswith("/magnets/preview") for s in requests)
        page.screenshot(path=str(tmp_path / "torrent-desktop.png"))
        page.locator(".modal-close").click()
        page.goto(base + "/#/media/movie/100")
        expect(page.locator(".resource-sources a")).to_have_text("TorBT")
        page.locator(".resource-add").first.click()
        expect(page.get_by_text("磁力内的文件", exact=True)).to_be_visible()
        item = page.get_by_role("checkbox", name="选择目录 合集", exact=True)
        expect(item).to_be_visible()
        app.state.magnets.resolve.assert_not_awaited()
        page.locator(".modal-close").click()
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("button", name="导入种子").click()
        expect(picker).to_be_visible()
        page.screenshot(path=str(tmp_path / "torrent-mobile.png"))
        picker.set_input_files(file)
        expect(page.get_by_text("种子内的文件", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("checkbox", name="自动规范命名", exact=True).uncheck()
        page.get_by_role("button", name="清空", exact=True).click()
        expect(page.get_by_role("button", name="确认入库", exact=True)).to_be_disabled()
        page.get_by_label("选择文件 合集/第一季/Show.S01E01.1080p.mkv", exact=True).check()
        assert not store.tasks()
        page.get_by_role("button", name="确认入库", exact=True).click()
        expect(page.get_by_text("任务已添加，可在入库任务中查看", exact=True)).to_be_visible()
        task, = store.tasks()
        assert task["resource_key"] == "magnet:" + digest
        assert task["payload"]["magnet_selection"]["selected_ids"] == [local["preview"]["files"][0]["id"]]
        app.state.openlist.offline.assert_not_awaited()
        assert not errors
        browser.close()
