"""Resolve release-season numbering against a selected TMDB season, without changing the work."""
import json
import re
from pathlib import PurePosixPath

from .core import Problem, blocking
from .llm import BATCH_SIZE
from .naming import EXPLICIT_EPISODE, build_plan, episode_info, matching_season, tmdb_seasons
from .tmdb import normalize_title, text

# A release title follows SxxExx and ends before technical tags.
TECHNICAL = re.compile(r"(?i)(?:^|[. _\[(-])(?:\d{3,4}[pi]|4k|web[. -]?dl|webrip|bluray|x26[45]|h[. ]?26[45])\b")


def conflicts(naming):
    media = naming.get("media") or {}
    seasons = tmdb_seasons(media) or {}
    selected = matching_season(naming)
    if (naming.get("version") != 2 or media.get("type") != "tv" or not selected
            or selected not in seasons or not seasons[selected]):
        return []
    result = []
    for item in naming.get("plan", []):
        if item["kind"] != "video" or not item.get("error") or naming.get("overrides", {}).get(item["id"]):
            continue
        stem = PurePosixPath(item["source"]).stem
        marker = EXPLICIT_EPISODE.search(stem)
        season, episode, error, _ = episode_info(item["source"])
        # Never override a valid alternative season, specials, merged episodes or inconsistent paths.
        if not marker or not season or season in seasons or error:
            continue
        title = TECHNICAL.split(stem[marker.end():], 1)[0].strip(" ._-[]()")
        result.append((item, season, episode, title))
    return result


def can_retry_matching(task):
    payload = task["payload"]
    naming = payload.get("naming") or {}
    return (task["state"] == "needs_attention" and payload.get("resume_state") == "naming_planning"
            and payload.get("pipeline") == 2 and not naming.get("locked") and not naming.get("llm")
            and not naming.get("review_required") and not naming.get("preview") and bool(conflicts(naming)))


def established_offset(store, subscription, media_id, selected, season, offset):
    """Keep a subscription's existing folder only after two consistent manual corrections."""
    with store.connect() as db:
        rows = db.execute("""
            SELECT json_extract(payload,'$.subscription.episode'), json_extract(payload,'$.naming.overrides')
            FROM tasks WHERE state='completed' AND json_extract(payload,'$.subscription.id')=?
            AND json_extract(payload,'$.naming.media.id')=? AND json_extract(payload,'$.naming.season_number') IN (?,?)
            """, (subscription, media_id, selected, season))
        anchors = set()
        for absolute, raw in rows:
            overrides = json.loads(raw) if raw else {}
            if len(overrides) != 1:
                continue
            value = next(iter(overrides.values()))
            if value.get("season_number") != season or not value.get("episode_number") or not absolute:
                continue
            if absolute - value["episode_number"] != offset:
                return False
            anchors.add(absolute)
    return len(anchors) >= 2


async def match_episodes(naming, tmdb, llm=None, subscription=None):
    pending = conflicts(naming)
    if not pending:
        return naming
    media = naming["media"]
    selected = matching_season(naming)
    limit = tmdb_seasons(media)[selected]
    catalog = await tmdb.season(media["id"], selected)
    rows = catalog["episodes"]
    titles = {number: [text(row.get("name"))] for number, row in rows.items() if number <= limit}
    try:
        english = await tmdb.season(media["id"], selected, "en-US")
        for number, row in english["episodes"].items():
            if number in titles and rows[number]["id"] == row["id"]:
                titles[number].append(text(row.get("name")))
    except Problem:
        pass
    names = {}
    for number, labels in titles.items():
        for label in labels:
            key = normalize_title(label)
            if len(key) >= 3 and not re.fullmatch(r"(?:episode|ep|第)?\d+[集話话]?", key):
                names.setdefault(key, set()).add(number)
    matches = dict(naming.get("episode_matches", {}))
    feed = subscription if subscription and sum(p["kind"] == "video" for p in naming["plan"]) == 1 else {}
    candidates = []
    source_numbers = {}
    for item, season, episode, title in pending:
        identifier = item["id"]
        options = names.get(normalize_title(title), set())
        absolute = feed.get("episode")
        consistent = absolute is None or absolute in options or absolute == episode
        if len(options) == 1 and consistent:
            number = next(iter(options))
            keep = (absolute == number and feed.get("id") and await blocking(
                established_offset, tmdb.store, feed["id"], media["id"], selected, season, number - episode))
            matches[identifier] = {"season": selected, "episode": number, "id": rows[number]["id"],
                                   "source": [season, episode], "keep": bool(keep), "review": False}
        elif llm and title and not options and len(titles) <= 120 and titles:
            source_numbers[identifier] = [season, episode]
            candidates.append({"id": identifier, "path": item["source"], "season_number": selected,
                               "missing_fields": ["episode_number"]})
    # Model-only translations are proposals. Only an exact, unique catalog match can bypass review.
    if candidates:
        context = {**naming, "season_number": selected, "media": {**media, "episode_titles": {
            str(n): [label[:120] for label in labels if label] for n, labels in titles.items()}}}
        for start in range(0, len(candidates), BATCH_SIZE):
            batch = candidates[start:start + BATCH_SIZE]
            suggestions = await llm.suggest(context, batch)
            for item in batch:
                identifier = item["id"]
                value = suggestions.get(identifier, {})
                number = value.get("episode_number")
                if number in titles:
                    matches[identifier] = {"season": selected, "episode": number, "id": rows[number]["id"],
                                           "source": source_numbers[identifier], "keep": False, "review": True,
                                           "reason": value.get("reason", "")}
    return build_plan({**naming, "episode_matches": matches})
