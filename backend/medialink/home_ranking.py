"""Choose popular local releases and a small number of clearly marked live searches."""

from math import log1p

from .home import SECTION_SIZE
from .home_resources import RESOURCE_WINDOW

# The first page stays at least three quarters indexed, even in a small library.
MAX_SEARCH = SECTION_SIZE // 4
# Regional charts supply titles easily crowded out by global English-language releases.
# Repeated languages still require separate qualifying identities.
REGIONS = {"movie": ("zh",), "tv": ("zh", "ko"), "anime": ("zh", "ja", "zh")}


def audience_score(detail, signal):
    """Relative popularity and vote confidence. A 10 from one voter cannot dominate."""
    votes = detail.get("votes") or 0
    rating = detail.get("rating") or 0
    popularity = signal.get("popularity") or detail.get("popularity") or 0
    confidence = votes / (votes + 50)
    quality = confidence * (rating - 6)
    # Log scales stop old long-running series with huge lifetime counts winning every week.
    audience = 1.5 * log1p(min(300, popularity)) + log1p(min(3000, votes)) + quality
    weekly = (21 - (signal.get("weekly_rank") or 21)) / 5
    regional = (21 - (signal.get("regional_rank") or 21)) / 6
    return audience + max(weekly, regional)


def release_score(found, detail, signal, now, *, series_age=0):
    age = max(0, now - found["time"])
    freshness = 3 * max(0, 1 - age / RESOURCE_WINDOW)
    # Treat multiple encodes as a small availability signal, not as more viewers.
    availability = bool(found["shares"]) + .25 * min(4, len(found["magnets"]) + len(found["shares"]))
    # Old procedurals accumulate votes across many seasons. Give current premieres a chance,
    # especially when the older series is missing from this week's charts.
    age_penalty = min(6, max(0, series_age - 2)) if not signal.get("weekly_rank") else 0
    return audience_score(detail, signal) + freshness + availability - age_penalty


def supplements(kind, pool, indexed):
    """Select only proven hits. Within each section use regional charts, then global hits."""
    limit = min(MAX_SEARCH, indexed // 3)
    if not limit or not pool:
        return []
    ranked = sorted(pool, key=lambda item: audience_score(item, item), reverse=True)
    selected = []
    for language in REGIONS[kind]:
        match = next((item for item in ranked if item.get("regional_rank")
                      and item["original_language"] == language), None)
        if match:
            ranked.remove(match)
            selected.append(match)
    selected.extend(ranked[:max(0, limit - len(selected))])
    return sorted(selected, key=lambda item: audience_score(item, item), reverse=True)[:limit]


def blend(indexed, extra):
    """Spread suggestions through the first 12 results; the first poster always has resources."""
    items = indexed.copy()
    for offset, item in enumerate(extra):
        items.insert(1 + 4 * offset, item)
    return items


def spotlight(indexed, extra):
    """Prefer wide film artwork. Include at most one non-indexed film, never a full slide set."""
    candidates = [card for card in indexed if card.get("backdrop")]
    featured = [card for card in candidates if card["kind"] == "movie"][:3]
    featured += [card for card in candidates if card["kind"] != "movie"][:3-len(featured)]
    if len(featured) >= 2:
        movie = next((card for card in extra if card.get("backdrop")), None)
        if movie:
            featured.insert(1, movie)
    return featured[:3]
