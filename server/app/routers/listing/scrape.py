"""ASIN 采集：本机 curl 直连 Amazon（主路径）→ 本机无头浏览器兜底 →
sorftime 单图兜底。整条链**零 Docker、零外部服务**，采集以后台 job 形式运行，
进度实时可见。

历史：这里曾把 amazon-image-workflow（一套 docker-compose 应用）当兜底采集服务，
用户为此得先装 Docker Desktop。看过它的实现后拆掉了 —— 它的免费路径就是同一份
curl + puppeteer，唯一独有的是「真浏览器」这一层，现在由本机已装的
Chrome/Edge/Chromium 无头模式顶上（Windows 自带 Edge，等于零安装）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from app.core.security import require_user


from app.services.listing import scrape as _svc

router = APIRouter()


@router.post("/projects/{project_id}/scrape")
async def scrape_endpoint(project_id: str, _user: str = Depends(require_user)):
    """启动采集后台任务，立即返回 job。"""
    return await _svc.start_scrape(project_id=project_id)
