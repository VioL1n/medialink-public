"""Resolve the latest homepage's media references against the live local resource tables."""
import json
import time
from collections import defaultdict

from .anime import magnet
from .core import Problem, resource_key
from .home import RESOURCE_INDEX_KEY
from .sources import merge_results
from .web_sources import info_hash, published_date

RESOURCE_WINDOW = 14 * 86400
FEEDS = {"yts": "YTS", "eztv": "EZTV", "mikan": "蜜柑计划"}


def archived_torrents(db, hashes, since):
    """Resolve all hashes in one indexed query, without assuming a release detail URL exists."""
    if not hashes:
        return
    rows = db.execute("""
        SELECT r.hash, r.data, r.published FROM json_each(?) h
        JOIN home_releases r ON r.hash=h.value
        WHERE r.published>=? ORDER BY r.published DESC
    """, (json.dumps(list(hashes)), since))
    for row in rows:
        release = json.loads(row["data"])
        source = hashes[row["hash"]]
        if release.get("source") != source:
            continue
        title = release.get("title") or FEEDS[source]
        if source == "yts" and release.get("year"):
            title += f' ({release["year"]})'
        yield {
            "key": "magnet:" + row["hash"], "kind": "magnet", "title": title,
            "link": magnet(row["hash"], title), "resolution": release.get("quality"),
            "published": published_date(row["published"]), "size": None, "seeders": None,
            "sources": [{"provider": source, "name": FEEDS[source], "url": ""}],
        }


def archived_posts(db, messages, since):
    # Recheck the exact post and resource rather than reusing links or passwords from a snapshot.
    for (channel, message), keys in messages.items():
        row = db.execute("""
            SELECT m.resources, m.published FROM messages m JOIN channels c ON c.id=m.channel_id
            WHERE m.channel_id=? AND m.message_id=? AND c.enabled=1 AND unixepoch(m.published)>=?
        """, (channel, message, since)).fetchone()
        if not row:
            continue
        for resource in json.loads(row["resources"]):
            if resource.get("key") not in keys:
                continue
            try:
                if resource_key(resource.get("link") or "") == resource["key"]:
                    yield {**resource, "published": row["published"]}
            except Problem:
                continue


def home_resources(store, media, sources):
    """Only a media identity is eligible. An unknown season belongs to whole-show searches."""
    if not media:
        return []
    telegram = "telegram" in sources and "telegram" in store.settings()["enabled_search_sources"]
    with store.connect() as db:
        db.execute("BEGIN")
        # The feed may be stale during an outage. Check the original publish time of each resource.
        row = db.execute("SELECT json_extract(data, ?) FROM metadata_cache WHERE key=?",
                         (f'$."{media.type}/{media.id}"', RESOURCE_INDEX_KEY)).fetchone()
        if not row or not row[0]:
            return []
        hashes, messages = {}, defaultdict(set)
        for ref in json.loads(row[0]):
            if media.season_number is not None and media.season_number != ref.get("season"):
                continue
            source = ref.get("source")
            if source in FEEDS and (digest := info_hash(ref.get("hash"))):
                hashes[digest] = source
            elif source == "telegram" and telegram:
                messages[ref["channel_id"], ref["message_id"]].add(ref["key"])
        since = time.time() - RESOURCE_WINDOW
        results = merge_results([*archived_posts(db, messages, since), *archived_torrents(db, hashes, since)])
    for result in results:
        result["sources"].append({"provider": "home", "name": "首页已收录", "url": ""})
    return results
