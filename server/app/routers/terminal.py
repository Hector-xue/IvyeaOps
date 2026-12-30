"""Terminal API — bash 历史、上传文件、实时多终端会话（含 WebSocket）。HTTP 一层，业务在 app.services.terminal_service。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from fastapi import APIRouter, Depends, Query, UploadFile, File, WebSocket, WebSocketDisconnect
from app.routers.module_socket import ModuleSocket
from app.core.security import require_user
from app.services import terminal_live_service as live_svc
from app.services.terminal_live_manager import manager as live_manager
from app.services.terminal_service import (
    logger,
    _legacy_ttyd_status,
    _legacy_ttyd_action,
    TerminalCreateBody,
    TerminalPatchBody,
)
from app.services import terminal_service as _svc

router = APIRouter()


# 「会话内容快照」的读写端点（/capture、/sessions、/search）已于 2026-08-17 移除。
# 终端会话的留存归「外部智能体」板块管，这里再存一份 tmux 面板截图既重复又没人看。
# **已经存下来的数据没有删** —— 只是不再产生新的，也不再有界面读它。

@router.get("/bash-history")
async def get_bash_history(lines: int = Query(100, ge=1, le=2000)):
    """Read recent bash history."""
    return await _svc.get_bash_history(lines=lines)


@router.post("/upload-image", include_in_schema=False)
@router.post("/upload-file")
def upload_file(file: UploadFile = File(...)):
    """保留原图片入口。返回服务器路径，不向 shell 写入任何内容。"""
    return _svc.save_upload_file(file.filename, file.file, file.size)


@router.get("/live/sessions")
def list_live_sessions(
    user: str = Depends(require_user),
    archived: bool = Query(False),
):
    return _svc.list_live_sessions(user=user, archived=archived)


@router.post("/live/sessions")
async def create_live_session(body: TerminalCreateBody, user: str = Depends(require_user)):
    return await _svc.create_live_session(body=body, user=user)


@router.get("/live/sessions/{session_id}")
def get_live_session(session_id: str, _user: str = Depends(require_user)):
    return live_svc.owned_session(session_id, _user)


@router.patch("/live/sessions/{session_id}")
def patch_live_session(session_id: str, body: TerminalPatchBody, _user: str = Depends(require_user)):
    live_svc.owned_session(session_id, _user)
    return live_svc.update_session(
        session_id,
        title=body.title,
        archived=body.archived,
        workdir=body.workdir,
    )


@router.delete("/live/sessions/{session_id}")
async def delete_live_session(session_id: str, _user: str = Depends(require_user)):
    live_svc.owned_session(session_id, _user)
    return await _svc.delete_live_session(session_id=session_id)


@router.post("/live/sessions/{session_id}/close")
async def close_live_session(session_id: str, _user: str = Depends(require_user)):
    live_svc.owned_session(session_id, _user)
    return await _svc.close_live_session(session_id=session_id)


@router.get("/live/sessions/{session_id}/history")
def get_live_history(
    session_id: str,
    _user: str = Depends(require_user),
    after_seq: int = Query(0, ge=0),
    before_seq: int | None = Query(None, ge=1),
    limit: int = Query(500, ge=1, le=5000),
):
    live_svc.owned_session(session_id, _user)
    return {
        "items": live_svc.list_history(session_id, after_seq=after_seq, before_seq=before_seq, limit=limit),
        "total": live_svc.count_history(session_id),
    }


# ─── Live session snapshots ─────────────────────────────────────────────────
# Periodic full-pane captures of each live terminal — covers TUI / AI CLI
# output the event log skips. Cascades on session delete.

@router.get("/live/legacy-ttyd")
def legacy_ttyd_status(_user: str = Depends(require_user)):
    return _legacy_ttyd_status()


@router.post("/live/legacy-ttyd/start")
def legacy_ttyd_start(_user: str = Depends(require_user)):
    return _legacy_ttyd_action("start")


@router.post("/live/legacy-ttyd/stop")
def legacy_ttyd_stop(_user: str = Depends(require_user)):
    return _legacy_ttyd_action("stop")


@router.get("/live/stats")
def live_stats(_user: str = Depends(require_user)):
    return live_manager.stats()


@router.websocket("/live/{session_id}/ws")
async def terminal_live_ws(websocket: WebSocket, session_id: str) -> None:
    channel = ModuleSocket(websocket, "terminal")
    user = await channel.identity()
    if not user:
        await websocket.close(code=4401)
        return
    try:
        sess = live_svc.owned_session(session_id, user)
    except live_svc.TerminalSessionError:
        await websocket.close(code=4404)
        return
    await websocket.accept()
    if not live_manager.is_live(session_id):
        try:
            await live_manager.start(session_id, shell=sess["shell"], workdir=sess.get("workdir"))
        except Exception as e:
            await channel.send_json({"type": "error", "detail": str(e)})
            await websocket.close(code=4500)
            return
    queue = live_manager.subscribe(session_id)
    send_task: asyncio.Task | None = None

    async def pump_to_client() -> None:
        try:
            while True:
                item = await queue.get()
                await channel.send_json(item)
                if item.get("type") == "exit":
                    break
        except (WebSocketDisconnect, RuntimeError):
            return

    send_task = asyncio.create_task(pump_to_client(), name=f"terminal-live-ws-{session_id[:6]}")
    try:
        while True:
            msg = await channel.receive_text()
            try:
                payload = json.loads(msg)
            except json.JSONDecodeError:
                payload = {"type": "input", "data": msg}
            t = payload.get("type")
            if t == "input":
                data = payload.get("data") or ""
                if data:
                    try:
                        await live_manager.write(session_id, data)
                    except RuntimeError as e:
                        await channel.send_json({"type": "error", "detail": str(e)})
            elif t == "resize":
                cols = int(payload.get("cols") or 80)
                rows = int(payload.get("rows") or 24)
                await live_manager.resize(session_id, cols, rows)
            elif t == "ping":
                await channel.send_json({"type": "pong", "t": datetime.now().timestamp()})
            else:
                await channel.send_json({"type": "error", "detail": f"未知消息类型: {t}"})
    except WebSocketDisconnect:
        logger.debug("msg = await websocket.receive_text 失败（旁路，已忽略）", exc_info=True)
    finally:
        live_manager.unsubscribe(session_id, queue)
        if send_task and not send_task.done():
            send_task.cancel()
