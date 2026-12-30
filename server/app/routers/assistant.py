"""任务台作图：文生图、改图、附图短句柄、会话文件取用。

只做 HTTP 这一层；任务、落盘、校验都在 ``app.services.assistant_media``
（2026-12-08 解耦整改，见 docs/decisions/0062）。生图账号只有一套，见 services/image_model.py。
"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.core.security import require_user, require_user_info
from app.services import assistant_media as media

router = APIRouter()


class ImageReq(BaseModel):
    prompt: str
    expected_source: str = ""
    size: str = "1024x1024"
    n: int = 1
    # Optional source image(s) for image-to-image editing. Accepts http(s) URLs or
    # base64 data URLs (data:image/...;base64,...). When present, the model edits
    # the given image instead of generating from scratch.
    image_urls: List[str] | None = None


@router.post("/image")
async def image_submit(req: ImageReq, _user: str = Depends(require_user)) -> dict:
    """Submit an image job (async). Returns a task_id the client polls via
    /image/status. With a source image -> true editing (/images/edits, run as a
    background job); otherwise text-to-image (/images/generations)."""
    return await media.submit_image(req.prompt, req.size, req.n, req.image_urls, expected_source=req.expected_source)


class ImageRefReq(BaseModel):
    """任务台把一张附图换成短句柄。data_url 只接受 data:image/...;base64,..."""
    data_url: str


@router.post("/image/ref")
def image_ref(req: ImageRefReq, _user: str = Depends(require_user)) -> dict:
    """把一张 data URL 附图落盘，返回 `ivyea-ref://<id>` 句柄。"""
    return media.store_ref(req.data_url)


@router.get("/image/ref/{ref_id}")
def image_ref_file(ref_id: str, _user: str = Depends(require_user)) -> FileResponse:
    """按句柄取回原图 —— 会话记录里那张缩略图就是从这里来的。"""
    path, mime = media.ref_image(ref_id)
    return FileResponse(path, media_type=mime)


@router.get("/session-file/{name}")
def session_file_download(name: str, filename: str = "",
                          info: dict = Depends(require_user_info)) -> FileResponse:
    """把当初传的那份原件下回来。

    **一律强制下载，绝不 inline 渲染**（理由见 assistant_media.session_file_download）。
    """
    path, shown = media.session_file_download(name, filename, uid=info["id"])
    return FileResponse(path, media_type="application/octet-stream", filename=shown,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/session-image/{name}")
def session_image_file(name: str, _user: str = Depends(require_user)) -> FileResponse:
    """取回 agent 夹在回答里的那张图。"""
    path, mime = media.session_image(name)
    return FileResponse(path, media_type=mime)


@router.get("/image/history")
def image_history(response: Response, offset: int = Query(0, ge=0), limit: int = Query(8, ge=1, le=20),
                  user: dict = Depends(require_user_info)) -> dict:
    """仅列本账号仍保留的回执，不向外部服务查询或提交。"""
    response.headers["Cache-Control"] = "private, no-store"
    return media.image_history(str(user["id"]), offset, limit)


@router.get("/image/status")
async def image_status(task_id: str, _user: str = Depends(require_user)) -> dict:
    return await media.image_status(task_id)


@router.get("/status")
def status(_user: str = Depends(require_user)) -> dict:
    from app.services import image_model
    return image_model.status()
