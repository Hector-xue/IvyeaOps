"""HTTP + WebSocket routes for the multi-agent hub.

Endpoint groups (all under /api):
  • /agents                       Agent catalog (registered + discovered).
  • /agent-sessions/*             Session CRUD, branch, compact.
  • /agent-chat/sessions/*        Send a chat message; SSE stream of agent
                                   reply.  Backed by the per-session PTY.
  • /agent-cli/{sid}/ws           Live PTY bridge (xterm.js on the front).

All HTTP routes require a logged-in session (cookie).  WebSocket auth
re-uses the same cookie verification at upgrade time.
"""
from __future__ import annotations

import asyncio
import logging
import json
import time
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    UploadFile,
    File,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.security import require_user, verify_session
from app.services import agent_registry as registry
from app.services import agent_session_service as svc
from app.services import agent_files as files_svc
from app.services import agent_hub_chat as chat_svc
from app.services import compactor
from app.services.pty_manager import manager as pty_manager


logger = logging.getLogger("ivyea.routers.agent_hub")

router = APIRouter()


# ===========================================================================
# /api/agents
# ===========================================================================
@router.get("/agents")
def list_agents(_user: str = Depends(require_user)) -> dict[str, Any]:
    """Catalog of agents with model lists and binary status."""
    return {"agents": registry.list_agents()}


@router.post("/agents/rediscover")
def rediscover_agents(_user: str = Depends(require_user)) -> dict[str, Any]:
    """Force a fresh probe.  Useful after installing a new CLI."""
    return {"agents": registry.discover_agents()}


# ===========================================================================
# /api/agent-sessions
# ===========================================================================
class CreateSessionBody(BaseModel):
    agent_id: str = Field(..., min_length=1, max_length=64)
    model: str | None = Field(None, max_length=128)
    title: str | None = Field(None, max_length=120)
    workdir: str | None = Field(None, max_length=512)


class UpdateSessionBody(BaseModel):
    title: str | None = None
    archived: bool | None = None
    model: str | None = None


class BranchBody(BaseModel):
    anchor_seq: int = Field(..., ge=1)
    title: str | None = None


@router.get("/agent-sessions")
def list_sessions(
    user: str = Depends(require_user),
    archived: bool = Query(False),
    parent_id: str | None = Query(None),
) -> dict[str, Any]:
    rows = svc.list_sessions(user_id=user, include_archived=archived)
    if parent_id is not None:
        rows = [r for r in rows if r.get("parent_id") == parent_id]
    return {"sessions": rows}


@router.post("/agent-sessions")
def create_session(body: CreateSessionBody, user: str = Depends(require_user)) -> dict[str, Any]:
    # Validate the agent against the registry.  We let unknown agents through
    # gracefully (in case the registry is mid-boot) but flag binary-missing
    # cases to keep error messages clear.
    try:
        adef = registry.get_agent_def(body.agent_id)
    except KeyError:
        raise HTTPException(status_code=400, detail="未知 agent")
    model = body.model or adef.default_model
    sess = svc.create_session(
        user_id=user,
        agent_id=body.agent_id,
        model=model,
        title=body.title,
        workdir=body.workdir,
    )
    return sess


@router.get("/agent-sessions/{sid}")
def get_session(sid: str, _user: str = Depends(require_user)) -> dict[str, Any]:
    sess = svc.get_session(sid)
    sess["children"] = svc.list_children(sid)
    sess["live"] = pty_manager.is_live(sid)
    return sess


@router.patch("/agent-sessions/{sid}")
def update_session(sid: str, body: UpdateSessionBody, _user: str = Depends(require_user)) -> dict[str, Any]:
    return svc.update_session(
        sid,
        title=body.title,
        archived=body.archived,
        model=body.model,
    )


@router.delete("/agent-sessions/{sid}")
def delete_session(sid: str, _user: str = Depends(require_user)) -> dict[str, Any]:
    try:
        svc.delete_session(sid)
    except svc.AgentSessionError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"ok": True}


class SessionToolsBody(BaseModel):
    disallowed_tools: list[str] = Field(default_factory=list)


@router.put("/agent-sessions/{sid}/tools")
def set_session_tools(sid: str, body: SessionToolsBody, _user: str = Depends(require_user)) -> dict[str, Any]:
    """Set the per-session disallowed tool list (empty = all tools allowed)."""
    clean = [t.strip() for t in body.disallowed_tools if t and t.strip()]
    sess = svc.update_session(sid, meta_patch={"disallowed_tools": clean})
    return {"ok": True, "disallowed_tools": (sess.get("meta") or {}).get("disallowed_tools", [])}


_PERMISSION_MODES = {"acceptEdits", "plan", "default", "bypassPermissions"}


class PermissionModeBody(BaseModel):
    mode: str


@router.put("/agent-sessions/{sid}/permission-mode")
def set_permission_mode(sid: str, body: PermissionModeBody, _user: str = Depends(require_user)) -> dict[str, Any]:
    """Set the per-session permission mode (acceptEdits / plan / default / bypassPermissions)."""
    if body.mode not in _PERMISSION_MODES:
        raise HTTPException(status_code=400, detail="非法权限模式")
    sess = svc.update_session(sid, meta_patch={"permission_mode": body.mode})
    return {"ok": True, "permission_mode": (sess.get("meta") or {}).get("permission_mode")}


@router.get("/agent-sessions/{sid}/messages")
def list_messages(
    sid: str,
    after_seq: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=2000),
    include_cli: bool = Query(True),
    include_inherited: bool = Query(True),
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    rows = svc.list_messages(
        sid,
        after_seq=after_seq,
        limit=limit,
        include_branch_inheritance=include_inherited,
    )
    if not include_cli:
        rows = [r for r in rows if r.get("kind") != "cli_frame"]
    return {"messages": rows, "live": pty_manager.is_live(sid)}


@router.post("/agent-sessions/{sid}/branch")
def branch_session(sid: str, body: BranchBody, _user: str = Depends(require_user)) -> dict[str, Any]:
    try:
        return svc.branch_from(sid, body.anchor_seq, title=body.title)
    except svc.AgentSessionError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/agent-sessions/{sid}/compact")
def compact_session_now(sid: str, _user: str = Depends(require_user)) -> dict[str, Any]:
    try:
        return compactor.compact_session(sid)
    except compactor.CompactorError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/agent-sessions/{sid}/stop")
async def stop_session_pty(sid: str, _user: str = Depends(require_user)) -> dict[str, Any]:
    """Force-quit the PTY without archiving the session."""
    if not pty_manager.is_live(sid):
        return {"ok": True, "was_live": False}
    await pty_manager._kill(sid, reason="user_stop")
    return {"ok": True, "was_live": True}


# ===========================================================================
# /api/agent-chat/sessions/{sid}/messages — SSE stream
# ===========================================================================
class ChatBody(BaseModel):
    content: str = Field(..., min_length=1, max_length=20000)
    # If true, force PTY restart (e.g. user wants a clean slate without
    # creating a new session).  Default is to attach to the existing PTY.
    reset_pty: bool = False
    # Absolute paths of uploaded attachments. Images are sent to claude as
    # real multimodal image blocks (stream-json input); other agents get the
    # paths appended to the prompt text.
    attachments: list[str] = Field(default_factory=list)


def _sse(event: str, data: Any) -> bytes:
    """Encode an SSE event line."""
    payload = json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data
    return f"event: {event}\ndata: {payload}\n\n".encode("utf-8")


@router.post("/agent-chat/sessions/{sid}/messages")
async def chat_message(sid: str, body: ChatBody, _user: str = Depends(require_user)) -> StreamingResponse:
    events = await chat_svc.start_chat(sid, body.content, body.attachments, body.reset_pty)

    async def encode() -> Any:
        try:
            async for event, data in events:
                yield _sse(event, data)
        finally:
            await events.aclose()     # 用户断开时把内层（子进程读取）一起收掉

    return StreamingResponse(encode(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


# ===========================================================================
# /api/agent-cli/{sid}/ws — terminal bridge
# ===========================================================================
async def _ws_authenticate(websocket: WebSocket) -> str | None:
    """Verify the cookie at WS upgrade.  Returns username on success."""
    cookie = websocket.cookies.get(settings.session_cookie_name)
    if not cookie:
        return None
    return verify_session(cookie)


@router.websocket("/agent-cli/{sid}/ws")
async def cli_ws(websocket: WebSocket, sid: str) -> None:
    user = await _ws_authenticate(websocket)
    if not user:
        await websocket.close(code=4401)
        return
    # Validate session existence.
    try:
        sess = svc.get_session(sid)
    except svc.AgentSessionError:
        await websocket.close(code=4404)
        return
    await websocket.accept()

    # Lazily start the PTY if the user opened the CLI tab on a dormant
    # session.  Inject a resume prompt to wake the agent gracefully.
    if not pty_manager.is_live(sid):
        try:
            resume_prompt = None
            try:
                resume_prompt = compactor.build_resume_prompt(sid)
            except Exception:
                logger.debug("compactor.build_resume_prompt 失败（旁路，已忽略）", exc_info=True)
            await pty_manager.start(
                sid,
                agent_id=sess["agent_id"],
                model=sess.get("model"),
                workdir=sess.get("workdir"),
                resume_prompt=resume_prompt,
            )
        except Exception as e:
            # Instead of closing immediately, try once more without resume
            try:
                await pty_manager.start(
                    sid,
                    agent_id=sess["agent_id"],
                    model=sess.get("model"),
                    workdir=sess.get("workdir"),
                    resume_prompt=None,
                )
            except Exception as e2:
                await websocket.send_json({"type": "error", "detail": str(e2)})
                await websocket.close(code=4500)
                return

    queue = pty_manager.subscribe(sid)
    send_task: asyncio.Task | None = None

    async def pump_to_client() -> None:
        try:
            while True:
                item = await queue.get()
                await websocket.send_json(item)
                if item.get("type") == "exit":
                    break
        except (WebSocketDisconnect, RuntimeError):
            return

    send_task = asyncio.create_task(pump_to_client(), name=f"ws-pump-{sid[:6]}")
    try:
        while True:
            msg = await websocket.receive_text()
            try:
                payload = json.loads(msg)
            except json.JSONDecodeError:
                # Plain-text fallback: treat as raw input.
                payload = {"type": "input", "data": msg}
            t = payload.get("type")
            if t == "input":
                data = payload.get("data") or ""
                if data:
                    try:
                        await pty_manager.write(sid, data)
                    except RuntimeError as e:
                        await websocket.send_json({"type": "error", "detail": str(e)})
            elif t == "resize":
                cols = int(payload.get("cols") or 80)
                rows = int(payload.get("rows") or 24)
                await pty_manager.resize(sid, cols, rows)
            elif t == "ping":
                await websocket.send_json({"type": "pong", "t": time.time()})
            else:
                await websocket.send_json({"type": "error", "detail": f"未知消息类型: {t}"})
    except WebSocketDisconnect:
        logger.debug("msg = await websocket.receive_text 失败（旁路，已忽略）", exc_info=True)
    finally:
        pty_manager.unsubscribe(sid, queue)
        if send_task and not send_task.done():
            send_task.cancel()


# ===========================================================================
# /api/agent-files — simple file manager for session workdir（逻辑在 services/agent_files）
# ===========================================================================

@router.get("/agent-files/list")
def list_files(
    path: str = Query("/root"),
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    """List directory contents."""
    return files_svc.list_dir(path)


@router.get("/agent-files/download")
def download_file(
    path: str = Query(...),
    _user: str = Depends(require_user),
):
    """Download a single file."""
    target = files_svc.download_path(path)
    return FileResponse(str(target), filename=target.name)


@router.post("/agent-files/upload")
async def upload_file(
    dest: str = Query(""),
    file: UploadFile = File(...),
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    """Upload a file. Defaults to ~/saved-images when no dest given."""
    return files_svc.save_upload(dest, file.filename, await file.read())


@router.post("/agent-files/delete")
def delete_file(
    path: str = Query(...),
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    """Delete a file or directory (recursive)."""
    return files_svc.delete(path)


@router.post("/agent-files/mkdir")
def mkdir(
    path: str = Query(..., description="Parent directory the new folder lives in"),
    name: str = Query(..., description="Folder name (no slashes)"),
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    return files_svc.mkdir(path, name)


@router.post("/agent-files/rename")
def rename(
    path: str = Query(..., description="Existing file or directory to rename"),
    new_name: str = Query(..., description="New basename (no slashes)"),
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    return files_svc.rename(path, new_name)


@router.get("/agent-files/read")
def read_file(
    path: str = Query(...),
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    """Return a text file's content for the inline editor."""
    return files_svc.read_text(path)


class WriteFileBody(BaseModel):
    path: str = Field(..., min_length=1)
    content: str = Field(..., max_length=5_000_000)


@router.post("/agent-files/write")
def write_file(
    body: WriteFileBody,
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    """Save edited text content back to a file."""
    return files_svc.write_text(body.path, body.content)
