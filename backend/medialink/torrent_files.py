"""Parse an uploaded .torrent in memory, without creating a libtorrent session."""
import re

from .core import Problem
from .magnets import MAX_FILES, preview_snapshot, safe_relative_path, torrent_entries

MAX_TORRENT_BYTES = 8 * 1024 * 1024
INVALID = "种子文件损坏或格式无效，请选择完整的 .torrent 文件"
UNSAFE = "种子包含不安全文件路径"
SYMLINK = "种子包含不支持的符号链接"
V2_ONLY = "暂不支持纯 v2 种子，请选择 v1 或混合种子"


def _component(value):
    # Path components are separate byte strings, even on legacy non-UTF8 torrents.
    if (not isinstance(value, bytes) or not value.strip() or re.search(rb"^[A-Za-z]:|[/\x00-\x1f\x7f]", value)):
        raise Problem(UNSAFE, 422)
    return safe_relative_path(value.decode("utf-8", "surrogateescape"))


def _check_entry(entry):
    if not isinstance(entry, dict) or not isinstance(entry.get(b"attr", b""), bytes):
        raise Problem(INVALID, 422)
    if b"l" in entry.get(b"attr", b"") or b"symlink path" in entry:
        raise Problem(SYMLINK, 422)


def _check_tree(tree, depth=0):
    """Hybrid torrents also carry a separate v2 path tree."""
    if not isinstance(tree, dict) or not tree:
        raise Problem(INVALID, 422)
    if depth > 64:
        raise Problem(UNSAFE, 422)
    for part, node in tree.items():
        if part == b"":
            _check_entry(node)
        else:
            _component(part)
            _check_tree(node, depth + 1)


def _check_info(info):
    # libtorrent cleans paths and can drop malformed symlink flags on load.
    # Check both the original and the UTF-8 variants before that happens.
    _check_entry(info)
    if info.get(b"private", 0) != 0:
        raise Problem("不支持私有种子，不能将其作为公开磁力提交", 422)
    if info.get(b"meta version") == 2 and b"pieces" not in info:
        raise Problem(V2_ONLY, 422)
    root = _component(info.get(b"name"))
    if b"name.utf-8" in info:
        root = _component(info[b"name.utf-8"])
    if b"file tree" in info:
        _check_tree(info[b"file tree"])
    if b"files" not in info:
        return
    files = info[b"files"]
    if not isinstance(files, list) or b"length" in info:
        raise Problem(INVALID, 422)
    if not files or len(files) > MAX_FILES:
        raise Problem("种子文件列表为空或超过 20,000 个文件", 422)
    for entry in files:
        _check_entry(entry)
        paths = [entry.get(b"path")]
        if b"path.utf-8" in entry:
            paths.append(entry[b"path.utf-8"])
        for parts in paths:
            if not isinstance(parts, list) or not 1 <= len(parts) < 64:
                raise Problem(UNSAFE, 422)
            safe_relative_path("/".join([root, *map(_component, parts)]))


def parse_torrent(content: bytes) -> dict:
    if not isinstance(content, bytes) or not content:
        raise Problem(INVALID, 422)
    if len(content) > MAX_TORRENT_BYTES:
        raise Problem("种子文件不能超过 8 MiB", 413)
    try:
        import libtorrent as lt
    except ImportError:
        raise Problem("当前环境缺少种子解析组件 libtorrent", 503) from None

    try:
        data = lt.bdecode(content)
        # bdecode tolerates trailing data and duplicate keys. Both shrink on
        # re-encoding. Keep the *original* bytes for the hash, including key order.
        if not isinstance(data, dict) or len(lt.bencode(data)) != len(content):
            raise Problem(INVALID, 422)
        _check_info(data.get(b"info"))
        torrent = lt.torrent_info(content)
        hashes = torrent.info_hashes()
        if not hashes.has_v1():
            raise Problem(V2_ONLY, 422)
        infohash = str(hashes.v1)
        files = torrent_entries(torrent, lt.file_storage)
        title = torrent.name()
    except (RuntimeError, ValueError, TypeError, OverflowError):
        raise Problem(INVALID, 422) from None
    # Do not forward trackers, passkeys, web seeds or other untrusted metadata.
    return {"link": "magnet:?xt=urn:btih:" + infohash, "title": title[:220],
            "preview": preview_snapshot(infohash, title, files)}
