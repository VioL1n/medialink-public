"""TMDB-backed Emby NFO and artwork for verified library placements."""
import asyncio
import re
from xml.etree import ElementTree as ET

from .core import Problem, blocking
from .episode_matching import match_episodes
from .naming import build_plan, tmdb_seasons
from .sidecars import Sidecars, existing_image
from .tmdb import image_url, text

INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
IMAGE = re.compile(r"/api/v1/tmdb/images/(w500|w780|w1280)/([\w-]+\.(jpg|png))")


def nfo(kind, title, tmdb_id=None, **fields):
    if not text(title) or title == "未知片名":
        raise ValueError("missing metadata title")
    root = ET.Element(kind)

    def put(name, value, parent=root, **attributes):
        if value is not None and value != "":
            ET.SubElement(parent, name, attributes).text = INVALID_XML.sub("", str(value))

    put("title", title)
    if tmdb_id:
        put("tmdbid", tmdb_id)
        put("uniqueid", tmdb_id, type="tmdb", default="true")
    for name, value in fields.items():
        if name == "cast":
            for person in value or []:
                if person.get("name"):
                    actor = ET.SubElement(root, "actor")
                    put("name", person["name"], actor)
                    put("role", person.get("character"), actor)
        elif isinstance(value, list):
            for entry in value:
                put(name, entry)
        else:
            put(name, value)
    put("lockdata", "true")
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def title_nfo(detail):
    movie = detail["type"] == "movie"
    return nfo("movie" if movie else "tvshow", detail["title"], detail["id"],
               originaltitle=detail.get("original_title"), plot=detail.get("overview"), year=detail.get("year"),
               premiered=detail.get("premiered"), rating=detail.get("rating"), votes=detail.get("votes"),
               imdbid=detail.get("imdb_id"), runtime=detail.get("runtime"), genre=detail.get("genres"),
               country=detail.get("countries"), director=detail.get("creators") if movie else None, cast=detail.get("cast"))


def episode_nfo(row, item, show):
    return nfo("episodedetails", row["name"], row["id"], showtitle=show, season=item["season_number"],
               episode=item["episode_number"], plot=row.get("overview"), aired=row.get("air_date"),
               runtime=row.get("runtime"), rating=row.get("vote_average"), votes=row.get("vote_count"),
               director=[p.get("name") for p in row.get("crew", []) if p.get("job") == "Director"],
               cast=row.get("guest_stars", [])[:10])


async def placed_episode(tmdb, naming, item, subscription):
    """Recover the catalog number for a previously hand-numbered, already placed episode."""
    seasons = tmdb_seasons(naming["media"]) or {}
    regular = [n for n in seasons if n > 0]
    if (not subscription or not item.get("season_number") or item.get("tmdb_episode_id")
            or item["season_number"] in seasons or len(regular) != 1):
        return item
    probe = build_plan({**naming, "season_number": regular[0], "overrides": {}, "episode_matches": {}})
    result = await match_episodes(probe, tmdb, subscription=subscription)
    match = result.get("episode_matches", {}).get(item["id"])
    if (match and match["episode"] == subscription.get("episode")
            and match["source"] == [item["season_number"], item["episode_number"]]):
        return {**item, "tmdb_season": match["season"], "tmdb_episode": match["episode"],
                "tmdb_episode_id": match["id"]}
    return item


class LocalMetadata:
    def __init__(self, store, tmdb):
        self.store, self.tmdb = store, tmdb
        self.slots = asyncio.Semaphore(2)

    async def scrape(self, task):
        settings = self.store.settings()
        if not settings["local_metadata"] or task["payload"].get("pipeline") != 2:
            return {"status": "disabled", "message": "未启用本地刮削，按 Emby 媒体库设置处理"}
        files = Sidecars(self.store, settings)
        naming = task["payload"]["naming"]
        videos = [v for v in naming["plan"] if v["kind"] == "video"]
        report = {"nfo": 0, "existing": 0, "images": 0, "missing": 0, "image_errors": 0}
        images = {}
        notes = []
        written = set()

        async def save(stream, path, content):
            created = await blocking(files.save, stream, path, content)
            if path not in written:
                report["nfo" if created else "existing"] += 1
                written.add(path)

        def artwork(stream, parent, stem, url):
            source = IMAGE.fullmatch(url or "")
            if source:
                size, filename, suffix = source.groups()
                path = parent / f"{stem}.{suffix}"
                streams, _, _ = images.setdefault(path, ([], size, filename))
                streams.append(stream)

        async def download():
            for path, (streams, size, filename) in images.items():
                try:
                    if existing := await blocking(existing_image, path):
                        await blocking(files.share, existing, streams)
                        continue
                    try:
                        data, _ = await self.tmdb.image(size, filename)
                    except Problem as exc:
                        if exc.code != 502:
                            raise
                        data, _ = await self.tmdb.image("w342" if size == "w500" else "w500", filename)
                    if not data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
                        raise ValueError("invalid image")
                    report["images"] += await blocking(files.save, streams[0], path, data)
                    await blocking(files.share, path, streams[1:])
                except (Problem, OSError, ValueError):
                    report["image_errors"] += 1

        async def prepare():
            media = naming["media"]
            detail = await self.tmdb.detail(media["type"], media["id"])
            if detail.get("id") != media["id"] or detail.get("type") != media["type"]:
                raise ValueError("metadata identity mismatch")
            main = title_nfo(detail)
            seasons = {}
            for item in videos:
                try:
                    stream = await blocking(files.stream, task, item)
                    movie = media["type"] == "movie"
                    folder = stream.parent if movie else stream.parent.parent
                    path = stream.with_suffix(".nfo") if movie else folder / "tvshow.nfo"
                    if movie and (folder / "movie.nfo").is_file():
                        path = folder / "movie.nfo"
                    await save(stream, path, main)
                    artwork(stream, folder, "poster", detail.get("poster"))
                    artwork(stream, folder, "fanart", detail.get("backdrop"))
                    if movie:
                        continue
                    if len(videos) == 1:
                        item = await placed_episode(self.tmdb, naming, item, task["payload"].get("subscription"))
                    local = item["season_number"]
                    number = item.get("tmdb_season", local)
                    episode = item.get("tmdb_episode", item["episode_number"])
                    if number not in seasons:
                        seasons[number] = None
                        seasons[number] = await self.tmdb.season(media["id"], number)
                    season = seasons[number]
                    row = season["episodes"].get(episode) if season else None
                    if not row or row["id"] != item.get("tmdb_episode_id", row["id"]):
                        raise ValueError("missing or changed episode")
                    if local == number:
                        season_xml = nfo("season", season.get("name") or f"第 {local} 季", season["id"],
                                         seasonnumber=local, plot=season.get("overview"), premiered=season.get("air_date"))
                        artwork(stream, stream.parent, "poster", image_url(season.get("poster_path")))
                    else:
                        # The publisher's cour has no separate season identity on TMDB.
                        season_xml = nfo("season", f"第 {local} 季", seasonnumber=local)
                    await save(stream, stream.parent / "season.nfo", season_xml)
                    await save(stream, stream.with_suffix(".nfo"), episode_nfo(row, item, detail["title"]))
                    artwork(stream, stream.parent, stream.stem + "-thumb", image_url(row.get("still_path"), "w780"))
                except (Problem, ValueError, OSError, KeyError, TypeError) as exc:
                    report["missing"] += 1
                    if not notes:
                        notes.append(exc.message if isinstance(exc, Problem) else
                                     "本地目录或文件不可写" if isinstance(exc, OSError) else "分集资料或文件路径无法核实")

        async with self.slots:
            try:
                async with asyncio.timeout(90):
                    await blocking(files.restore)
                    await prepare()
                try:
                    async with asyncio.timeout(60):
                        await download()
                except TimeoutError:
                    notes.append("部分图片下载超时，可稍后补刮削")
            except TimeoutError:
                notes.append("刮削超时")
                report["missing"] = len(videos) - sum(
                    p.name not in {"tvshow.nfo", "season.nfo"} for p in written)
            except Exception as exc:
                # Never expose transport URLs or credentials, or re-run an already placed download.
                report["missing"] = len(videos)
                notes.append(exc.message if isinstance(exc, Problem) else "本地元数据生成失败")
        status = "ready"
        if report["missing"] or report["image_errors"] or notes:
            status = "partial" if written else "fallback"
        parts = [f"新增 {report['nfo']} 份 NFO、{report['images']} 张图片，保留 {report['existing']} 份已有 NFO"]
        if report["image_errors"]:
            parts.append(f"{report['image_errors']} 张图片未能下载")
        if report["missing"]:
            parts.append(f"{report['missing']} 个视频未完成刮削，无本地资料时由 Emby 尝试在线匹配")
        return {**report, "status": status, "message": "。".join(parts + notes)}
