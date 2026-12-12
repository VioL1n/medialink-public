"""Session-bound web assistant. Only the confirm route can enqueue an ingest."""
import asyncio
import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Literal

from fastapi import Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .agent_dialog import Dialog
from .agent_preview import AgentPreview
from .agent_resources import clean
from .core import Problem, target_path
from .naming import NamingFileCorrection

TTL = 30 * 60
EXPIRED = "对话已过期，请开始新对话"
STALE = "方案已更新或失效，请重新选择"


class TurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    session_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    text: str | None = Field(None, min_length=1, max_length=10000)
    choice_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    action: Literal["more", "versions", "media", "retry", "cancel"] | None = None

    @model_validator(mode="after")
    def one_input(self):
        if sum(bool(v) for v in (self.text, self.choice_id, self.action)) != 1 or not (self.text or self.session_id):
            raise ValueError("需要一条消息或当前对话中的一个操作")
        return self


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=1)


class DraftEdit(Revision):
    target: str | None = Field(None, min_length=1, max_length=2000)
    files: list[NamingFileCorrection] = Field(default_factory=list, max_length=20000)


def owner(token):
    return hashlib.sha256(token.encode()).hexdigest()


def cookie(request):
    return request.cookies.get("medialink_session", "")


@dataclass
class Session:
    owner: str
    dialog: Dialog
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    turn: str = ""
    events: list = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    job: asyncio.Task | None = None
    expiry: asyncio.TimerHandle | None = None
    editing: asyncio.Lock = field(default_factory=asyncio.Lock)

    def emit(self, kind, **values):
        self.events.append((kind, values))
        self.changed.set()

    def check_idle(self):
        if self.editing.locked() or (self.job and not self.job.done()):
            raise Problem("请等待当前操作完成，或清空对话", 409)


class Agent:
    def __init__(self, store, llm, tmdb, openlist, previews, search, submit):
        self.store, self.llm, self.tmdb, self.openlist = store, llm, tmdb, openlist
        self.previews, self.preview = previews, AgentPreview(previews)
        self.search, self.submit = search, submit
        self.sessions = {}
        self.jobs = set()

    def forget(self, session):
        if self.sessions.pop(session.id, None) is None:
            return
        if session.expiry:
            session.expiry.cancel()
        if session.job and not session.job.done():
            session.job.cancel()
        session.changed.set()
        session.dialog.discard()

    def reset(self, token=None):
        for session in list(self.sessions.values()):
            if token is None or session.owner == owner(token):
                self.forget(session)

    async def close(self):
        self.reset()
        await asyncio.gather(*self.jobs, return_exceptions=True)

    def touch(self, session):
        if session.expiry:
            session.expiry.cancel()
        session.expiry = asyncio.get_running_loop().call_later(TTL, self.forget, session)

    def enabled(self):
        if not self.store.settings()["llm_agent_enabled"]:
            raise Problem("请先在设置的「大模型服务」中启用首页入库助手", 409)

    def lookup(self, request, identifier, field="id"):
        who = owner(cookie(request))
        for session in self.sessions.values():
            if session.owner != who:
                continue
            value = session.dialog.draft_id if field == "draft" else getattr(session, field)
            if value and value == identifier:
                return session
        if field == "draft":
            raise Problem(STALE, 409)
        raise Problem(EXPIRED, 404)

    async def run(self, session, data):
        def progress(message):
            session.emit("progress", message=message)

        dialog = session.dialog
        previous = dialog.draft_id, dialog.revision, dialog.visible, dialog.selected

        def failure(message):
            # A failed model request should leave the last usable selection on screen.
            unchanged = (previous[:2] == (dialog.draft_id, dialog.revision)
                         and previous[2] is dialog.visible and previous[3] is dialog.selected)
            session.emit("failure", message=message, keep_previous=unchanged)

        try:
            async with asyncio.timeout(360):
                result = await dialog.respond(data, progress)
            session.emit("result", **result)
        except Problem as exc:
            failure(clean(exc.message, 350))
        except TimeoutError:
            failure("等待超时，请重试或换一个资源。")
        except Exception:
            # Provider exceptions and validation errors can include the raw request.
            failure("助手暂时无法完成这次请求，请重试或使用资源搜索。")
        finally:
            session.emit("done")
            if session.id in self.sessions:
                self.touch(session)
            else:
                session.dialog.discard()

    async def stream(self, request, session, turn_id):
        index = 0
        while not await request.is_disconnected():
            if not self.store.session_valid(cookie(request)):
                yield 'event: auth_required\ndata: {}\n\n'
                return
            if self.sessions.get(session.id) is not session or turn_id != session.turn:
                yield 'event: failure\ndata: {"message":"对话已更新或过期，请重新开始"}\n\nevent: done\ndata: {}\n\n'
                return
            session.changed.clear()
            # Each yield can outlive a new turn, logout or session deletion.
            if index < len(session.events):
                kind, data = session.events[index]
                index += 1
                yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if kind == "done":
                    return
                continue
            try:
                await asyncio.wait_for(session.changed.wait(), 2)
            except TimeoutError:
                yield ": heartbeat\n\n"

    def guard(self, request, session, revision):
        if not self.store.session_valid(cookie(request)):
            raise Problem("登录已失效，请重新登录", 401)
        if self.sessions.get(session.id) is not session or session.dialog.revision != revision:
            raise Problem(STALE, 409)
        self.enabled()

    async def directory(self, path):
        path = target_path(path, self.store.settings()["media_root"])
        entry = await self.openlist.get(path)
        if not entry or not entry.get("is_dir"):
            raise Problem("请选择现有的媒体分类目录", 422)
        return path

    def register(self, app):
        @app.post("/api/v1/agent/check")
        async def check_agent():
            return await self.llm.check_agent()

        @app.post("/api/v1/agent/turns")
        async def start(data: TurnRequest, request: Request):
            self.enabled()
            if data.session_id:
                session = self.lookup(request, data.session_id)
                session.check_idle()
            else:
                if len(self.sessions) >= 100:
                    raise Problem("对话过多，请稍后重试", 429)
                session = Session(owner(cookie(request)), Dialog(self))
                self.sessions[session.id] = session
            self.touch(session)
            session.turn = uuid.uuid4().hex
            session.events = []
            session.job = asyncio.create_task(self.run(session, data))
            self.jobs.add(session.job)
            session.job.add_done_callback(self.jobs.discard)
            return {"id": session.turn, "session_id": session.id}

        @app.get("/api/v1/agent/turns/{identifier}/events")
        async def events(identifier: str, request: Request):
            session = self.lookup(request, identifier, "turn")
            return StreamingResponse(self.stream(request, session, identifier), media_type="text/event-stream",
                                     headers={"X-Accel-Buffering": "no"})

        @app.delete("/api/v1/agent/sessions/{identifier}", status_code=204)
        async def clear(identifier: str, request: Request):
            self.forget(self.lookup(request, identifier))

        @app.patch("/api/v1/agent/drafts/{identifier}")
        async def edit(identifier: str, data: DraftEdit, request: Request):
            session = self.lookup(request, identifier, "draft")
            session.check_idle()
            async with session.editing:
                self.guard(request, session, data.revision)
                dialog = session.dialog
                if not data.target and not data.files:
                    raise Problem("请先选择目录或修改文件", 422)
                target = await self.directory(data.target) if data.target else dialog.target
                self.guard(request, session, data.revision)
                if data.files:
                    files = [item.model_dump(exclude_unset=True) for item in data.files]
                    dialog.prepared = await self.preview.correct(dialog.prepared, files, dialog.criteria)
                self.guard(request, session, data.revision)
                dialog.target = target
                dialog.revision += 1
                self.touch(session)
                return dialog.card()

        @app.post("/api/v1/agent/drafts/{identifier}/confirm")
        async def confirm(identifier: str, data: Revision, request: Request):
            session = self.lookup(request, identifier, "draft")
            session.check_idle()
            async with session.editing:
                def current():
                    self.guard(request, session, data.revision)

                current()
                dialog = session.dialog
                if dialog.prepared["naming"]["errors"]:
                    raise Problem("请先修正文件或命名方案", 409)
                if not dialog.target:
                    raise Problem("请选择保存目录", 422)
                target = await self.directory(dialog.target)
                current()
                task = await self.submit({**dialog.prepared["payload"], "target": target}, current)
                dialog.last_task = task["id"]
                dialog.submitted()
                self.touch(session)
                self.store.configure({dialog.target_key(): target})
                return task
