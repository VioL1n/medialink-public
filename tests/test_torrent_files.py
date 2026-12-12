import hashlib

import libtorrent as lt
import pytest
from medialink.core import Problem, resource_key
from medialink.magnets import preview_snapshot
from medialink.torrent_files import MAX_TORRENT_BYTES, parse_torrent


def single():
    return {b"name": "电影.mp4".encode(), b"length": 123, b"piece length": 16384, b"pieces": b"x" * 20}


def multi(*entries):
    return {b"name": b"Season", b"files": list(entries), b"piece length": 16384, b"pieces": b"x" * 20}


def entry(*parts, length=10):
    return {b"length": length, b"path": list(parts)}


def encoded(info):
    return lt.bencode({b"info": info})


def test_local_only_single_file_uses_info_hash_and_drops_tracker_metadata(monkeypatch):
    monkeypatch.setattr(lt, "session", lambda *args: pytest.fail("A local preview must not start a session"))
    info = single()
    tracker = b"https://example.invalid/secret/announce"
    data = lt.bencode({b"announce": tracker, b"announce-list": [[tracker]], b"url-list": [tracker], b"info": info})
    result = parse_torrent(data)
    digest = hashlib.sha1(lt.bencode(info)).hexdigest()
    assert result == {"title": "电影.mp4", "link": "magnet:?xt=urn:btih:" + digest,
                      "preview": preview_snapshot(digest, "电影.mp4", [{"path": "电影.mp4", "size": 123}])}
    assert resource_key(result["link"]) == "magnet:" + digest
    assert result == parse_torrent(encoded(info))


def test_v1_keeps_hash_of_original_info_bytes_even_for_legacy_key_order():
    info = b"d4:name5:a.mkv6:lengthi1e12:piece lengthi16384e6:pieces20:" + b"x" * 20 + b"e"
    assert parse_torrent(b"d4:info" + info + b"e")["preview"]["infohash"] == hashlib.sha1(info).hexdigest()


def test_multi_file_preview_supports_unicode_legacy_names_and_curation():
    folder = "第一季".encode()
    main = entry(b"legacy.mkv", length=12000) | {b"path.utf-8": [folder, "正片.mkv".encode()]}
    info = multi(main, entry(folder, "正片.zh.srt".encode()), entry(b"www.example.com.mp4"))
    info[b"name.utf-8"] = "剧集".encode()
    result = parse_torrent(encoded(info))
    preview = result["preview"]
    assert preview["root"] == result["title"] == "剧集"
    assert preview["total_size"] == 12020
    assert [(f["path"], f["role"], f["keep"]) for f in preview["files"]] == [
        ("剧集/第一季/正片.mkv", "video", True), ("剧集/第一季/正片.zh.srt", "subtitle", True),
        ("剧集/www.example.com.mp4", "ad", False),
    ]


def hybrid():
    root = {b"": {b"length": 2, b"pieces root": b"r" * 32}}
    pad = entry(b".pad", b"16382", length=16382) | {b"attr": b"p"}
    info = multi(entry(b"a.mkv", length=2), pad, entry(b"b.mkv", length=2))
    return info | {b"meta version": 2, b"file tree": {b"a.mkv": root, b"b.mkv": root}, b"pieces": b"x" * 40}


def test_hybrid_uses_v1_hash_and_excludes_padding_from_preview_and_size():
    info = hybrid()
    result = parse_torrent(encoded(info))
    assert result["link"] == "magnet:?xt=urn:btih:" + hashlib.sha1(lt.bencode(info)).hexdigest()
    assert [x["path"] for x in result["preview"]["files"]] == ["Season/a.mkv", "Season/b.mkv"]
    assert result["preview"]["total_size"] == 4


def test_rejects_v2_only_and_private_torrents():
    pure_v2 = {k: v for k, v in hybrid().items() if k not in {b"files", b"pieces"}}
    with pytest.raises(Problem, match="纯 v2"):
        parse_torrent(encoded(pure_v2))
    with pytest.raises(Problem, match="私有"):
        parse_torrent(encoded(single() | {b"private": 1}))


@pytest.mark.parametrize("name", [b"", b"/file", b"C:", b".", b"..", b"a/b", b"a\\b", b"a\x00b", b"a\nb"])
def test_rejects_unsafe_raw_names_even_when_an_alternative_is_valid(name):
    for info in [
        single() | {b"name": name, b"name.utf-8": b"safe.mp4"},
        single() | {b"name.utf-8": name},
        multi(entry(name, b"a.mkv") | {b"path.utf-8": [b"safe.mp4"]}),
        multi(entry(b"safe.mp4") | {b"path.utf-8": [name]}),
    ]:
        with pytest.raises(Problem, match="不安全"):
            parse_torrent(encoded(info))


def test_paths_are_checked_before_libtorrent_truncates_long_components():
    for info in [single() | {b"name": b"x" * 2001}, multi(entry(b"a" * 1200, b"b" * 900))]:
        with pytest.raises(Problem, match="不安全"):
            parse_torrent(encoded(info))


@pytest.mark.parametrize("info", [
    single() | {b"attr": b"l"},
    multi(entry(b"a.mkv") | {b"symlink path": [b"target"]}),
    multi(entry(b"a.mkv") | {b"attr": b"xl"}),
    hybrid() | {b"file tree": {b"x": {b"": {b"attr": b"l"}}}},
])
def test_rejects_symlinks_before_libtorrent_can_strip_them(info):
    with pytest.raises(Problem, match="符号链接"):
        parse_torrent(encoded(info))


@pytest.mark.parametrize("info", [
    {}, single() | {b"pieces": b"short"}, single() | {b"length": -1}, multi(), multi(entry()),
    multi(entry(b"a.mkv"), entry(b"a.mkv")), multi(entry(b"d"), entry(b"d", b"a.mkv")),
    multi(entry(b"a") | {b"attr": b"p"}), multi(entry(*([b"a"] * 64))),
    hybrid() | {b"file tree": {b"..": {b"file": {b"": {b"length": 2}}}}},
])
def test_rejects_invalid_file_layouts(info):
    with pytest.raises(Problem) as exc:
        parse_torrent(encoded(info))
    assert exc.value.code == 422


@pytest.mark.parametrize("data", [
    b"", b"<html>Login</html>", b"not a torrent", b"le", encoded(single())[:-1],
    encoded(single()) + b"more", b"d4:info" + lt.bencode(single()) + b"4:info" + lt.bencode(single()) + b"e",
])
def test_rejects_unreadable_or_ambiguous_torrents(data):
    with pytest.raises(Problem) as exc:
        parse_torrent(data)
    assert exc.value.code == 422


def test_size_and_file_count_limits(monkeypatch):
    monkeypatch.setattr(lt, "torrent_info", lambda *args: pytest.fail("Expected rejection before loading metadata"))
    with pytest.raises(Problem) as exc:
        parse_torrent(b"x" * (MAX_TORRENT_BYTES + 1))
    assert exc.value.code == 413
    with pytest.raises(Problem, match="20,000"):
        parse_torrent(encoded(multi(*([entry(b"x")] * 20001))))
