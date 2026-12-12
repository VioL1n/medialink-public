"""Prepare editable assistant selections from trusted inventories. No writes to 115."""
import copy
import json
from pathlib import PurePosixPath
from types import SimpleNamespace

from .agent_resources import chinese, clean, mismatches, strict_fields
from .core import Problem, blocking, resource_key
from .magnets import preview_snapshot
from .naming import (
    NamingFileCorrection,
    apply_file_corrections,
    build_plan,
    episode_info,
    file_id,
    normalize_resolution,
    quality_info,
    season_numbers,
)
from .naming_previews import request_binding
from .web_sources import byte_size


def initial_choices(snapshot, criteria):
    """Do not let the chosen TMDB season silently relabel a multi-season download."""
    wanted = criteria.get("season")
    episodes = set(criteria.get("episodes") or [])
    filters = criteria.get("filters") or {}
    strict = strict_fields(filters)
    choices = {}
    for item in snapshot["files"]:
        if not item["keep"]:
            continue
        path = item["path"]
        if wanted is not None or episodes:
            season, episode, error, merged = episode_info(path)
            if (wanted is not None and season is not None and season != wanted
                    or merged or (error and "冲突" in error)
                    or (episodes and episode not in episodes and (episode is not None or item["kind"] == "video"))):
                choices[item["id"]] = False
        if item["kind"] == "video" and "quality" in strict:
            value, _, _ = quality_info(path, None, None)
            if value and value != normalize_resolution(filters.get("quality")):
                choices[item["id"]] = False
    return choices


def subtitle_status(plan, title):
    """Associate a sidecar with its final video, never with every episode in a pack."""
    videos = {PurePosixPath(row["destination"]).with_suffix(""): row
              for row in plan if row["kind"] == "video" and row.get("destination")}
    covered = set()
    for row in plan:
        if row["kind"] != "subtitle" or not row.get("destination"):
            continue
        destination = path = PurePosixPath(row["destination"])
        while path.suffix:
            path = path.with_suffix("")
            video = videos.get(path)
            if not video:
                continue
            # A release tag like "中字" shared by the video and an English subtitle
            # is not a subtitle language. For unmatched stems use the mapped language tail.
            source = PurePosixPath(row["source"]).stem.casefold()
            stem = PurePosixPath(video["source"]).stem.casefold()
            language = source[len(stem):] if source.startswith(stem) else destination.stem[len(path.name):]
            if chinese(language) == "标有中文字幕":
                covered.add(video["id"])
            break
    flags, found = {}, 0
    for row in plan:
        if row["kind"] != "video":
            continue
        if row["id"] in covered:
            found += 1
            flags[row["id"]] = "标有中文字幕"
        else:
            flags[row["id"]] = chinese(title + " " + row["source"])
    if found and found == len(flags):
        label = "已发现独立中文字幕文件"
    elif found:
        label = f"仅 {found}/{len(flags)} 个视频有独立中文字幕，其余未核实"
    elif flags and all(value == "标有中文字幕" for value in flags.values()):
        label = "仅标题标注中文字幕，尚未核实"
    elif "无中文字幕" in flags.values():
        label = "资源标注无中文字幕"
    else:
        label = "中文字幕未核实"
    return label, bool(found and found == len(flags))


def check_plan(naming, resource, criteria, total):
    videos = [item for item in naming["plan"] if item["kind"] == "video"]
    errors = naming["errors"]
    if naming["media"]["type"] == "movie" and len(videos) > 1:
        errors.append("发现多个正片，请只勾选这部电影要保留的版本，其他影片需单独入库。")
    wanted = criteria.get("season")
    episodes = set(criteria.get("episodes") or [])
    if wanted is not None and any(item.get("season_number") != wanted for item in videos):
        errors.append(f"请只保留第 {wanted} 季的文件，或核对季号")
    if episodes and ({item.get("episode_number") for item in videos} != episodes or len(videos) != len(episodes)):
        errors.append("所选文件与指定集数不一致，请核对文件和集号，或更换资源")
    # An instruction pasted alongside a direct URL is not evidence of quality or subtitles.
    title = resource["title"] if resource.get("sources") else ""
    if wanted is not None and season_numbers(title) != {wanted}:
        seasons = [s for s in (naming["media"].get("seasons") or {}) if s != "0"]
        if seasons != [str(wanted)]:
            for video in videos:
                if (episode_info(video["source"])[0] is None
                        and "season_number" not in naming["overrides"].get(video["id"], {})):
                    # The editor must not show the user's requested season as a verified value.
                    message = "未核实资源季数，请手动填写季号或换一个有明确季号的版本"
                    video.update(season_number=None, target=None, destination=None, error=message)
                    if message not in errors:
                        errors.append(message)
    if episodes and wanted is None and len({v.get("season_number") for v in videos}) != 1:
        errors.append("指定集数来自不同季，请先明确要入库的季数")
    filters = criteria.get("filters") or {}
    flags = strict_fields(filters)
    wrong = set()
    zh, verified = subtitle_status(naming["plan"], title)
    for item in videos:
        quality, _, _ = quality_info(item["source"], naming.get("resolution"), None)
        wrong |= mismatches(filters, resource, quality or item.get("resolution"), verified, total / 1024**3, item["source"])
    if "chinese" in wrong & flags:
        errors.append("未能为每个视频核实独立中文字幕，无法确认内封字幕。请换资源或将中文字幕改为优先。")
        wrong.remove("chinese")
    labels = {"quality": "清晰度", "chinese": "中文字幕", "format": "格式", "max_gb": "大小",
              "source": "来源", "kind": "资源类型"}
    if wrong & flags:
        errors.append("文件预览不符合或无法核实必选条件（" + "、".join(labels[k] for k in sorted(wrong & flags)) + "），请更换资源或调整条件")
    return zh


class AgentPreview:
    def __init__(self, naming_previews):
        self.service = naming_previews

    async def inventory(self, resource):
        link, password = resource["link"], resource.get("password") or ""
        key = resource_key(link)
        if key.startswith("magnet:"):
            return await self.service.magnets.preview(link), {}
        entries = await self.service.p115.share_entries(link, password)
        if not entries:
            raise Problem("分享内容为空，请更换资源", 422)
        roots = {item["name"]: item["id"] for item in entries}
        if len(set(roots.values())) != len(entries) or any(not name or "/" in name for name in roots):
            raise Problem("分享目录名称重复或无效，请更换资源", 422)
        files = await self.service.p115.share_tree(link, password, entries)
        if not files or any(item["path"].split("/", 1)[0] not in roots for item in files):
            raise Problem("未取得完整分享清单，请更换资源", 422)
        return preview_snapshot(key, None, files), roots

    async def prepare(self, resource, media, criteria, progress=None):
        if media["type"] == "movie" and (criteria.get("season") is not None or criteria.get("episodes")):
            raise Problem("电影不能指定季集，请核对作品", 422)
        release = {**resource, "title": clean(resource["title"]) or media["title"]}
        async with self.service.slots:
            snapshot, roots = await self.inventory(release)
            video_count = sum(f["kind"] == "video" for f in snapshot["files"])
            if not video_count:
                raise Problem("资源中没有可入库的视频，请更换资源", 422)
            if progress:
                progress(f"正在核对 {len(snapshot['files'])} 个文件，准备规范命名方案")
            payload = {"link": release["link"], "password": release.get("password") or "",
                       "title": release["title"], "auto_naming": True,
                       "media": {"id": media["id"], "type": media["type"], "season_number": criteria.get("season")},
                       "resolution": normalize_resolution(release.get("resolution")) if release.get("sources") else None,
                       "sources": release.get("sources", [])[:20]}
            draft = await self.service.from_manifest(payload, snapshot, media, initial_choices(snapshot, criteria))
        inventory = {"roots": roots, "magnet_id": snapshot["preview_id"], "resource": release}
        try:
            if media["type"] == "movie" and video_count > 1:
                # Preserve the original collection scope through edits and worker revalidation.
                # Keeping one movie must not make other movies' subtitles its own.
                draft["naming"] = build_plan({**draft["naming"], "require_matching_sidecars": True})
            return await self.finish(draft, payload, inventory, criteria)
        except BaseException:
            self.service.delete(draft["preview_id"])
            raise

    async def correct(self, prepared, files, criteria):
        payload = prepared["payload"].copy()
        reference = payload.pop("naming_preview")
        draft = self.service.get(reference["preview_id"])
        if draft["revision"] != reference["revision"]:
            raise Problem("命名预览已更新，请重新选择资源", 409)
        inventory = prepared["_inventory"]
        naming = copy.deepcopy(inventory["naming"])
        apply_file_corrections(naming, [NamingFileCorrection.model_validate(item) for item in files])
        naming["llm"] = {"status": "superseded", "message": "已保存手动修改，请核对后确认入库"}
        draft.update(naming=build_plan(naming), status="ready", error=None)
        return await self.finish(draft, payload, inventory, criteria)

    async def finish(self, draft, payload, inventory, criteria):
        """Bind the worker's exact transfer set while retaining all editable alternatives in the session."""
        naming = draft["naming"]
        selected = {f["id"] for f in naming["plan"]}
        if inventory["roots"]:
            roots = {f["source"].split("/", 1)[0] for f in naming["plan"]}
            payload["selected_ids"] = [key for name, key in inventory["roots"].items() if name in roots]
            if len(payload["selected_ids"]) > 1000:
                raise Problem("顶层项目超过 1000 个，请选择较小的分享", 422)
            transferred = [f for f in naming["files"] if f["path"].split("/", 1)[0] in roots]
        else:
            transferred = naming["files"]
            if any(item["kind"] == "video" for item in naming["plan"]):
                choice = {"preview_id": inventory["magnet_id"], "selected_ids": sorted(selected)}
                draft["selection"] = self.service.magnets.select(resource_key(payload["link"]), SimpleNamespace(**choice))
                payload["magnet_selection"] = choice
            else:
                draft["selection"] = None
                payload.pop("magnet_selection", None)
        total = sum(f["size"] for f in transferred)
        zh = check_plan(naming, inventory["resource"], criteria, total)
        if draft["error"]:
            naming["warnings"].append(clean(draft["error"]))
            draft.update(status="ready", error=None)
        # Pin the choices before dropping unrequested share roots. Removing other versions
        # can change the relative-size rules used to detect samples.
        public = self.service.public(draft)["naming"]
        draft["naming"] = {**naming, "files": transferred,
                           "inclusions": {file_id(f["path"]): file_id(f["path"]) in selected for f in transferred}}
        draft["binding"] = request_binding(payload)
        draft["request_enc"] = await blocking(self.service.vault.seal, json.dumps(payload))
        if draft["revision"] and self.service.get(draft["preview_id"])["revision"] != draft["revision"]:
            raise Problem("命名预览已更新，请重新选择资源", 409)
        self.service.save(draft)
        payload["naming_preview"] = {"preview_id": draft["preview_id"], "revision": draft["revision"]}
        public["revision"] = draft["revision"]
        return {"payload": payload, "naming": public, "zh": zh, "size": byte_size(total),
                "_inventory": {**inventory, "naming": naming}}
