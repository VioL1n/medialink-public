"""Keep generated files outside OpenList's destructive sync, publish beside verified STRMs."""
import asyncio
import hashlib
import os
import re
import sqlite3
import tempfile
from pathlib import Path, PurePosixPath

from .core import Problem, blocking, target_path
from .naming import library_folder


def publish(path, data):
    """Publish complete bytes only, without replacing any concurrent writer's file."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), 0o644)
            os.link(temp, path)
            return True
        except FileExistsError:
            return False
        finally:
            temp.unlink(missing_ok=True)


def regular(path):
    return not path.is_symlink() and path.is_file() and path.stat().st_size > 0


def existing_image(path):
    return next((p for ext in (".jpg", ".png", ".jpeg") if (p := path.with_suffix(ext)).exists()), None)


class Sidecars:
    def __init__(self, store, settings):
        self.store = store
        self.root = Path(target_path(settings["strm_local"], "/")).resolve()
        self.cache = store.path.parent / "local-metadata"
        self.settings = settings

    def checked(self, relative):
        path = PurePosixPath(relative)
        if not path.parts or path.is_absolute() or ".." in path.parts or "\\" in str(path):
            raise ValueError("invalid relative path")
        current = self.root
        for part in path.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError("symbolic link in library path")
        return current

    def stream(self, task, item):
        naming = task["payload"]["naming"]
        folder = library_folder(naming["media"])
        video = PurePosixPath(item["destination"])
        expected = PurePosixPath(folder)
        if naming["media"]["type"] == "tv":
            expected /= f"Season {item['season_number']:02d}"
        if (video.parent != expected or video.name != PurePosixPath(item["target"]).name
                or str(video) not in task["payload"]["videos"]):
            raise ValueError("inconsistent library layout")
        target = target_path(task["target"], self.settings["media_root"])
        relative = PurePosixPath(target).relative_to(self.settings["mount_root"]) / video
        path = self.checked(relative)
        for candidate in (path.with_suffix(".strm"), Path(str(path) + ".strm")):
            if regular(candidate):
                return candidate
        raise FileNotFoundError("missing stream")

    def share(self, path, streams):
        """Attach other episodes only to assets already managed by MediaLink."""
        if not streams:
            return
        root, relative = str(self.root), str(path.relative_to(self.root))
        with self.store.connect() as db:
            db.executemany("""INSERT OR IGNORE INTO local_assets
                              SELECT root,path,?,digest FROM local_assets WHERE root=? AND path=? LIMIT 1""",
                           ((str(stream.relative_to(self.root)), root, relative) for stream in streams))

    def save(self, stream, path, data):
        relative, anchor = str(path.relative_to(self.root)), str(stream.relative_to(self.root))
        if (not data or path.suffix not in {".nfo", ".jpg", ".png"}
                or path.parent not in {stream.parent, stream.parent.parent}
                or not regular(self.checked(anchor)) or self.checked(relative) != path):
            raise ValueError("invalid metadata target")
        if path.exists():
            if not regular(path):
                raise ValueError("metadata file is unavailable")
            self.share(path, [stream])
            return False
        digest = hashlib.sha256(data).hexdigest()
        self.cache.mkdir(mode=0o700, exist_ok=True)
        publish(self.cache / digest, data)
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO local_assets VALUES (?,?,?,?)",
                       (str(self.root), relative, anchor, digest))
        return publish(path, data)

    def restore(self):
        with self.store.connect() as db:
            records = db.execute("SELECT path,anchor,digest FROM local_assets WHERE root=?", (str(self.root),)).fetchall()
        restored = 0
        seen = set()
        for relative, anchor, digest in records:
            if relative in seen:
                continue
            try:
                path = self.checked(relative)
                if path.exists() or (path.suffix in {".jpg", ".png"} and existing_image(path)):
                    seen.add(relative)
                    continue
                stream = self.checked(anchor)
                if (path.suffix not in {".nfo", ".jpg", ".png"} or stream.suffix != ".strm"
                        or path.parent not in {stream.parent, stream.parent.parent} or not regular(stream)
                        or not re.fullmatch("[0-9a-f]{64}", digest)):
                    continue
                data = (self.cache / digest).read_bytes()
                if hashlib.sha256(data).hexdigest() == digest:
                    restored += publish(path, data)
                    seen.add(relative)
            except (OSError, ValueError):
                continue
        return restored


def restore_local(store):
    settings = store.settings()
    if not settings["local_metadata"]:
        return 0
    return Sidecars(store, settings).restore()


async def try_restore_local(store):
    """A temporary failure of the local cache must not block an Emby refresh."""
    try:
        await blocking(restore_local, store)
    except (OSError, ValueError, sqlite3.Error, Problem):
        pass


async def maintain_local(store):
    # Covers scans started independently of MediaLink, and recovery after a restart.
    while True:
        await try_restore_local(store)
        await asyncio.sleep(60)
