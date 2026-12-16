"""产物预览的小工具接口：把对话里的表格存成真 xlsx；网页快照（ADR-0081）。文件类型判定和解析见 services/file_preview。"""
from __future__ import annotations

from typing import Any, Dict, List
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.core.security import require_user_info
from app.services import file_preview

router = APIRouter()


class TableBody(BaseModel):
    rows: List[List[Any]] = Field(default_factory=list, max_length=100_000)
    name: str = Field(default="表格", max_length=80)


@router.post("/xlsx")
def table_xlsx(body: TableBody, _info: Dict[str, Any] = Depends(require_user_info)) -> Response:
    """前端把一张表（第一行是表头）交上来，回一个 xlsx。只做格式转换，不落盘。"""
    if not body.rows:
        raise HTTPException(status_code=400, detail="表格是空的")
    data = file_preview.rows_to_xlsx(body.rows, sheet=body.name)
    fname = (body.name.strip() or "表格")[:60] + ".xlsx"
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


class WebBody(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


@router.post("/web")
async def web_snapshot(body: WebBody, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    """服务端无头 Chrome 打开网址截一张图。内网地址只有管理员能截（见 services/web_snapshot 的安全说明）。"""
    from app.services import web_snapshot as ws
    try:
        snap = await ws.snapshot(body.url, allow_private=info.get("role") == "admin")
    except ws.SnapshotError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**snap, "image": f"/api/preview/web/{snap['id']}.png"}


@router.get("/web/{sid}.png")
def web_snapshot_image(sid: str, _info: Dict[str, Any] = Depends(require_user_info)) -> FileResponse:
    from app.services import web_snapshot as ws
    try:
        return FileResponse(ws.image_path(sid), media_type="image/png", headers={"Cache-Control": "private, max-age=600"})
    except ws.SnapshotError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
