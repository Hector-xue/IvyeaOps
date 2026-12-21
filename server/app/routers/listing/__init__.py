"""Listing 工作台的 HTTP 路由（业务在 app.services.listing，2026-12-08 解耦整改，见 ADR-0062）。

模块划分（与 services/listing 一一对应）：
- common       共享基础（DB / 解析 / 产品上下文 / 白底检测 / 图片字节）
- ai           统一文本链 + 统一视觉链入口
- jobs         通用后台任务引擎（sqlite 持久化 + SSE 进度）
- projects     项目 CRUD / 产品信息 / 素材图 / 图片服务
- scrape       ASIN 采集（curl 直连 → 本机无头浏览器 → sorftime，全程零 Docker）
- analyze      AI 深度分析
- copywriting  文案管线（项目 job + 兼容 copy-jobs）
- visuals      套图策划 / 计划规范化 / 质检复核
- images       生图执行（提交 / 轮询 / 质检 / 自动重画 / 批量）
- export       成图导出（PSD 分层文件）

`router` 由 main.py 以 prefix="/api/listing" 挂载。
"""
from fastapi import APIRouter

from . import analyze, copywriting, export, images, jobs, projects, publishing, scrape, visuals  # noqa: I001

router = APIRouter()
router.include_router(jobs.router)
router.include_router(projects.router)
router.include_router(scrape.router)
router.include_router(analyze.router)
router.include_router(copywriting.router)
router.include_router(visuals.router)
router.include_router(images.router)
router.include_router(export.router)
router.include_router(publishing.router)
