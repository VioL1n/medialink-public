import sqlite3
from contextlib import closing

import httpx
import pytest
from medialink import deployment


@pytest.fixture
def install(tmp_path, monkeypatch):
    database = tmp_path / "data.db"
    with closing(sqlite3.connect(database)) as db:
        db.executescript("CREATE TABLE x_setting_items(key, value); CREATE TABLE x_storages(mount_path, driver, addition);")
    monkeypatch.setattr(deployment, "DATABASE", database)
    monkeypatch.setattr(deployment, "STRM", tmp_path)
    responses = {
        "http://127.0.0.1:8766/": httpx.Response(200, headers={"Set-Cookie": "test=ignored"}),
        "http://127.0.0.1:8766/api/v1/settings": httpx.Response(401),
        "http://openlist:5244/api/public/settings": httpx.Response(200, json={"code": 200}),
        "http://emby:8096/System/Info/Public": httpx.Response(200, json={"Version": "test"}),
    }
    seen = []

    def handle(request):
        assert "authorization" not in request.headers and "cookie" not in request.headers
        seen.append(str(request.url))
        return responses[str(request.url)]

    client = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(deployment.httpx, "Client", lambda **kwargs: client)
    return responses, seen


@pytest.mark.parametrize("stack", [False, True])
def test_deployment_endpoints(install, stack, tmp_path, capsys):
    responses, seen = install
    assert deployment.main(["--stack"] if stack else []) == 0
    assert seen == list(responses)[:4 if stack else 2]
    assert "尚未验证" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == [deployment.DATABASE]


@pytest.mark.parametrize("index,status,body,error", [
    (0, 404, "secret", "首页"),
    (1, 200, "secret", "401"),
    (2, 200, '{"code":500,"message":"secret"}', "OpenList"),
    (2, 503, '{"code":200}', "OpenList"),
    (3, 200, "secret", "Emby"),
    (3, 200, '{"Version":""}', "Emby"),
    (3, 200, "[]", "Emby"),
])
def test_deployment_failure_is_redacted(install, index, status, body, error, capsys):
    responses, _ = install
    responses[list(responses)[index]] = httpx.Response(status, text=body)
    assert deployment.main(["--stack", "--timeout", "0"]) == 1
    output = capsys.readouterr()
    assert error in output.err
    assert "secret" not in output.out + output.err


def test_deployment_mount_checks(install, monkeypatch):
    monkeypatch.setattr(deployment.os, "access", lambda path, mode: False)
    assert "/strm" in deployment.check(None, False)
    with closing(sqlite3.connect(deployment.DATABASE)) as db:
        db.execute("DROP TABLE x_storages")
    assert "表结构" in deployment.check(None, False)
    deployment.DATABASE.unlink()
    assert "表结构" in deployment.check(None, False)
    assert not deployment.DATABASE.exists()


def test_deployment_retries_startup(install, monkeypatch):
    responses, seen = install
    homepage = next(iter(responses))
    responses[homepage] = httpx.Response(503)
    monkeypatch.setattr(deployment.time, "sleep", lambda _: responses.update({homepage: httpx.Response(200)}))
    assert deployment.main([]) == 0
    assert seen.count(homepage) == 2
