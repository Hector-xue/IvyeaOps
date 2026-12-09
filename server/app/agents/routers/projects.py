"""Projects API — port of claudecodeui modules/projects/projects.routes.ts.

Reads the projects/sessions metadata tables (kept in sync with Claude's native
JSONL transcripts) and returns the provider-bucketed shape the sidebar expects.

NOTE: the Node version runs ``synchronizeSessions()`` before listing to refresh
the DB from ``~/.claude/projects``. During dogfood the still-running Node
service keeps that DB fresh, so we skip sync here; porting the synchronizer for
self-sufficiency is tracked for before P9 cutover.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from app.agents.routers._actor import bind_actor
from app.agents.project_service import (
    _DEFAULT_PAGE,
    CreateProjectBody,
    MigrateStarsBody,
    RenameBody,
)


from app.agents import project_service as _svc

router = APIRouter(dependencies=[Depends(bind_actor)])


@router.get("")
async def list_projects() -> list:
    return await _svc.list_projects()


@router.get("/archived")
async def list_archived_projects() -> dict:
    return await _svc.list_archived_projects()


@router.get("/{project_id}/sessions")
async def project_sessions(
    project_id: str,
    limit: int = Query(_DEFAULT_PAGE, ge=0),
    offset: int = Query(0, ge=0),
) -> dict:
    return await _svc.project_sessions(project_id=project_id, limit=limit, offset=offset)


@router.post("/create-project")
async def create_project(body: CreateProjectBody) -> dict:
    return await _svc.create_project(body=body)


@router.post("/deep-analysis-workspace")
async def deep_analysis_workspace() -> dict:
    """Ensure the dedicated, reusable workspace used by the market-research
    "深入分析" handoff exists, and return it.

    Idempotent: reuses the existing project (reactivating it if archived)
    instead of erroring on conflict, so every handoff lands in one tidy place
    rather than polluting the user's real repos.

    NOTE: this is a fixed, server-controlled path (a dedicated subdir of the
    service home), not user input, so it deliberately skips the
    `_validate_workspace_path` guard — that guard rejects anything under home
    on deployments where home itself is a "system" dir (e.g. /root), which
    would otherwise make this workspace impossible to create.
    """
    return await _svc.deep_analysis_workspace()


@router.post("/migrate-legacy-stars")
async def migrate_legacy_stars(body: MigrateStarsBody) -> dict:
    return await _svc.migrate_legacy_stars(body=body)


@router.put("/{project_id}/rename")
async def rename_project(project_id: str, body: RenameBody) -> dict:
    return await _svc.rename_project(project_id=project_id, body=body)


@router.get("/clone-progress")
async def clone_progress():
    """GitHub-import (clone a repo into a workspace) was retired in the native
    rewrite. Return a graceful SSE 'disabled' message instead of 404."""
    from fastapi.responses import StreamingResponse
    import json as _json

    def gen():
        yield ("data: " + _json.dumps({
            "type": "error",
            "message": "GitHub 导入已停用。请在本地 git clone 后,用「新建项目」打开该目录。",
        }) + "\n\n")

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


@router.get("/{project_id}/taskmaster")
async def project_taskmaster(project_id: str) -> dict:
    return await _svc.project_taskmaster(project_id=project_id)


@router.get("/{project_id}/sessions/{session_id}/token-usage")
async def token_usage(project_id: str, session_id: str, provider: str = Query("claude")) -> dict:
    """Context-window token usage from the latest assistant message of a
    session transcript. Port of the claude branch in index.js token-usage."""
    return await _svc.token_usage(project_id=project_id, session_id=session_id, provider=provider)


@router.post("/{project_id}/toggle-star")
async def toggle_star(project_id: str) -> dict:
    return await _svc.toggle_star(project_id=project_id)


@router.post("/{project_id}/restore")
async def restore_project(project_id: str) -> dict:
    return await _svc.restore_project(project_id=project_id)


@router.delete("/{project_id}")
async def delete_project(project_id: str, force: bool = Query(False)) -> dict:
    return await _svc.delete_project(project_id=project_id, force=force)
