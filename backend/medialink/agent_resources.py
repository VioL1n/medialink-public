"""Local link handling and deterministic ranking for the homepage assistant."""
import html
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

from .core import Problem, resource_key
from .naming import NUMBER, QUALITY_RE, RESOLUTIONS, chinese_number, episode_info, normalize_resolution, season_numbers
from .search_jobs import title_matches
from .tmdb import normalize_title

_SHARE = r"(?:www\.)?(?:115(?:cdn)?|anxia)\.com/s/[a-z0-9]+/?"
_URL = re.compile(
    rf"(?:https?://)?{_SHARE}(?=[,;，。；、）】（【\s]|提取码|密码|口令|访问码|接收码|$)|"
    r"""(?:magnet:\??|[a-z][a-z0-9+.-]{1,15}://|(?:www\.)?(?:115(?:cdn)?|anxia)\.com/s/)[^\s<>"'，。；、）】（【]*""", re.I)
_SEPARATOR = r"""[\s是为:：=\[【(（「“'"\x60]*"""
_PASSWORD = re.compile(
    r"(?:提取码|访问码|提取密码|密码|口令|接收码|(?<![a-z])(?:pass(?:word)?|pwd)\b|"
    r"(?<![a-z])code(?=\s*[:：=]))" + _SEPARATOR + r"([a-z0-9_-]+)[\]】)）」”\"\x60]?", re.I)
_SECRET = re.compile(r"(?<![a-z])(?:token|api[_ -]?key)\b" + _SEPARATOR + r"[a-z0-9_.-]+", re.I)
# A share code can appear on its own line before the user's instructions.
_BARE_CODE = re.compile(
    r"(?:https?://)?" + _SHARE + r"""[\s,;，；、:：\[【(（「“'"\x60]+(?!\d{4}年)([a-z0-9]{4})(?![a-z0-9]|\s*[:：=])[\]】)）」”\x60]?""", re.I)
_IDENTIFIER = re.compile(r"(?:\b(?:share|urn:btih|btih):|/s/)[a-z0-9]+|(?<![a-z0-9])(?:[0-9a-f]{32,64}|[a-z2-7]{32})(?![a-z0-9])", re.I)
_ZH = re.compile(r"(?:中[英日韩双]|[简繁]体?(?:中文|中|英|日|繁|体|字)|中文(?:字|内[封嵌])|中字|双语字幕|(?<![a-z])(?:chs|cht|zh(?:-hans|-hant|-cn|-tw)?|chi|zho)(?![a-z]))", re.I)
_NO_ZH = re.compile(r"无(?:字幕|中字|中文字幕)|生肉|英字only|(?<![a-z])raws?(?![a-z])", re.I)
_CAM = re.compile(r"枪版|偷拍|抢先版|预告|广告|样片|花絮|(?<![a-z0-9])(?:hd)?(?:cam(?:rip)?|ts|tc|telesync|telecine|trailers?|sample|teaser)(?![a-z0-9])", re.I)
_PACK = re.compile(r"合集|全集|全[\d一二三四五六七八九十]+[季集话部]|打包|系列套装|complete|collection|box[ .-]?set|(?:s|e|第|\[)\d{1,4}\s*[-~至到]\s*[se]?\d{1,4}(?![a-z0-9])", re.I)
_SEASONS = re.compile(rf"(?:\bS|第)({NUMBER})\s*[-~至到]\s*[s第]?({NUMBER})(?:季|(?![a-z0-9]))|全({NUMBER})季", re.I)
_FORMATS = {
    "remux": re.compile(r"remux|无损封装", re.I),
    "bluray": re.compile(r"blu[ ._-]?ray|bd(?:rip|mv|remux)|蓝光|原盘|remux", re.I),
    "web": re.compile(r"(?<![a-z])web(?:[ ._-]?(?:dl|rip))?(?![a-z])", re.I),
    "hdr": re.compile(r"hdr|dolby[ ._-]?vision|杜比视界|(?<![a-z])dv(?![a-z])", re.I),
}


def extract_code(text):
    match = _PASSWORD.search(_URL.sub(" ", text)) or _BARE_CODE.search(text)
    return match[1] if match else ""


def clean(text, limit=220):
    text = html.unescape(str(text or ""))
    text = _BARE_CODE.sub(" ", text)
    text = _URL.sub(" ", text)
    text = _IDENTIFIER.sub(" ", _SECRET.sub(" ", _PASSWORD.sub(" ", text)))
    text = re.sub(r"[\[(（【]\s*[\])）】]", " ", text)
    return " ".join(text.split()).strip(" ,，。；、：:")[:limit]


def direct(text):
    text = html.unescape(text)
    urls = _URL.findall(text)
    if not urls:
        return None
    if len(urls) != 1:
        raise Problem("一次请只提供一个磁力链接或 115 分享", 422)
    link = urls[0].rstrip(".,;)]}")
    if "://" not in link and not link.lower().startswith("magnet:"):
        link = "https://" + link
    try:
        parts = urlsplit(link)
        if len(link) > 8192 or parts.scheme not in {"http", "https", "magnet"} or parts.username is not None:
            raise ValueError
        key = resource_key(link)
    except (Problem, ValueError):
        raise Problem("仅支持有效的磁力链接和 115 分享", 422) from None
    kind = key.split(":")[0]
    query = parse_qs(parts.query)
    password = ""
    if kind == "share":
        password = next((query[key][0] for key in ("password", "pwd", "code") if key in query), extract_code(text))
        if len(password) > 32:
            raise Problem("分享提取码过长，请核对", 422)
    title = clean(query.get("dn", [""])[0]) if kind == "magnet" else ""
    title = title or clean(text) or ("磁力链接" if kind == "magnet" else "115 分享")
    return {"key": key, "link": link, "kind": kind, "title": title, "password": password, "sources": [],
            "resolution": quality(title)}


def quality(title, fallback=None):
    match = QUALITY_RE.search(title)
    value = normalize_resolution(match[1] if match else fallback)
    return value if value in RESOLUTIONS else None


def chinese(title):
    if _NO_ZH.search(title):
        return "无中文字幕"
    return "标有中文字幕" if _ZH.search(title) else "中文字幕未核实"


def size_gb(value):
    if isinstance(value, (int, float)):
        return value / 1024**3
    match = re.fullmatch(r"\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*([kmgt](?:i?b)?|b)\s*", value or "", re.I)
    if match:
        return float(match[1].replace(",", "")) * 1024 ** ("bkmgt".index(match[2][0].lower()) - 3)
    return None


def strict_fields(filters):
    return set(filters["strict"]) if filters.get("strict") is not None else {"max_gb"}


def sequel(text, names):
    for name in names:
        if not name:
            continue
        pattern = r"[\W_]*".join(re.escape(t) for t in re.findall(r"\w+", name))
        sequel_number = r"[\W_]*(?:(?:part|第)[ ._-]*)?(?:[2-9]|1[0-9]|[二三四五六七八九十]|ii|iii|iv|two|three)(?![\da-z季集])"
        if pattern and re.search(pattern + sequel_number, text, re.I):
            return True
    return False


def mismatches(filters, resource, resolution, has_chinese, gb, path=""):
    """Only hard conditions veto a result. Soft preferences contribute to its score."""
    wrong = set()
    if filters.get("kind") and filters["kind"] != resource["kind"]:
        wrong.add("kind")
    if filters.get("source") and not any(s.get("provider") == filters["source"] for s in resource.get("sources", [])):
        wrong.add("source")
    if filters.get("quality") and normalize_resolution(filters["quality"]) != resolution:
        wrong.add("quality")
    fmt = filters.get("format")
    # A WEB-DL in a mixed collection is not a Blu-ray just because of the release title.
    label = resource["title"] if not path or resource.get("sources") else ""
    evidence = path + " " + label
    if path and fmt != "hdr":
        evidence = next((part for part in reversed(path.split("/"))
                         if _FORMATS["web"].search(part) or _FORMATS["bluray"].search(part)), label)
    if fmt and (fmt not in _FORMATS or not _FORMATS[fmt].search(evidence)):
        wrong.add("format")
    if filters.get("chinese") and not has_chinese:
        wrong.add("chinese")
    if filters.get("max_gb") is not None and (gb is None or gb > filters["max_gb"]):
        wrong.add("max_gb")
    return wrong


def rank(resources, media, criteria):
    filters = criteria.get("filters") or {}
    strict = strict_fields(filters)
    media = media or {}
    names = [media.get(k) for k in ("title", "chinese_title", "original_title", "english_title")]
    names = [name for name in names if name] or [criteria.get("title")]
    year = media.get("year") or criteria.get("year")
    tv = media.get("type", criteria.get("media_type")) in ("tv", "anime")
    season, episodes = criteria.get("season"), criteria.get("episodes") or []
    ranked = []
    for hit in resources:
        title = clean(hit.get("title"))
        text = unicodedata.normalize("NFKC", title)
        if not title or _CAM.search(text):
            continue
        matched = title_matches(text, names) or any(
            name and normalize_title(name) == normalize_title(text) for name in names)
        if any(names) and not matched:
            continue
        years = {int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", text) if y not in names}
        if not tv and ((year and years and year not in years) or sequel(text, names)):
            continue
        seasons = season_numbers(text) if tv else set()
        ranges = list(_SEASONS.finditer(text)) if tv else []
        if season is not None and any(chinese_number(m[1] or "1") <= season <= chinese_number(m[2] or m[3])
                                      for m in ranges):
            seasons.add(season)
        if season is not None and seasons and season not in seasons:
            continue
        _, episode, _, merged = episode_info(text + ".mkv") if tv else (None, None, None, False)
        pack = bool(ranges or _PACK.search(text) or merged or len(seasons) > 1 or (tv and not episode))
        if episodes and episode and not pack and (len(episodes) > 1 or episode not in episodes):
            continue
        resolution = quality(text, hit.get("resolution"))
        zh = chinese(text)
        wrong = mismatches(filters, {**hit, "title": text}, resolution, zh == "标有中文字幕", size_gb(hit.get("size")))
        share = hit["kind"] == "share"
        if wrong & strict:
            continue
        tags = [fmt for fmt in ("remux", "bluray", "web", "hdr") if _FORMATS[fmt].search(text)]
        video = {"2160P": 6, "4320P": 5, "1080P": 4, "1080I": 3, "720P": 2}.get(resolution, 1 if resolution else 0)
        grade = 2 if "remux" in tags else int("bluray" in tags)
        count = str(hit.get("seeders") or "").replace(",", "")
        seeders = int(count) if count.isdecimal() and len(count) <= 10 else 0
        identity = (season in seasons if season is not None else bool(seasons)) if tv else year in years
        exact = bool(media and matched and identity)
        reason = ["片名和季数相符" if tv else "片名和年份相符"] if exact else ["版本需核对"]
        if pack:
            reason.append("合集需核对文件")
        if resolution:
            reason.append("4K" if resolution == "2160P" else resolution)
        if grade:
            reason.append("REMUX" if grade == 2 else "蓝光")
        if zh == "标有中文字幕":
            reason.append(zh)
        if share:
            reason.append("115 分享")
        elif seeders:
            reason.append(f"{seeders} 做种")
        if wrong:
            labels = {"quality": "画质", "kind": "类型", "source": "来源", "format": "格式", "chinese": "字幕", "max_gb": "大小"}
            reason.append("未满足偏好 " + "、".join(labels[k] for k in sorted(wrong)))
        priority = (exact, -len(wrong), video, grade, zh == "标有中文字幕", share, seeders)
        ranked.append((priority, {**hit, "title": title, "reason": " · ".join(reason), "zh": zh,
                                  "resolution": resolution, "pack": pack, "safe": exact and not pack}))
    return [item for _, item in sorted(ranked, key=lambda pair: pair[0], reverse=True)]
