"""Health check + 一键诊断包 + 前端崩溃上报。"""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.core.security import require_admin
from app.core.version import app_version
from app.services import diagnostics

logger = logging.getLogger("ivyea.client")

router = APIRouter()


class ClientErrorBody(BaseModel):
    message: str
    stack: str = ""
    component_stack: str = ""
    path: str = ""
    ua: str = ""


@router.post("/client-error")
def client_error(body: ClientErrorBody) -> dict:
    """前端错误边界把崩溃报到这里，落进服务端日志。

    为什么需要它：错误边界原来只 `console.error`，那条信息只存在于用户的浏览器里。
    用户报"知识库偶尔白屏、刷新才好"，而我这边**什么都看不到** —— 只能靠猜，猜错了
    还会去改根本没问题的地方。现在下一次复现会直接落到 journalctl 里，带上是哪一页、
    什么报错、组件栈。

    不做鉴权收紧到管理员：崩溃可能发生在任何登录用户身上，收窄了就收不到最需要的那些。
    """
    logger.error(
        "[前端崩溃] path=%s msg=%s\nstack=%s\ncomponent=%s\nua=%s",
        body.path[:200], body.message[:500], body.stack[:2000],
        body.component_stack[:2000], body.ua[:200],
    )
    return {"ok": True}


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "IvyeaOps", "version": app_version()}


class BackupBody(BaseModel):
    passphrase: str = ""          # 给了才把主密钥带进包（加密后）
    include_media: bool = False   # 图片等可再生内容，默认不收
    keep: int = Field(default=7, ge=1, le=365)                 # 本地保留份数


@router.post("/admin/backup")
def backup_create(body: BackupBody, _admin: str = Depends(require_admin)) -> dict:
    """生成备份包（admin only）。

    不设口令也能备份，只是包里不含主密钥 —— 恢复后各处 API 密钥要重填。
    设了口令才是"换台机器能完整还原"的那种备份。
    """
    from app.core import backup

    try:
        path = backup.create(passphrase=body.passphrase, include_media=body.include_media)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, "备份写入失败，请核对磁盘和目录权限") from exc
    pruned = backup.prune(keep=body.keep)
    report = backup.inspect(path)
    audit_note = "with-key" if report.get("master_key_included") else "no-key"
    from app.core import audit
    audit.record("backup", "create", target=path.name, detail={"mode": audit_note})
    return {"ok": True, "path": str(path), "name": path.name,
            "bytes": path.stat().st_size, "pruned": pruned,
            "master_key_included": report.get("master_key_included", False),
            "warnings": report.get("problems", [])}


@router.get("/admin/backups")
def backup_list(_admin: str = Depends(require_admin)) -> dict:
    from app.core import backup
    from app.core.config import settings

    folder = Path(settings.data_dir) / "backups"
    items = []
    if folder.is_dir():
        for p in sorted(folder.glob("ivyea-ops-backup-*.zip"),
                        key=lambda x: x.stat().st_mtime, reverse=True):
            report = backup.inspect(p)
            items.append({"name": p.name, "path": str(p), "bytes": p.stat().st_size,
                          "ok": report.get("ok", False),
                          "master_key_included": report.get("master_key_included", False),
                          "created_at": (report.get("manifest") or {}).get("created_at", "")})
    return {"total": len(items), "items": items}


class ExportBackupKey(BaseModel):
    passphrase: str = Field(min_length=12, max_length=1024)


@router.post("/admin/backup-key")
def backup_key(body: ExportBackupKey, _admin: str = Depends(require_admin)):
    from app.core import audit, backup
    try:
        encrypted = backup.export_key(body.passphrase)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    audit.record("backup", "export_key", target="encrypted")
    return Response(content=encrypted, media_type="application/octet-stream", headers={
        "Cache-Control": "private, no-store", "Content-Disposition": 'attachment; filename="ivyea-master.enc"'})


class RestoreBody(BaseModel):
    sealed_key: str = Field(default="", max_length=2048)
    path: str
    passphrase: str = ""
    dry_run: bool = True
    confirm: bool = False       # 真正落地必须显式确认


@router.post("/admin/restore")
def backup_restore(body: RestoreBody, _admin: str = Depends(require_admin)) -> dict:
    """恢复备份。**默认只干跑**。

    在线仅预检，确认开关也不能覆盖运行库。
    """
    from app.core import audit, backup

    if not body.dry_run and not body.confirm:
        raise HTTPException(400, "恢复会覆盖现有数据：请先看干跑报告，再带 confirm=true 执行")

    if not body.dry_run:
        audit.record("backup", "restore", outcome="failed")
        raise HTTPException(409, "禁止在线覆盖，请使用离线迁移工具恢复到独立空目录")
    return backup.restore(Path(body.path), passphrase=body.passphrase, sealed_key=body.sealed_key)


@router.get("/admin/jobs")
def jobs_list(
    kind: str = Query(""),
    status: str = Query(""),
    limit: int = Query(100, ge=1, le=1000),
    _admin: str = Depends(require_admin),
) -> dict:
    """长任务账本（admin only）。

    重点是让 **orphaned** 那些看得见：它们是被服务重启打断的，不是跑挂的。
    在此之前这类任务会静默消失，用户只看到"任务不见了"，无从查起。
    """
    from app.core import jobs

    rows = jobs.list_jobs(kind=kind or None, status=status or None, limit=limit)
    return {
        "total": len(rows),
        "orphaned": sum(1 for r in rows if r["status"] == jobs.ORPHANED),
        "rows": rows,
    }


@router.get("/audit")
def audit_list(
    module: str = Query("", description="按板块筛：settings / git / autofix / lingxing …"),
    actor: str = Query("", description="按操作人筛（邮箱）"),
    limit: int = Query(200, ge=1, le=2000),
    fmt: str = Query("json", pattern="^(json|csv)$"),
    _admin: str = Depends(require_admin),
) -> Response:
    """统一审计流水（admin only）。

    在此之前只有领星那边有留痕，终端/git/autofix/配置这些能改东西的地方一条记录
    都没有 —— 团队自托管时"谁把配置改了""谁触发了自动修复"根本答不上来。
    CSV 导出是给需要把记录交出去的场合用的（合规、事故复盘）。
    """
    from app.core import audit, risk_audit

    rows = audit.query(module=module or None, actor=actor or None, limit=limit)
    if fmt == "csv":
        return Response(
            content=audit.to_csv(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="ivyea-ops-audit.csv"'},
        )
    return JSONResponse({"total": len(rows), "modules": audit.modules(), "rows": rows,
                         "pending_projection": risk_audit.pending()})


@router.post("/admin/audit/retry")
def audit_retry(_admin: str = Depends(require_admin)) -> Response:
    """在现有服务内重投积压审计。只处理流水，不重放外部动作。"""
    from app.core import risk_audit
    remaining = risk_audit.retry_projection()
    if remaining is None:
        raise HTTPException(503, "无法核实积压审计，请保留原件并检查存储")
    if remaining:
        return JSONResponse({"ok": False, "pending_projection": remaining,
                             "detail": "仍有未投递审计，请先核账，禁止重发业务动作"}, status_code=409)
    return JSONResponse({"ok": True, "pending_projection": 0})


@router.get("/health/diagnostic-bundle")
def diagnostic_bundle(
    lines: int = Query(2000, ge=100, le=20000, description="日志取最后多少行"),
    _admin: str = Depends(require_admin),
) -> Response:
    """导出诊断包（zip）。

    **必须是 admin**：包里有配置结构、库表清单和日志，虽然密钥已脱敏，但这仍然
    是整台机器的横截面，不该让普通成员导走。

    这个接口不发起任何外部请求 —— 见 services/diagnostics 的说明。
    """
    payload = diagnostics.build_bundle(log_lines=lines)
    return Response(
        content=payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{diagnostics.bundle_filename()}"'
        },
    )
