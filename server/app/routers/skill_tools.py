"""Skill Tools router — auto-generated visual panels from Skill SKILL.md.

Endpoints:
  GET  /api/skill-tools/list   → all executable skills with parsed inputs schema
  POST /api/skill-tools/run    → execute a skill with user-provided params
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from app.core.security import require_user
from app.services.skill_tools import (
    SkillToolMeta,
    SkillToolListResponse,
    RunToolBody,
    PinBody,
    EnrichBody,
    RepairBody,
)
from app.routers._sse import encode, streaming_response
from app.services import skill_tools as _svc

router = APIRouter(dependencies=[Depends(require_user)])


# ── Endpoints ─────────────────────────────────────────────────────────────

@router.get("/list", response_model=SkillToolListResponse)
def list_tools(
    category: str | None = None,
    q: str | None = None,
) -> SkillToolListResponse:
    """List all skills as executable tools, with parsed input schemas."""
    return _svc.list_tools(category=category, q=q)


@router.get("/pinned", response_model=list[SkillToolMeta])
def list_pinned_tools() -> list[SkillToolMeta]:
    """Pinned skills only — drives the dynamic sidebar entries. Cheap: no body parse."""
    return _svc.list_pinned_tools()


@router.post("/pin", response_model=SkillToolMeta)
def pin_tool(body: PinBody) -> SkillToolMeta:
    """Pin/unpin a skill so it shows (or hides) as a dedicated sidebar tool."""
    return _svc.pin_tool(body=body)


@router.post("/run")
async def run_tool(
    body: RunToolBody,
    user: str = Depends(require_user),
) -> StreamingResponse:
    """Execute a skill with user-provided parameters（SSE 流式返回）。"""
    # 在路由注入任务台协议。工具目录本身需要读取技能列表，不能反向依赖工具桥。
    from app.services.console_bridge import turns
    from app.services.shared_layer import business
    return streaming_response(encode(_svc.run_events(body.skill_name, body.params, user,
                                                     access=business, attempt=turns._attempt)))


# ── Execution history ───────────────────────────────────────────────────────

@router.get("/runs")
def list_runs(skill_name: str, limit: int = 50, user: str = Depends(require_user)) -> list[dict]:
    """List recent runs for a skill (newest first). skill_name in query because
    skill names contain forward slashes."""
    return _svc.list_runs(skill_name=skill_name, limit=limit, user=user)


@router.get("/runs/{run_id}")
def get_run(run_id: str, skill_name: str, user: str = Depends(require_user)) -> dict:
    return _svc.get_run(run_id=run_id, skill_name=skill_name, user=user)


@router.delete("/runs/{run_id}")
def delete_run(run_id: str, skill_name: str, user: str = Depends(require_user)) -> dict:
    return _svc.delete_run(run_id=run_id, skill_name=skill_name, user=user)


@router.post("/enrich")
async def enrich_tool(body: EnrichBody) -> dict:
    """Propose a Tool Spec (inputs + tool block) for a doc-style skill so it
    becomes a parameterized visual tool. Review-first: returns a preview, the
    frontend applies it via the skill update endpoint after user confirmation."""
    return await _svc.enrich_tool(body=body)


@router.post("/repair")
async def repair_tool(body: RepairBody) -> dict:
    """Propose a fixed SKILL.md for a tool that failed to run. Returns a preview
    for the user to review; it does NOT write — the frontend applies it via the
    skill update endpoint after the user confirms (审核制)."""
    return await _svc.repair_tool(body=body)
