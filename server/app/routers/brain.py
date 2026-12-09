"""GBrain web API for the IvyeaOps knowledge base UI."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import StreamingResponse

from app.routers._sse import encode as sse_encode
from app.core.security import require_user, require_user_info
from app.services import brain_chat_service as bc
from app.services.brain_front import (
    SearchBody,
    FileWriteBody,
    PageBody,
    ChatSessionCreateBody,
    ChatSessionUpdateBody,
    ChatMessageBody,
    ChatStreamBody,
    IngestTextBody,
    IngestUrlBody,
    _handle,
    chat_stream_events,
)

from app.services import brain_front as _svc

router = APIRouter(dependencies=[Depends(require_user)])


@router.get("/overview")
def overview() -> dict[str, Any]:
    # `ready` 是给前端留的兼容字段（Brain.tsx 会读 ready.hint / db_ready）。
    # 知识库已经全在 IvyeaAgent 里，没有需要自愈的本地库了，所以这里只如实报告
    # agent 在不在线，不再做任何初始化动作。
    return _svc.overview()


@router.get("/stats")
def stats() -> dict[str, Any]:
    return _svc.stats()


@router.get("/doctor")
def doctor() -> dict[str, Any]:
    return _svc.doctor()


@router.post("/search")
def search(body: SearchBody) -> dict[str, Any]:
    return _svc.search(body=body)


@router.get("/page/{slug:path}")
def get_page(slug: str) -> dict[str, Any]:
    return _svc.get_page(slug=slug)


@router.post("/page")
def get_page_post(body: PageBody) -> dict[str, Any]:
    return _svc.get_page_post(body=body)


@router.get("/files")
def list_files() -> dict[str, Any]:
    return _svc.list_files()


@router.get("/file")
def read_file(path: str = Query(..., min_length=1, max_length=240)) -> dict[str, Any]:
    # A card id (e.g. "policies.account_health_ca") has no path separator; a
    # legacy GBrain file always does. Route card ids to the governed KB.
    return _svc.read_file(path=path)


@router.put("/file")
def write_file(body: FileWriteBody, user: str = Depends(require_user)) -> dict[str, Any]:
    return _svc.write_file(body=body, user=user)


@router.delete("/file")
def delete_file(path: str = Query(..., min_length=1, max_length=240), user: str = Depends(require_user)) -> dict[str, Any]:
    return _svc.delete_file(path=path, user=user)


@router.post("/import")
def import_brain() -> dict[str, Any]:
    """重建检索索引。前门是 IvyeaAgent 的 retrieval sync。"""
    return _svc.import_brain()


@router.get("/git/status")
def git_status() -> dict[str, str]:
    # GBrain 把知识库存成一个 git 仓，这个端点是给它的"未提交改动"提示用的。
    # IvyeaAgent 的知识库有自己的版本与变更台账（/v1/knowledge/versions、
    # /v1/knowledge/changes），不走 git —— 所以摘除之后这里恒为干净。
    # 知识库不再是一个 git 仓：IvyeaAgent 有自己的版本与变更台账
    # （/v1/knowledge/versions、/v1/knowledge/changes）。恒为干净。
    return {"dirty": "", "status": ""}


@router.post("/upload")
async def upload_knowledge(
    file: UploadFile = File(...),
    category: str = Form("inbox"),
    title: str | None = Form(None),
    import_after_save: bool = Form(True),
) -> dict[str, Any]:
    data = await file.read(bc.MAX_UPLOAD_BYTES + 1)
    return _svc.upload_knowledge(file.filename, data, category, title, import_after_save)


@router.get("/uploads")
def uploads(limit: int = Query(50, ge=1, le=100)) -> dict[str, Any]:
    return _handle(bc.list_uploads, limit)


@router.post("/ingest/text")
async def ingest_text(body: IngestTextBody) -> dict[str, Any]:
    return await _svc.ingest_text(body=body)


@router.post("/ingest/url")
async def ingest_url(body: IngestUrlBody) -> dict[str, Any]:
    """Fetch URL, extract content via AI into clean Markdown, then ingest."""
    return await _svc.ingest_url(body=body)


@router.post("/chat/migrate-to-agent")
def chat_migrate_to_agent() -> dict[str, Any]:
    """One-time, idempotent migration of legacy brain_chat transcripts into the
    agent's native session store so the dock and workbench share one history.
    Safe to call repeatedly — already-migrated sessions are skipped via a marker."""
    return _svc.chat_migrate_to_agent()


@router.get("/chat/status")
def chat_status() -> dict[str, Any]:
    return _handle(bc.chat_model_status)


@router.get("/chat/sessions")
def chat_sessions(include_archived: bool = False) -> dict[str, Any]:
    return _handle(bc.list_sessions, include_archived)


@router.post("/chat/sessions")
def chat_session_create(body: ChatSessionCreateBody) -> dict[str, Any]:
    return _handle(bc.create_session, body.title, body.mode)


@router.get("/chat/sessions/{session_id}")
def chat_session_get(session_id: str) -> dict[str, Any]:
    return _handle(bc.get_session, session_id)


@router.patch("/chat/sessions/{session_id}")
def chat_session_update(session_id: str, body: ChatSessionUpdateBody) -> dict[str, Any]:
    return _handle(bc.update_session, session_id, body.title, body.archived)


@router.post("/chat/sessions/{session_id}/messages")
def chat_message_send(session_id: str, body: ChatMessageBody,
                      info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    return _svc.chat_message_send(session_id=session_id, body=body, info=info)


@router.post("/chat/sessions/{session_id}/messages/stream")
async def chat_message_stream(session_id: str, body: ChatStreamBody,
                              info: dict[str, Any] = Depends(require_user_info)):
    """Stream an answer token-by-token over SSE（事件见 brain_front.chat_stream_events）。"""
    events = chat_stream_events(session_id, body.content, regenerate=body.regenerate,
                                category=body.category, principal=str(info.get("id") or ""))
    return StreamingResponse(
        sse_encode(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.delete("/chat/messages/{message_id}")
def chat_message_delete(message_id: str) -> dict[str, Any]:
    return _handle(bc.delete_message, message_id)
