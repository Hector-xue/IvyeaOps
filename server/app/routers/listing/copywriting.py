"""Listing 文案引擎：图片识别 → 竞品数据 → 统一 AI 链生成 → 结构化解析。

一条管线两个入口：
- 新入口 `POST /projects/{id}/copy`：项目级后台 job，产品信息/素材图/竞品 ASIN
  全部由服务端从项目里取，结果落到项目上（刷新不丢）。
- 旧入口 `/copy-jobs*`：保留给 agent 桥接（ivyea_ops_tools）和历史调用，管线同源。

整改点：生成阶段走统一降级链 run_text_chain；视觉识别走统一视觉链
stream_vision —— 老实现直连 apimart /messages（该端点恒 403）导致这两步长期
处于坏死状态。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile
from app.core.security import require_user
from app.services.listing.copywriting import (
    CopyJobReq,
    ProjectCopyReq,
)


from app.services.listing import copywriting as _svc

router = APIRouter()


@router.post("/projects/{project_id}/copy")
async def project_copy_endpoint(project_id: str, body: ProjectCopyReq,
                                _user: str = Depends(require_user)):
    """一键生成 Listing 文案（后台 job，立即返回）。"""
    return await _svc.start_project_copy(project_id=project_id, body=body)


@router.get("/copy-jobs")
def list_copy_jobs(_user: str = Depends(require_user)):
    return _svc.list_copy_jobs()


@router.post("/copy-jobs")
async def create_copy_job(body: CopyJobReq, _user: str = Depends(require_user)):
    return await _svc.create_copy_job(body=body)


@router.post("/copy-jobs/{job_id}/images")
async def upload_copy_job_images(
    job_id: str,
    files: list[UploadFile] = File(...),
    _user: str = Depends(require_user),
):
    # 只读前 10 个，与服务层的上限一致（多传的不读进内存）
    payload = [(f.filename or "", await f.read()) for f in files[:10]]
    return _svc.upload_copy_job_images(job_id, payload)


@router.post("/copy-jobs/{job_id}/start")
async def start_copy_job(job_id: str, _user: str = Depends(require_user)):
    return await _svc.start_copy_job(job_id=job_id)


@router.get("/copy-jobs/{job_id}")
def get_copy_job(job_id: str, _user: str = Depends(require_user)):
    return _svc.get_copy_job(job_id=job_id)


@router.delete("/copy-jobs/{job_id}")
def delete_copy_job(job_id: str, _user: str = Depends(require_user)):
    # Clean up images
    return _svc.delete_copy_job(job_id=job_id)
