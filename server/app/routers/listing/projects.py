"""Listing 项目 CRUD、产品信息、素材图上传与图片文件服务。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from app.core.security import require_user
from app.services.listing.projects import (
    CreateProjectReq,
    ProductInfoReq,
)


from app.services.listing import projects as _svc

router = APIRouter()


@router.get("/projects")
def list_projects(_user: str = Depends(require_user)):
    return _svc.list_projects()


@router.post("/projects")
async def create_project(body: CreateProjectReq, _user: str = Depends(require_user)):
    return await _svc.create_project(body=body)


@router.get("/projects/{project_id}")
def get_project(project_id: str, _user: str = Depends(require_user)):
    return _svc.get_project(project_id=project_id)


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, _user: str = Depends(require_user)):
    return _svc.delete_project(project_id=project_id)


@router.post("/projects/{project_id}/product-info")
def save_product_info(project_id: str, body: ProductInfoReq, _user: str = Depends(require_user)):
    return _svc.save_product_info(project_id=project_id, body=body)


# ─── 素材图上传 / 引用 ────────────────────────────────────────────────────────

@router.post("/projects/{project_id}/upload-image")
async def upload_product_image(project_id: str, file: UploadFile = File(...), _user: str = Depends(require_user)):
    """Upload a product reference image."""
    return _svc.upload_product_image(project_id, file.filename or "", await file.read())


@router.get("/projects/{project_id}/reference-images")
def get_reference_images(project_id: str, _user: str = Depends(require_user)):
    """Get all reference images (scraped URLs + uploaded files)."""
    return _svc.get_reference_images(project_id=project_id)


class ImageRoleReq(BaseModel):
    role: str


@router.post("/projects/{project_id}/uploaded-image/{filename}/role")
def set_image_role(project_id: str, filename: str, body: ImageRoleReq, _user: str = Depends(require_user)):
    """改产品图的角色：主图（身份锚点）/ 角度 / 细节 / 包装 / 使用中 / 尺寸参照。"""
    return _svc.set_image_role(project_id, filename, body.role)


@router.delete("/projects/{project_id}/uploaded-image/{filename}")
def delete_uploaded_image(project_id: str, filename: str, _user: str = Depends(require_user)):
    """Delete an uploaded reference image."""
    return _svc.delete_uploaded_image(project_id=project_id, filename=filename)


@router.get("/images/{project_id}/{filename}")
def serve_image(project_id: str, filename: str):
    """Serve uploaded project images. 路径契约不可变：老项目的 creative_sets 里
    存的都是 /api/listing/images/... URL。"""
    return FileResponse(str(_svc.project_image_path(project_id, filename)))
