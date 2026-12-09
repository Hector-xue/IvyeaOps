"""Ad-report audit API routes.

Workflow: upload -> start -> poll -> download.

- POST /ad-audit/upload     multipart xlsx/csv -> returns job_id in state=uploaded
- POST /ad-audit/start      attach task context -> state=queued/running
- GET  /ad-audit/{job_id}   status + structured result
- GET  /ad-audit/{job_id}/download?fmt=md|json|xlsx
- GET  /ad-audit/list       recent jobs
- POST /ad-audit/clear-failed
- GET  /ad-audit/runners    (reuses the same runner matrix as ASIN audit)
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.security import require_user
from app.services import ad_audit, ad_audit_export
from app.services.ad_audit import AdSourceInfo, AdStartResult, AdStatusResult

router = APIRouter()

MARKETPLACES = {
    "US", "UK", "DE", "FR", "CA", "JP", "ES", "IT", "MX", "AU", "AE", "BR", "SA",
}


# ---------- Response models ----------

class AdUploadResult(BaseModel):
    job_id: str
    file_name: str
    file_size: int
    ad_type: str
    marketplace: str
    date_range: str
    row_count: int
    columns: List[str]
    status: str
    created_at: str
    sources: List[AdSourceInfo] = []


class AdStartBody(BaseModel):
    job_id: str
    goal: str = Field(..., description="profit | new_launch | relaunch | clearance")
    output_mode: str = Field(default="report", description="report | xlsx_plan")
    asin: str = Field(default="")
    product_notes: str = Field(default="")
    protected_keywords: List[str] = Field(default_factory=list)
    runner: str = Field(default="auto")
    # Map of source_id -> daily budget USD. Optional — omitted campaigns get
    # % reallocation instead of $ numbers.
    daily_budgets: Dict[str, float] = Field(default_factory=dict)


class AdSourceUpdateBody(BaseModel):
    campaign_name: Optional[str] = None
    daily_budget_usd: Optional[float] = None
    clear_daily_budget: bool = False


# ---------- Endpoints ----------

@router.get("/runners")
def ad_runners(_user: str = Depends(require_user)) -> Dict[str, Any]:
    """执行器可用性矩阵。与广告审计实际解析执行器（runners.resolve_with_pref）同源。"""
    from app.services.runners import runner_status
    return {"runners": runner_status()}


def _job_to_upload_result(job: ad_audit.AdJob) -> AdUploadResult:
    return AdUploadResult(
        job_id=job.job_id,
        file_name=job.file_name,
        file_size=job.file_size,
        ad_type=job.ad_type,
        marketplace=job.marketplace,
        date_range=job.date_range,
        row_count=job.row_count,
        columns=job.columns,
        status=job.status,
        created_at=job.created_at,
        sources=[AdSourceInfo(**s) for s in (job.sources or [])],
    )


@router.post("/upload", response_model=AdUploadResult)
async def ad_upload(
    file: UploadFile = File(...),
    marketplace: str = Form(default="US"),
    job_id: Optional[str] = Form(default=None),
    _user: str = Depends(require_user),
) -> AdUploadResult:
    """Upload one search-term report.

    - First upload (no ``job_id``): creates a new job with one source.
    - Subsequent uploads (``job_id`` present): append to the existing job,
      enabling multi-campaign analysis for the same ASIN. Deduped by SHA-1;
      capped at ``MAX_SOURCES`` files.
    """
    mk = (marketplace or "US").strip().upper()
    if mk not in MARKETPLACES:
        raise HTTPException(status_code=400, detail=f"unsupported marketplace {mk}")

    filename = file.filename or ""
    if not filename:
        raise HTTPException(status_code=400, detail="filename is required")

    # Read the upload into memory. MAX_UPLOAD_BYTES is enforced inside the
    # service; we cap the read to that + 1 so oversized files trip the check.
    content = await file.read(ad_audit.MAX_UPLOAD_BYTES + 1)
    try:
        job = ad_audit.upload_report(
            filename, content, marketplace=mk, job_id=(job_id or None)
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="job not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"upload failed: {e}")

    return _job_to_upload_result(job)


@router.delete("/{job_id}/source/{source_id}", response_model=AdUploadResult)
async def ad_remove_source(
    job_id: str,
    source_id: str,
    _user: str = Depends(require_user),
) -> AdUploadResult:
    """Remove one source file from an uploaded (not yet started) job."""
    try:
        job = ad_audit.remove_source(job_id, source_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _job_to_upload_result(job)


@router.patch("/{job_id}/source/{source_id}", response_model=AdUploadResult)
async def ad_update_source(
    job_id: str,
    source_id: str,
    body: AdSourceUpdateBody,
    _user: str = Depends(require_user),
) -> AdUploadResult:
    """Rename a source's campaign or set/clear its daily budget."""
    try:
        job = ad_audit.update_source(
            job_id,
            source_id,
            campaign_name=body.campaign_name,
            daily_budget_usd=body.daily_budget_usd,
            clear_daily_budget=body.clear_daily_budget,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _job_to_upload_result(job)


@router.post("/start", response_model=AdStartResult)
async def ad_start(
    body: AdStartBody,
    _user: str = Depends(require_user),
) -> AdStartResult:
    return await ad_audit.start(
        job_id=body.job_id, goal=body.goal, output_mode=body.output_mode, asin=body.asin,
        product_notes=body.product_notes, protected_keywords=body.protected_keywords,
        runner=body.runner, daily_budgets=body.daily_budgets,
    )


@router.get("/list")
def ad_list(
    limit: int = 20,
    _user: str = Depends(require_user),
) -> Dict[str, Any]:
    return ad_audit.overview(limit)


@router.post("/clear-failed")
def ad_clear_failed(_user: str = Depends(require_user)) -> Dict[str, Any]:
    return {"removed": ad_audit.clear_failed()}


@router.post("/{job_id}/cancel")
def ad_cancel(
    job_id: str,
    _user: str = Depends(require_user),
) -> Dict[str, Any]:
    """停止还在跑的审计。"""
    if not ad_audit.cancel_job(job_id):
        raise HTTPException(status_code=409, detail="这个任务没有在跑（已经结束，或服务重启前留下的）")
    return {"cancelling": True}


@router.delete("/{job_id}")
def ad_delete(job_id: str, _user: str = Depends(require_user)) -> Dict[str, Any]:
    ok = ad_audit.delete_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="job not found or still running")
    return {"deleted": True}


@router.get("/{job_id}", response_model=AdStatusResult)
def ad_get(
    job_id: str,
    _user: str = Depends(require_user),
) -> AdStatusResult:
    return ad_audit.status_of(job_id)


@router.get("/{job_id}/evidence")
def ad_evidence(job_id: str, target: str = "",
                _user: str = Depends(require_user)) -> dict:
    """一条证据背后的原始数据行。

    用户在决定要不要照着改真实投放之前，会想翻到源报表里的那几行自己看一眼。
    做不到这一点，证据页上的数字和模型编的数字在界面上长得一模一样。
    """
    from app.services import evidence_trace
    out = evidence_trace.trace_ad_audit(job_id, target)
    if out is None:
        raise HTTPException(status_code=404, detail="没有这个广告审计任务")
    return out


@router.get("/{job_id}/download")
def ad_download(
    job_id: str,
    fmt: str = "md",
    _user: str = Depends(require_user),
) -> FileResponse:
    path, media_type, filename = ad_audit_export.export_file(job_id, fmt)
    return FileResponse(path, media_type=media_type, filename=filename)
