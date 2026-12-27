"""成图导出：把一张已生成的套图/A+ 图打成 PSD 下载。

为什么要有它：成品图交给设计或翻译时，对方要的是能进 Photoshop 的分层文件，而不是
一张 PNG。画面里的英文是图片模型直接写进像素的（见 visuals 的编译逻辑），我们没有
"文字层"可以还原 —— 所以这里给的是**诚实的两层**：

  1. 成图本身（可见）
  2. 产品真值白底图（隐藏、居中放置）—— 换产品、抠图重排时直接可用

再多的层就得靠 AI 猜了，那不是分层，是编造。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.core.security import require_user
from app.services.listing import access, export as _svc

router = APIRouter()


@router.get("/projects/{project_id}/psd")
async def download_psd(
    project_id: str,
    deliverable: str = Query("gallery"),
    slot: str = Query(""),
    index: int = Query(-1),
    include_source: bool = Query(True, description="是否附带隐藏的产品真值图层"),
    _user: str = Depends(require_user),
):
    """把一张成图打成 PSD 返回（成图层 + 可选的隐藏产品真值层）。"""
    psd, name = await _svc.build_project_psd(project_id, deliverable, slot, index, include_source)
    access.check()
    return Response(content=psd, media_type=_svc._PSD_MIME, headers={
        "Content-Disposition": _svc._content_disposition(name),
        "Content-Length": str(len(psd)),
        "Cache-Control": "no-store",
    })
