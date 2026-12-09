"""Skill Studio HTTP API.

All endpoints require an authenticated session via ``require_user``. Path
components come in through ``{name:path}`` so forward slashes (e.g.
``research/arxiv``) travel transparently; every path is validated inside
the service layer before any filesystem access.

This file is intentionally thin — heavy lifting lives in
``app.services.*``. The router's job is request parsing and response
shaping only.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from app.core.security import require_user
from app.services import skill_repo
from app.services import agent_skills
from app.services import snapshot as snapshot_svc
from app.services import git_import
from app.services import studio_audit
from app.services import trash as trash_svc
# ---------------------------------------------------------------------------
# Studio settings
# ---------------------------------------------------------------------------


from app.services.skill_studio import (
    StatsResponse,
    ListResponse,
    FileContentResponse,
    CreateSkillBody,
    UpdateSkillBody,
    WriteFileBody,
    RenameBody,
    OkResponse,
    CreateSnapshotBody,
    RestoreSnapshotBody,
    TrashRestoreBody,
    _load_settings,
    UpdateSettingsBody,
    GenerateFromIdeaBody,
    GenerateFromIdeaResponse,
    ArchitectGeneratedResponse,
    ArchitectPlanBody,
    ArchitectPlanResponse,
    ArchitectGenerateBody,
    ArchitectOneshotBody,
)


from app.services import skill_studio as _svc

router = APIRouter(dependencies=[Depends(require_user)])


# ---------------------------------------------------------------------------
# GET /api/skill/stats
# ---------------------------------------------------------------------------


@router.get("/stats", response_model=StatsResponse)
def get_stats() -> StatsResponse:
    """Overview: total count, bytes, category histogram, recently edited top 5."""
    return _svc.get_stats()


# ---------------------------------------------------------------------------
# GET /api/skill/list
# ---------------------------------------------------------------------------


@router.get("/list", response_model=ListResponse)
def list_skills_route(
    q: str | None = Query(None, description="filter by name substring (case-insensitive)"),
    category: str | None = Query(None, description="exact category match"),
    limit: int = Query(500, ge=1, le=2000),
) -> ListResponse:
    """List skills, optionally filtered. Ordering: most recently edited first."""
    return _svc.list_skills_route(q=q, category=category, limit=limit)


# ---------------------------------------------------------------------------
# GET /api/skill/{name:path}
# ---------------------------------------------------------------------------


@router.get("/item/{name:path}", response_model=skill_repo.SkillDetail)
def get_skill_route(name: str) -> skill_repo.SkillDetail:
    """Fetch a single skill's full detail (frontmatter + body + linked files)."""
    return skill_repo.get_skill(name)


@router.get("/file/{name:path}", response_model=FileContentResponse)
def get_skill_file(
    name: str,
    path: str = Query(..., description="path relative to the skill directory"),
) -> FileContentResponse:
    """Read a file inside a skill. Binary files return a placeholder body."""
    return _svc.get_skill_file(name=name, path=path)


@router.post("/item", response_model=skill_repo.SkillMeta, status_code=201)
def create_skill_route(
    body: CreateSkillBody,
    user: str = Depends(require_user),
) -> skill_repo.SkillMeta:
    """Create a new skill. 409 if the name already exists."""
    return _svc.create_skill_route(body=body, user=user)


@router.put("/item/{name:path}", response_model=skill_repo.SkillMeta)
def update_skill_route(
    name: str,
    body: UpdateSkillBody,
    user: str = Depends(require_user),
) -> skill_repo.SkillMeta:
    """Overwrite SKILL.md frontmatter + body. No implicit snapshot — the UI
    calls the snapshot endpoint explicitly when the user asks."""
    return _svc.update_skill_route(name=name, body=body, user=user)


@router.post("/item/{name:path}/rename", response_model=skill_repo.SkillMeta)
def rename_skill_route(
    name: str,
    body: RenameBody,
    user: str = Depends(require_user),
) -> skill_repo.SkillMeta:
    """Rename a skill dir (may also move across categories)."""
    return _svc.rename_skill_route(name=name, body=body, user=user)


@router.delete("/item/{name:path}", response_model=trash_svc.TrashEntry)
def delete_skill_route(
    name: str,
    user: str = Depends(require_user),
) -> trash_svc.TrashEntry:
    """Delete (trash) a skill. 7-day recoverable window."""
    return _svc.delete_skill_route(name=name, user=user)


# ---------------------------------------------------------------------------
# File write / delete (for references/templates/scripts)
# ---------------------------------------------------------------------------


@router.put("/file/{name:path}", response_model=skill_repo.FileEntry)
def write_skill_file(
    name: str,
    body: WriteFileBody,
    user: str = Depends(require_user),
) -> skill_repo.FileEntry:
    """Create or overwrite a file inside a skill (NOT SKILL.md)."""
    return _svc.write_skill_file(name=name, body=body, user=user)


@router.delete("/file/{name:path}", response_model=OkResponse)
def delete_skill_file(
    name: str,
    path: str = Query(..., description="relative path inside the skill dir"),
    user: str = Depends(require_user),
) -> OkResponse:
    """Delete a non-SKILL.md file inside a skill."""
    return _svc.delete_skill_file(name=name, path=path, user=user)


@router.post("/snapshots", response_model=snapshot_svc.SnapshotMeta, status_code=201)
def create_snapshot_route(
    body: CreateSnapshotBody,
    user: str = Depends(require_user),
) -> snapshot_svc.SnapshotMeta:
    """Freeze the current state of a skill. Retention prune runs automatically."""
    return _svc.create_snapshot_route(body=body, user=user)


@router.get("/snapshots", response_model=list[snapshot_svc.SnapshotMeta])
def list_snapshots_route(
    name: str = Query(..., description="skill name"),
) -> list[snapshot_svc.SnapshotMeta]:
    return snapshot_svc.list_snapshots(name)


@router.get(
    "/snapshots/{snapshot_id}/diff",
    response_model=snapshot_svc.SnapshotDiff,
)
def diff_snapshot_route(
    snapshot_id: str,
    name: str = Query(..., description="skill name"),
    file: str | None = Query(None, description="limit diff to a single file"),
) -> snapshot_svc.SnapshotDiff:
    return snapshot_svc.diff_snapshot(name, snapshot_id, only_path=file)


@router.post("/snapshots/{snapshot_id}/restore", response_model=dict)
def restore_snapshot_route(
    snapshot_id: str,
    body: RestoreSnapshotBody,
    user: str = Depends(require_user),
) -> dict:
    """Roll the skill back to a snapshot. A pre-restore snapshot is taken
    first so the user can undo the undo."""
    return _svc.restore_snapshot_route(snapshot_id=snapshot_id, body=body, user=user)


@router.delete("/snapshots/{snapshot_id}", response_model=OkResponse)
def delete_snapshot_route(
    snapshot_id: str,
    name: str = Query(..., description="skill name"),
    user: str = Depends(require_user),
) -> OkResponse:
    return _svc.delete_snapshot_route(snapshot_id=snapshot_id, name=name, user=user)


# ---------------------------------------------------------------------------
# GitHub import
# ---------------------------------------------------------------------------


@router.post(
    "/import/github",
    response_model=git_import.GitHubImportResult,
    status_code=201,
)
def import_github_route(
    body: git_import.GitHubImportRequest,
    user: str = Depends(require_user),
) -> git_import.GitHubImportResult:
    """Import a skill from a public GitHub repository via tarball."""
    return _svc.import_github_route(body=body, user=user)


@router.get("/trash", response_model=list[trash_svc.TrashEntry])
def list_trash_route() -> list[trash_svc.TrashEntry]:
    return trash_svc.list_trash()


@router.post("/trash/{trash_id}/restore", response_model=OkResponse)
def restore_trash_route(
    trash_id: str,
    body: TrashRestoreBody | None = None,
    user: str = Depends(require_user),
) -> OkResponse:
    return _svc.restore_trash_route(trash_id=trash_id, user=user, body=body)


@router.delete("/trash/{trash_id}", response_model=OkResponse)
def delete_trash_route(
    trash_id: str,
    user: str = Depends(require_user),
) -> OkResponse:
    return _svc.delete_trash_route(trash_id=trash_id, user=user)


# ---------------------------------------------------------------------------
# Audit log tail
# ---------------------------------------------------------------------------


@router.get("/audit", response_model=list[dict])
def audit_tail_route(
    limit: int = Query(100, ge=1, le=500),
) -> list[dict]:
    return studio_audit.tail(limit=limit)


@router.get("/settings", response_model=dict)
def get_settings_route() -> dict:
    return _load_settings()


@router.put("/settings", response_model=dict)
def put_settings_route(
    body: UpdateSettingsBody,
    user: str = Depends(require_user),
) -> dict:
    return _svc.put_settings_route(body=body, user=user)


@router.post("/generate-from-idea", response_model=GenerateFromIdeaResponse)
async def generate_from_idea(
    body: GenerateFromIdeaBody,
    user: str = Depends(require_user),
) -> GenerateFromIdeaResponse:
    """Use AI to generate a complete SKILL.md from a one-sentence idea."""
    return await _svc.generate_from_idea(body=body, user=user)


@router.post("/architect/plan", response_model=ArchitectPlanResponse)
async def architect_plan(body: ArchitectPlanBody) -> ArchitectPlanResponse:
    """Rigorous mode phase 1: understand → (clarify?) → plan → review → optimize."""
    return await _svc.architect_plan(body=body)


@router.post("/architect/generate", response_model=ArchitectGeneratedResponse)
async def architect_generate(body: ArchitectGenerateBody) -> ArchitectGeneratedResponse:
    """Rigorous mode phase 2: render the confirmed plan into a validated SKILL.md."""
    return await _svc.architect_generate(body=body)


@router.post("/architect/oneshot", response_model=ArchitectGeneratedResponse)
async def architect_oneshot(body: ArchitectOneshotBody) -> ArchitectGeneratedResponse:
    """Fast mode: run the whole pipeline end-to-end in one request."""
    return await _svc.architect_oneshot(body=body)


@router.get("/architect/prompts", response_model=dict)
def architect_prompts() -> dict:
    """Return the editable stage prompts (seeding defaults on first access)."""
    return _svc.architect_prompts()


# ---------------------------------------------------------------------------
# Agent 技能库同步
# ---------------------------------------------------------------------------


@router.get("/agent-sync", response_model=dict)
def agent_skills_status() -> dict:
    """技能库有没有挂给 IvyeaAgent（挂上的技能任务台才能自动匹配到）。"""
    return agent_skills.status()


@router.post("/agent-sync", response_model=dict)
def agent_skills_register(user: str = Depends(require_user)) -> dict:
    """重新把技能库挂给 IvyeaAgent。

    正常情况下开机自动挂好，**技能改完立即生效、不需要同步**。这个入口是给
    "手工动过 agent 的 settings.json"之后重新挂上用的，幂等。
    """
    return _svc.agent_skills_register(user=user)
