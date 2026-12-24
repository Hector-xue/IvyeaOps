"""领星 (LingXing) gateway API (mounted at ``/api/lingxing``, admin-only).

P0 surface:
* ``GET /status``  — config/switch snapshot (no secrets) for the UI.
* ``POST /probe``  — live ``tools/list`` against LingXing, classified read/write.
                     This is the step that resolves whether ad-write tools exist.
* ``GET /audit``   — recent gateway call log.

The write-execution endpoints (operate switch toggle, op tickets, triple
review, human confirm) land in P3.
"""
from __future__ import annotations

from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.core.security import require_admin
from app.services.commerce import ad_history, ad_sync, startup
from fastapi.responses import FileResponse, HTMLResponse
from app.services import lingxing_service as lx
from app.services import lingxing_automation as lxa
from app.services import lingxing_operate as lxo
from app.services.lingxing_console import (
    ReadRequest,
    AutoConfigPatch,
    AccountBody,
    PrimaryNameBody,
    _accounts_view,
    ConfirmRequest,
    BatchTickets,
    BatchAction,
    ManualTicket,
    OperateEnableReq,
)


from app.services import lingxing_console as _svc

router = APIRouter()


@router.get("/status")
async def status() -> Dict[str, Any]:
    return await _svc.status()


@router.post("/probe")
async def probe() -> Dict[str, Any]:
    """Verify both backends end-to-end: OpenAPI (token + signed read) and, if an
    X-Mcp-Key is configured, MCP (tools/list classified read/write)."""
    return await _svc.probe()


@router.get("/accounts")
async def accounts() -> Dict[str, Any]:
    return _accounts_view()


@router.post("/accounts")
async def save_account(body: AccountBody) -> Dict[str, Any]:
    """新增 / 修改一个额外的领星账号，保存后立刻真换一次令牌，把结果一起带回去。"""
    return await _svc.save_account(body=body)


@router.post("/accounts/{acc_id}/test")
async def test_account(acc_id: str) -> Dict[str, Any]:
    return await _svc.test_account(acc_id=acc_id)


@router.delete("/accounts/{acc_id}")
async def delete_account(acc_id: str) -> Dict[str, Any]:
    return await _svc.delete_account(acc_id=acc_id)


@router.post("/accounts/primary-name")
async def primary_name(body: PrimaryNameBody) -> Dict[str, Any]:
    return await _svc.primary_name(body=body)


@router.get("/audit")
async def audit(limit: int = 100) -> Dict[str, Any]:
    return {"rows": lx.recent_audit(limit=max(1, min(limit, 500)))}


@router.get("/optimizer/run")
async def optimizer_run_legacy() -> Dict[str, Any]:
    """Legacy synchronous entry — replaced by the background-job flow."""
    return await _svc.optimizer_run_legacy()


@router.post("/optimizer/run")
async def optimizer_run_start(sid: int, days: int = 0) -> Dict[str, Any]:
    """Start one deterministic rule-engine run in the background (advisory).
    Returns the run row immediately; poll ``/optimizer/runs/{id}`` for
    progress + result. Honors target-ACOS-from-margin + conservative thresholds."""
    return await _svc.optimizer_run_start(sid=sid, days=days)


@router.get("/optimizer/runs")
async def optimizer_runs(sid: Optional[int] = None, limit: int = 20) -> Dict[str, Any]:
    return await _svc.optimizer_runs(sid=sid, limit=limit)


@router.get("/optimizer/runs/{run_id}")
async def optimizer_run_detail(run_id: str) -> Dict[str, Any]:
    return await _svc.optimizer_run_detail(run_id=run_id)


@router.get("/optimizer/runs/{run_id}/findings")
async def optimizer_run_findings(run_id: str) -> Dict[str, Any]:
    """把这次运行的候选操作译成统一结论契约（core/findings）。

    比 LLM 那条链路的结论"硬"一档：证据是接口取回来的真实指标，不是模型转述的。
    同一个结论卡片、同一份带证据页的交付物，这边写的是「花费 820.50 USD /
    点击 312 / 订单 0，取自 lingxing，近 30 天」。"""
    return await _svc.optimizer_run_findings(run_id=run_id)


@router.get("/optimizer/runs/{run_id}/deliverable")
async def optimizer_run_deliverable(run_id: str, fmt: str = "xlsx"):
    """导出成可以直接发给别人的交付物：结论 / 证据 / 说明 三页。"""
    path, media_type, filename = _svc.optimizer_deliverable(run_id, fmt)
    return FileResponse(path, media_type=media_type, filename=filename)


@router.get("/dashboard")
async def dashboard(sids: str = "", days: int = 7) -> Dict[str, Any]:
    """广告数据大盘聚合（按店铺/活动/天）。sids 逗号分隔，空=全部店铺。

    **UI 已不再使用**：驾驶舱的广告看板（/api/cockpit/ads）承接了这块，且是
    它的超集。保留这条路由是因为 agent 工具 ``lingxing_dashboard`` 直接调它 ——
    详见 services/lingxing_dashboard.py 的模块说明。
    """
    return await _svc.dashboard(sids=sids, days=days)


@router.get("/datasets")
async def datasets() -> Dict[str, Any]:
    """Read-dataset registry that drives the 浏览/分析 panels."""
    return _svc.datasets()


@router.post("/read/{dataset}")
async def read(dataset: str, body: ReadRequest) -> Dict[str, Any]:
    return await _svc.read(dataset=dataset, body=body)


# --- weekly advisory automation (P2) ---------------------------------------
@router.get("/auto/config")
async def auto_config() -> Dict[str, Any]:
    return await _svc.auto_config()


@router.patch("/auto/config")
async def auto_config_patch(body: AutoConfigPatch) -> Dict[str, Any]:
    return await _svc.auto_config_patch(body=body)


@router.get("/auto/runs")
async def auto_runs(limit: int = 30) -> Dict[str, Any]:
    return {"runs": lxa.list_runs(limit=max(1, min(limit, 100)))}


@router.get("/auto/runs/{run_id}")
async def auto_run_detail(run_id: str) -> Dict[str, Any]:
    return await _svc.auto_run_detail(run_id=run_id)


@router.post("/auto/run")
async def auto_run_now() -> Dict[str, Any]:
    """Trigger one advisory run in the background (analyse + recommend, no writes)."""
    return await _svc.auto_run_now()


@router.get("/help")
async def help_doc() -> Dict[str, Any]:
    """The Chinese user guide (markdown) for in-app rendering."""
    return await _svc.help_doc()


@router.get("/review/providers")
async def review_providers() -> Dict[str, Any]:
    return await _svc.review_providers()


@router.get("/operate/op-types")
async def operate_op_types() -> Dict[str, Any]:
    return {"op_types": lxo.op_types_catalog()}


@router.post("/operate/manual")
async def operate_manual(body: ManualTicket) -> Dict[str, Any]:
    return await _svc.operate_manual(body=body)


@router.post("/operate/batch-tickets")
async def operate_batch_tickets(body: BatchTickets) -> Dict[str, Any]:
    """Create tickets for a selected set of optimizer/advisory payloads.
    Returns immediately; each ticket's review pipeline runs in the background."""
    return await _svc.operate_batch_tickets(body=body)


@router.post("/operate/tickets/batch")
async def operate_tickets_batch(body: BatchAction) -> Dict[str, Any]:
    """Confirm/reject a human-selected set of tickets (each still passes every
    per-ticket gate; a real write failure stops the rest + trips the breaker)."""
    return await _svc.operate_tickets_batch(body=body)


@router.post("/operate/enable")
async def operate_enable(body: Optional[OperateEnableReq] = None) -> Dict[str, Any]:
    return await _svc.operate_enable(body=body)


@router.post("/operate/disable")
async def operate_disable() -> Dict[str, Any]:
    return await _svc.operate_disable()


@router.get("/operate/tickets")
async def operate_tickets(limit: int = 50) -> Dict[str, Any]:
    return _svc.list_tickets(limit)


@router.get("/operate/tickets/{tid}")
async def operate_ticket_detail(tid: str) -> Dict[str, Any]:
    return await _svc.operate_ticket_detail(tid=tid)


@router.post("/operate/from-run/{run_id}")
async def operate_from_run(run_id: str) -> Dict[str, Any]:
    """Turn a run's advisory proposals into review-gated tickets."""
    return await _svc.operate_from_run(run_id=run_id)


@router.get("/operate/tickets/{tid}/report", response_class=HTMLResponse)
async def operate_report(tid: str, download: int = 1) -> HTMLResponse:
    """Self-contained HTML operation report (renders + prints to PDF anywhere)."""
    html = await _svc.operate_report_html(tid)
    headers = {"Content-Disposition": f'attachment; filename="lingxing-op-{tid}.html"'} if download else {}
    return HTMLResponse(content=html, headers=headers)


@router.post("/operate/tickets/{tid}/confirm")
async def operate_confirm(tid: str, body: ConfirmRequest) -> Dict[str, Any]:
    return await _svc.operate_confirm(tid=tid, body=body)


@router.post("/operate/tickets/{tid}/reject")
async def operate_reject(tid: str) -> Dict[str, Any]:
    return await _svc.operate_reject(tid=tid)


@router.post("/operate/tickets/{tid}/rollback")
async def operate_rollback(tid: str) -> Dict[str, Any]:
    return await _svc.operate_rollback(tid=tid)

class CampaignDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sid: str = Field(min_length=1, max_length=100)
    confirmation: str = Field(max_length=40)
    note: str = Field("", max_length=1000)


class RuleSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: StrictBool
    permitted: StrictBool
    locks: list[str] = Field(max_length=20)
    confirmation: str = ""


@router.get("/ads/start")
def launch_options(sid: str = "", listing_order: str = ""):
    return startup.options(sid, listing_order)


@router.post("/ads/start/preview")
def launch_preview(body: startup.Launch, actor: str = Depends(require_admin)):
    return startup.preview(body, actor)


@router.post("/ads/start/{order_id}/submit")
def launch_submit(order_id: str, body: CampaignDecision, actor: str = Depends(require_admin)):
    return startup.submit(body.sid, order_id, actor, body.confirmation)


@router.post("/ads/start/{order_id}/reconcile")
def launch_reconcile(order_id: str, body: CampaignDecision, actor: str = Depends(require_admin)):
    return startup.reconcile(body.sid, order_id, actor, body.confirmation, body.note)


@router.get("/ads/rules/{sid}")
def rule_overview(sid: int):
    return ad_history.overview(sid)


@router.post("/ads/rules/{sid}")
def rule_config(sid: int, body: RuleSettings):
    return ad_history.configure(sid, **body.model_dump())


@router.post("/ads/rules/{sid}/sync")
async def rule_sync(sid: int):
    return await ad_sync.sync(sid)


@router.get("/ads/rules/{sid}/weekly")
def rule_weekly(sid: int, weeks_ago: int = Query(0, ge=0, le=52)):
    return ad_history.weekly(sid, weeks_ago)


class AdReceipt(BaseModel):
    confirmation: str = Field(max_length=50)
    note: str = Field(min_length=1, max_length=1000)


@router.post("/operate/tickets/{tid}/reconcile")
async def ad_reconcile(tid: str, body: AdReceipt, actor: str = Depends(require_admin)):
    return await lxo.reconcile_ticket(tid, actor, body.confirmation, body.note)
