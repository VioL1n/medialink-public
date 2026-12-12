"""Check the Compose mounts and public endpoints without using credentials."""

import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path

import httpx

from .clients import readonly_database

DATABASE = Path("/openlist-data/data.db")
STRM = Path("/strm")
LOCAL = "http://127.0.0.1:8766"


def check(client, stack):
    try:
        with readonly_database(DATABASE) as db:
            db.execute("PRAGMA busy_timeout=1000")
            # Validate the columns used by MediaLink, without reading any rows.
            db.execute("SELECT key, value FROM x_setting_items LIMIT 0")
            db.execute("SELECT mount_path, driver, addition FROM x_storages LIMIT 0")
    except (sqlite3.Error, OSError, ValueError, RuntimeError):
        return "无法读取 OpenList 表结构，请检查 /openlist-data/data.db、WAL/SHM、读取权限及 x_ 表前缀。"
    if not STRM.is_dir() or not os.access(STRM, os.R_OK | os.W_OK | os.X_OK):
        return "STRM 目录 /strm 不存在或权限不足，请检查挂载和用户 1001:1001 的读写权限。"

    error = "MediaLink 首页未就绪，请检查容器状态和前端构建。"
    try:
        if client.get(LOCAL + "/").status_code != 200:
            return error
        error = "MediaLink 未登录访问设置接口应返回 401，请检查服务与认证配置。"
        client.cookies.clear()
        if client.get(LOCAL + "/api/v1/settings").status_code != 401:
            return error
        if stack:
            error = "OpenList 公共接口未就绪，请检查 openlist 容器和内部端口 5244。"
            response = client.get("http://openlist:5244/api/public/settings")
            if response.status_code != 200 or response.json().get("code") != 200:
                return error
            error = "Emby 公共接口未就绪，请检查 emby 容器和内部端口 8096。"
            response = client.get("http://emby:8096/System/Info/Public")
            if response.status_code != 200 or not response.json().get("Version"):
                return error
    except (httpx.HTTPError, ValueError, AttributeError, RecursionError):
        return error
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="在 MediaLink 容器内检查 Compose 部署")
    parser.add_argument("--stack", action="store_true", help="同时检查同组 OpenList 和 Emby 服务")
    parser.add_argument("--timeout", type=int, default=45, help="重试等待秒数，0 表示仅检查一次")
    args = parser.parse_args(argv)
    deadline = time.monotonic() + args.timeout
    with httpx.Client(timeout=2, trust_env=False) as client:
        while error := check(client, args.stack):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(f"部署自检失败，{error}", file=sys.stderr)
                return 1
            time.sleep(min(1, remaining))
    print("基础部署自检通过。尚未验证 115 授权、实际入库、STRM 生成、Emby 刷新与播放。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
