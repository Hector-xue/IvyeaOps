"""一键图片翻译 (One-click Image Translation).

For multi-marketplace sellers: one set of images → translated into many languages
→ reused across sites. Text on an image (title/callouts/labels) is translated and
re-rendered onto the image via gpt-image-2 image-to-image (reference image +
input_fidelity:high + a translate-only instruction), reusing the already-configured
Apimart channel — no new API keys required.

The "图片工作区" (image workspace) is NOT a separate board: it is this board's
sub-area. Images land here from three sources:
  - upload          : user-uploaded images
  - listing         : auto-ingested from the Listing 工作台 when it generates images
  - translation     : the localized outputs this board produces

Storage: files under data/image_workspace/, metadata in image_workspace.sqlite3.

HTTP 一层；业务与存储在 app.services.image_translate。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse
from app.core.security import require_user
from app.services.image_translate import (
    FolderReq,
    MoveReq,
    TranslateReq,
)
from app.services import image_translate as _svc

router = APIRouter()


# ─── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/langs")
def list_langs(_u: str = Depends(require_user)):
    """Available target languages/marketplaces for the picker."""
    return _svc.list_langs()


@router.get("/workspace")
def list_workspace(_u: str = Depends(require_user)):
    return _svc.list_workspace()


@router.post("/workspace/upload")
async def upload_to_workspace(file: UploadFile = File(...), _u: str = Depends(require_user)):
    return _svc.upload_to_workspace(await file.read(), file.filename or "")


@router.delete("/workspace/{image_id}")
def delete_workspace_image(image_id: str, _u: str = Depends(require_user)):
    return _svc.delete_workspace_image(image_id=image_id)


# ─── Folders ──────────────────────────────────────────────────────────────────

@router.get("/folders")
def list_folders(_u: str = Depends(require_user)):
    return _svc.list_folders()


@router.post("/folders")
def create_folder(body: FolderReq, _u: str = Depends(require_user)):
    return _svc.create_folder(body=body)


@router.patch("/folders/{folder_id}")
def rename_folder(folder_id: str, body: FolderReq, _u: str = Depends(require_user)):
    return _svc.rename_folder(folder_id=folder_id, body=body)


@router.delete("/folders/{folder_id}")
def delete_folder(folder_id: str, _u: str = Depends(require_user)):
    """Delete a folder; its images are moved back to 未分类 (not deleted)."""
    return _svc.delete_folder(folder_id=folder_id)


@router.post("/workspace/{image_id}/move")
def move_image(image_id: str, body: MoveReq, _u: str = Depends(require_user)):
    return _svc.move_image(image_id=image_id, body=body)


@router.get("/images/{filename}")
def serve_image(filename: str, _u: str = Depends(require_user)):
    return FileResponse(str(_svc.workspace_image_path(filename)))


@router.post("/translate")
async def translate_image(body: TranslateReq, _u: str = Depends(require_user)):
    return await _svc.translate_image(body=body)
