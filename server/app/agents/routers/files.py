"""File operations API — port of the file endpoints in claudecodeui's
``server/index.js`` (read/write/tree/create/rename/delete/upload/images, plus
top-level browse-filesystem and create-folder).

Mounted at the agents root (full paths below) so the routes reproduce the original
``/projects/:projectId/...`` and ``/browse-filesystem`` / ``/create-folder``
shapes the frontend calls. Project id → absolute path via the projects table.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
from typing import Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from app.agents.routers._actor import bind_actor
from app.core.errors import ServiceError
from app.agents.file_service import (
    _project_root,
    _resolve_in_project,
    SaveFileBody,
    CreateFileBody,
    RenameFileBody,
    DeleteFileBody,
    _IMAGE_MIMES,
    CreateFolderBody,
)


from app.agents import file_service as _svc

router = APIRouter(dependencies=[Depends(bind_actor)])


# --- read / write -----------------------------------------------------------

@router.get("/projects/{project_id}/file")
async def read_file(project_id: str, filePath: str = Query(...)) -> dict:
    return await _svc.read_file(project_id=project_id, filePath=filePath)


@router.get("/projects/{project_id}/files/content")
async def file_content(project_id: str, path: str = Query(...)):
    if not path:
        raise HTTPException(400, "Invalid file path")
    resolved = _resolve_in_project(_project_root(project_id), path)
    if not os.path.exists(resolved):
        raise HTTPException(404, "File not found")
    mime = mimetypes.guess_type(resolved)[0] or "application/octet-stream"
    return FileResponse(resolved, media_type=mime)


@router.put("/projects/{project_id}/file")
async def save_file(project_id: str, body: SaveFileBody) -> dict:
    return await _svc.save_file(project_id=project_id, body=body)


@router.get("/projects/{project_id}/files")
async def file_tree(project_id: str, root: Optional[str] = Query(None)) -> list:
    # `root` overrides the project root so the panel can navigate up / into any
    # directory (admin-only local board — see _resolve_in_project). Defaults to
    # the project's own path.
    return await _svc.file_tree(project_id=project_id, root=root)


@router.post("/projects/{project_id}/files/create")
async def create_file(project_id: str, body: CreateFileBody) -> dict:
    return await _svc.create_file(project_id=project_id, body=body)


@router.put("/projects/{project_id}/files/rename")
async def rename_file(project_id: str, body: RenameFileBody) -> dict:
    return await _svc.rename_file(project_id=project_id, body=body)


@router.delete("/projects/{project_id}/files")
async def delete_file(project_id: str, body: DeleteFileBody) -> dict:
    return await _svc.delete_file(project_id=project_id, body=body)


# --- uploads ----------------------------------------------------------------

@router.post("/projects/{project_id}/files/upload")
async def upload_files(project_id: str, files: list[UploadFile] = File(...),
                       targetPath: str = Form(""), relativePaths: str = Form(None)) -> dict:
    if not files:
        raise HTTPException(400, "No files provided")
    root = _project_root(project_id)
    rel_paths = []
    if relativePaths:
        try:
            rel_paths = json.loads(relativePaths)
        except (ValueError, TypeError):
            rel_paths = []
    if not targetPath or targetPath in (".", "./"):
        target_dir = os.path.abspath(root)
    else:
        target_dir = _resolve_in_project(root, targetPath)
    os.makedirs(target_dir, exist_ok=True)
    uploaded = []
    for i, f in enumerate(files):
        name = rel_paths[i] if (rel_paths and i < len(rel_paths)) else f.filename
        dest = os.path.join(target_dir, name)
        try:
            _resolve_in_project(root, dest)
        except (HTTPException, ServiceError):
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        # Stream the upload to disk in chunks instead of reading the whole file
        # into memory — large files (up to ~300MB) would otherwise spike RAM.
        size = 0
        with open(dest, "wb") as out:
            while True:
                chunk = await f.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                out.write(chunk)
        uploaded.append({"name": name, "path": dest, "size": size,
                         "mimeType": f.content_type})
    return {"success": True, "files": uploaded, "targetPath": target_dir,
            "message": f"Uploaded {len(uploaded)} file(s) successfully"}


@router.post("/projects/{project_id}/upload-images")
async def upload_images(project_id: str, images: list[UploadFile] = File(...)) -> dict:
    if not images:
        raise HTTPException(400, "No image files provided")
    out = []
    for f in images:
        if f.content_type not in _IMAGE_MIMES:
            raise HTTPException(400, "Invalid file type. Only JPEG, PNG, GIF, WebP, and SVG are allowed.")
        data = await f.read()
        b64 = base64.b64encode(data).decode()
        out.append({"name": f.filename, "data": f"data:{f.content_type};base64,{b64}",
                    "size": len(data), "mimeType": f.content_type})
    return {"images": out}


@router.get("/browse-filesystem")
async def browse_filesystem(path: Optional[str] = Query(None)) -> dict:
    # 给"新建项目"用的目录选择器，能浏览整个文件系统（用户要在别的盘打开项目）。
    # 这条对**管理员**保持原样；普通成员即使被授予了 agents 板块也不该拿到一个
    # 全盘目录浏览器 —— 那等于绕过 _resolve_in_project 的项目内包含检查去踩点。
    return await _svc.browse_filesystem(path=path)


@router.post("/create-folder")
async def create_folder(body: CreateFolderBody) -> dict:
    return await _svc.create_folder(body=body)
