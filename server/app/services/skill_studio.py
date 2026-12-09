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

from app.core.errors import ServiceError
import re
import logging
from typing import Any
from pydantic import BaseModel, Field
from app.services import skill_repo
from app.services import agent_skills
from app.services import snapshot as snapshot_svc
from app.services import git_import
from app.services import studio_audit
from app.services import trash as trash_svc
# ---------------------------------------------------------------------------
# Studio settings
# ---------------------------------------------------------------------------


import json
from app.core.skill_paths import SETTINGS_FILE


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class StatsResponse(BaseModel):
    total_skills: int
    total_size_bytes: int
    categories: dict[str, int]         # category → count
    recently_edited: list[skill_repo.SkillMeta]


class ListResponse(BaseModel):
    skills: list[skill_repo.SkillMeta]
    total: int


class FileContentResponse(BaseModel):
    skill_name: str
    path: str                           # relative to the skill dir
    content: str
    size: int
    is_binary: bool


# ---------------------------------------------------------------------------
# GET /api/skill/file/{name:path}?path=references/notes.md
# ---------------------------------------------------------------------------

# Use a distinct /file/ prefix so the path param doesn't collide with /item/.
# Putting the relative file path in a query string keeps FastAPI's path
# grammar simple and lets us reuse validate_skill_name untouched.


_MAX_FILE_READ_BYTES = 2 * 1024 * 1024  # 2 MB — editor would choke anyway


# ---------------------------------------------------------------------------
# Write endpoints
# ---------------------------------------------------------------------------


class CreateSkillBody(BaseModel):
    name: str = Field(..., description="forward-slash skill name, e.g. 'research/arxiv'")
    description: str | None = None
    body: str = Field("", description="SKILL.md body (below the frontmatter)")
    frontmatter_extras: dict[str, Any] | None = Field(
        None, description="optional extra frontmatter keys (name is always overridden)"
    )


class UpdateSkillBody(BaseModel):
    frontmatter: dict[str, Any] = Field(..., description="complete frontmatter dict to serialize")
    body: str = Field(..., description="SKILL.md body below the frontmatter")


class WriteFileBody(BaseModel):
    path: str = Field(..., description="relative path inside the skill dir")
    content: str = Field(..., description="UTF-8 file content (max 2 MB)")


class RenameBody(BaseModel):
    new_name: str = Field(..., description="target skill name (may include '/')")


class OkResponse(BaseModel):
    ok: bool = True


# ---------------------------------------------------------------------------
# Snapshots
#
# NOTE on URL shape: we cannot use ``/snapshot/{name:path}/{snapshot_id}/...``
# because the ``{name:path}`` converter is greedy and swallows the
# snapshot_id and action segments. So snapshot endpoints take ``name`` as
# a query parameter and keep the snapshot_id/action in the path instead.
# ---------------------------------------------------------------------------


class CreateSnapshotBody(BaseModel):
    name: str = Field(..., description="skill name")
    label: str | None = Field(None, description="optional human label")


class RestoreSnapshotBody(BaseModel):
    name: str = Field(..., description="skill name")


# ---------------------------------------------------------------------------
# Trash (recycle bin)
# ---------------------------------------------------------------------------


class TrashRestoreBody(BaseModel):
    target_name: str | None = Field(
        None, description="optional new name if original is taken"
    )

logger = logging.getLogger("ivyea.services.skill_studio")


_DEFAULT_SETTINGS: dict[str, Any] = {
    "snapshot_retention": 20,          # keep N per-skill snapshots
    "trash_ttl_days": 7,
    "autosave_debounce_ms": 600,
    "theme": "dark",
}


def _load_settings() -> dict[str, Any]:
    if not SETTINGS_FILE.is_file():
        return dict(_DEFAULT_SETTINGS)
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(_DEFAULT_SETTINGS)
    merged = dict(_DEFAULT_SETTINGS)
    if isinstance(data, dict):
        merged.update({k: v for k, v in data.items() if k in _DEFAULT_SETTINGS})
    return merged


def _save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    merged = _load_settings()
    # Only accept known keys to keep the surface area small and prevent
    # arbitrary-write attempts via JSON injection.
    for k, v in (payload or {}).items():
        if k not in _DEFAULT_SETTINGS:
            continue
        merged[k] = v
    SETTINGS_FILE.write_text(
        json.dumps(merged, indent=2, sort_keys=True), encoding="utf-8"
    )
    return merged


class UpdateSettingsBody(BaseModel):
    snapshot_retention: int | None = Field(None, ge=1, le=200)
    trash_ttl_days: int | None = Field(None, ge=1, le=365)
    autosave_debounce_ms: int | None = Field(None, ge=100, le=10_000)
    theme: str | None = Field(None, pattern=r"^(dark|light)$")


# ---------------------------------------------------------------------------
# Generate Skill from Idea (AI-powered)
# ---------------------------------------------------------------------------

class GenerateFromIdeaBody(BaseModel):
    idea: str = Field(..., min_length=2, description="一句话描述你的想法")
    category: str | None = Field(None, description="目标分类，如 amazon/research")
    ref_skill: str | None = Field(None, description="参考 Skill 名称（可选）")


class GenerateFromIdeaResponse(BaseModel):
    name: str
    category: str | None
    frontmatter: dict
    body: str
    preview: str  # full SKILL.md content for preview


# ---------------------------------------------------------------------------
# Skill Architect — rigorous multi-stage generation pipeline
#
# Replaces the single-shot generate_from_idea above with a staged pipeline
# (understand → plan → review → optimize → render → validate+repair). Heavy
# lifting lives in app.services.skill_architect; this is request shaping only.
# ---------------------------------------------------------------------------


class ArchitectValidation(BaseModel):
    ok: bool
    attempts: int = 0
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ArchitectGeneratedResponse(GenerateFromIdeaResponse):
    """Generated skill plus self-check results."""
    validation: ArchitectValidation
    plan: dict | None = None


class ArchitectPlanBody(BaseModel):
    idea: str = Field(..., min_length=2, description="一句话描述你的想法")
    category: str | None = None
    ref_skill: str | None = None
    clarifications: dict[str, str] | None = Field(
        None, description="用户对澄清问题的回答：{question: answer}"
    )


class ArchitectPlanResponse(BaseModel):
    stage: str                       # "clarify" | "plan"
    clarifications: list[dict] | None = None
    understanding: dict | None = None
    plan: dict | None = None
    review: dict | None = None


class ArchitectGenerateBody(BaseModel):
    plan: dict = Field(..., description="确认后的方案对象")


class ArchitectOneshotBody(BaseModel):
    idea: str = Field(..., min_length=2)
    category: str | None = None
    ref_skill: str | None = None


# ── 路由用的业务入口（路由函数体原样下沉）──────────────────────────────

def get_stats() -> StatsResponse:
    """Overview: total count, bytes, category histogram, recently edited top 5."""
    metas = skill_repo.list_skills()
    total_bytes = sum(m.size_bytes for m in metas)

    cats: dict[str, int] = {}
    for m in metas:
        key = m.category or "(uncategorized)"
        cats[key] = cats.get(key, 0) + 1

    return StatsResponse(
        total_skills=len(metas),
        total_size_bytes=total_bytes,
        categories=dict(sorted(cats.items(), key=lambda kv: (-kv[1], kv[0]))),
        recently_edited=metas[:5],
    )


def list_skills_route(q: str | None = None, category: str | None = None, limit: int = 500) -> ListResponse:
    """List skills, optionally filtered. Ordering: most recently edited first."""
    metas = skill_repo.list_skills()

    if q:
        needle = q.lower()
        metas = [m for m in metas if needle in m.name.lower()
                 or (m.description and needle in m.description.lower())
                 or (m.description_zh and needle in m.description_zh.lower())]
    if category:
        metas = [m for m in metas if (m.category or "") == category]

    return ListResponse(skills=metas[:limit], total=len(metas))


def get_skill_file(name: str, path: str) -> FileContentResponse:
    """Read a file inside a skill. Binary files return a placeholder body."""
    target = skill_repo._safe_path(name, path)
    if not target.is_file():
        raise ServiceError(404, f"file not found: {path}")

    try:
        size = target.stat().st_size
    except OSError as e:
        raise ServiceError(500, f"stat failed: {e}") from e

    if size > _MAX_FILE_READ_BYTES:
        raise ServiceError(
            413,
            f"file too large to open in editor: {size} bytes "
            f"(> {_MAX_FILE_READ_BYTES} limit)",
        )

    try:
        with target.open("rb") as f:
            raw = f.read()
    except OSError as e:
        raise ServiceError(500, f"read failed: {e}") from e

    is_binary = b"\x00" in raw[:8192]
    if is_binary:
        return FileContentResponse(
            skill_name=name,
            path=path,
            content="[binary file — not displayable]",
            size=size,
            is_binary=True,
        )
    return FileContentResponse(
        skill_name=name,
        path=path,
        content=raw.decode("utf-8", errors="replace"),
        size=size,
        is_binary=False,
    )


def create_skill_route(body: CreateSkillBody, user: str) -> skill_repo.SkillMeta:
    """Create a new skill. 409 if the name already exists."""
    meta = skill_repo.create_skill(
        name=body.name,
        description=body.description,
        body=body.body,
        frontmatter_extras=body.frontmatter_extras,
    )
    studio_audit.record(
        "skill.create", actor=user, skill_name=body.name,
        details={"description": body.description or ""},
    )
    return meta


def update_skill_route(name: str, body: UpdateSkillBody, user: str) -> skill_repo.SkillMeta:
    """Overwrite SKILL.md frontmatter + body. No implicit snapshot — the UI
    calls the snapshot endpoint explicitly when the user asks."""
    meta = skill_repo.update_skill_md(name, body.frontmatter, body.body)
    studio_audit.record(
        "skill.update", actor=user, skill_name=name,
        details={"body_bytes": len(body.body or "")},
    )
    return meta


def rename_skill_route(name: str, body: RenameBody, user: str) -> skill_repo.SkillMeta:
    """Rename a skill dir (may also move across categories)."""
    meta = skill_repo.rename_skill(name, body.new_name)
    studio_audit.record(
        "skill.rename", actor=user, skill_name=name,
        details={"new_name": body.new_name},
    )
    return meta


def delete_skill_route(name: str, user: str) -> trash_svc.TrashEntry:
    """Delete (trash) a skill. 7-day recoverable window."""
    entry = trash_svc.trash_skill(name)
    studio_audit.record(
        "skill.delete", actor=user, skill_name=name,
        details={"trash_id": entry.id},
    )
    return entry


def write_skill_file(name: str, body: WriteFileBody, user: str) -> skill_repo.FileEntry:
    """Create or overwrite a file inside a skill (NOT SKILL.md)."""
    entry = skill_repo.write_file(name, body.path, body.content)
    studio_audit.record(
        "skill.file_write", actor=user, skill_name=name,
        details={"path": body.path, "size": entry.size},
    )
    return entry


def delete_skill_file(name: str, path: str, user: str) -> OkResponse:
    """Delete a non-SKILL.md file inside a skill."""
    skill_repo.delete_file(name, path)
    studio_audit.record(
        "skill.file_delete", actor=user, skill_name=name,
        details={"path": path},
    )
    return OkResponse()


def create_snapshot_route(body: CreateSnapshotBody, user: str) -> snapshot_svc.SnapshotMeta:
    """Freeze the current state of a skill. Retention prune runs automatically."""
    meta = snapshot_svc.create_snapshot(body.name, label=body.label)
    studio_audit.record(
        "snapshot.create", actor=user, skill_name=body.name,
        details={"snapshot_id": meta.id, "label": meta.label},
    )
    return meta


def restore_snapshot_route(snapshot_id: str, body: RestoreSnapshotBody, user: str) -> dict:
    """Roll the skill back to a snapshot. A pre-restore snapshot is taken
    first so the user can undo the undo."""
    result = snapshot_svc.restore_snapshot(
        body.name, snapshot_id, create_pre_restore_snapshot=True
    )
    studio_audit.record(
        "snapshot.restore", actor=user, skill_name=body.name,
        details=result,
    )
    return result


def delete_snapshot_route(snapshot_id: str, name: str, user: str) -> OkResponse:
    snapshot_svc.delete_snapshot(name, snapshot_id)
    studio_audit.record(
        "snapshot.delete", actor=user, skill_name=name,
        details={"snapshot_id": snapshot_id},
    )
    return OkResponse()


def import_github_route(body: git_import.GitHubImportRequest, user: str) -> git_import.GitHubImportResult:
    """Import a skill from a public GitHub repository via tarball."""
    result = git_import.import_from_github(body)
    studio_audit.record(
        "import.github", actor=user, skill_name=result.imported_name,
        details={
            "source_url": result.source_url,
            "branch": result.branch,
            "snapshot_id": result.snapshot_id,
        },
    )
    return result


def restore_trash_route(trash_id: str, user: str, body: TrashRestoreBody | None = None) -> OkResponse:
    target = body.target_name if body else None
    restored = trash_svc.restore_from_trash(trash_id, target_name=target)
    studio_audit.record(
        "skill.restore_trash", actor=user, skill_name=restored,
        details={"trash_id": trash_id},
    )
    return OkResponse()


def delete_trash_route(trash_id: str, user: str) -> OkResponse:
    trash_svc.delete_permanently(trash_id)
    studio_audit.record(
        "trash.purge", actor=user, skill_name=None,
        details={"trash_id": trash_id, "scope": "single"},
    )
    return OkResponse()


def put_settings_route(body: UpdateSettingsBody, user: str) -> dict:
    payload = {k: v for k, v in body.model_dump().items() if v is not None}
    merged = _save_settings(payload)
    studio_audit.record(
        "settings.update", actor=user, skill_name=None,
        details={"keys": list(payload.keys())},
    )
    return merged


async def generate_from_idea(body: GenerateFromIdeaBody, user: str) -> GenerateFromIdeaResponse:
    """Use AI to generate a complete SKILL.md from a one-sentence idea."""
    from app.services import ai_synthesis_service

    ref_context = ""
    if body.ref_skill:
        try:
            ref = skill_repo.get_skill(body.ref_skill)
            ref_context = f"\n\n参考 Skill（{body.ref_skill}）的结构：\n---\n{ref.content_body[:2000]}\n---"
        except Exception:
            logger.debug("skill_repo.get_skill 失败（旁路，已忽略）", exc_info=True)

    prompt = f"""你是一位 Hermes Skill 编写专家。用户描述了一个需求，请帮他**编写**一份完整的 SKILL.md。

【重要】你现在的任务是"写说明书"，不是"执行任务"。
- 不要现在去抓取任何数据、不要调用任何工具、不要要求用户提供真实 ASIN 或关键词。
- 你只需写出这份 SKILL.md 文档——它描述这个 Skill 将来被运行时该怎么做。
- 运行环境里有这些 MCP 工具可供该 Skill 使用（写步骤时可引用它们）：
  · Sorftime（`mcp_sorftime_*`）：关键词详情/趋势、商品报告/流量词/评论、类目报告等
  · SIF（`mcp_sif_*`）：关键词竞争、竞品关键词信号、流量异常
  · 卖家精灵 SellerSprite（`mcp_sellersprite_*`）：关键词流量、ASIN 关键词、竞品词分析
  真实抓数据是 Skill **被运行时**才发生的事，由用户在工具页填入真实参数后触发。

用户需求：{body.idea}
{f"目标分类：{body.category}" if body.category else "请自行判断最合适的分类。"}
{ref_context}

请生成一个标准的 Hermes SKILL.md，包含：

1. YAML frontmatter（--- 包裹）：
   - name: skill 名称（小写+连字符）
   - description: 一句话英文描述
   - description_zh: 一句话中文描述
   - category: 分类路径
   - icon: 一个合适的 emoji 图标
   - inputs: 该 Skill 运行时需要用户填的参数（数组，每项含 name/label/type/required），
     例如抓评论类通常需要 asin、marketplace 等。

2. Markdown body：
   - 简要说明这个 Skill 的用途和使用场景
   - 具体步骤（numbered steps）：明确每步该调哪个 MCP 工具、传什么参数（用 {{{{param}}}} 引用 inputs）
   - 输出/报告的结构
   - 注意事项 / pitfalls

只输出 SKILL.md 的完整内容（从 --- 开始），不要加其他解释。"""

    # Plain text-only generation: we want the model to WRITE a SKILL.md, not
    # execute it. synthesize_native() would inject sorftime tool-calling and
    # try to fetch market data — wrong for authoring. generate_text has no tools.
    try:
        full_text = (await ai_synthesis_service.generate_text(prompt)).strip()
    except Exception as exc:
        raise ServiceError(502, f"AI 生成失败: {exc}")
    if not full_text:
        raise ServiceError(502, "AI 生成失败: 返回空内容")

    # Extract SKILL.md from markdown code block if wrapped
    if "```" in full_text:
        m = re.search(r'```(?:markdown|md)?\s*\n(.*?)```', full_text, re.DOTALL)
        if m:
            full_text = m.group(1).strip()

    # Parse the generated SKILL.md
    fm, body_text = skill_repo._parse_skill_md(full_text)

    # Derive name
    name = fm.get("name", "")
    if not name:
        # Generate from idea
        name = re.sub(r'[^a-z0-9]+', '-', body.idea.lower())[:40].strip('-')
        if not name:
            name = "generated-skill"
    # Ensure valid segment
    if not skill_repo._SEGMENT_RE.match(name):
        name = re.sub(r'[^a-z0-9_-]', '', name.lower())[:40]
        if not name or not skill_repo._SEGMENT_RE.match(name):
            name = "generated-skill"

    category = body.category or fm.get("category", "")
    # Fallback auto-categorization when neither the user nor the AI set one:
    # map keywords in the idea to a sensible top-level category so the skill
    # doesn't land in "(未分类)".
    if not category:
        idea_l = body.idea.lower()
        _CAT_RULES = [
            ("amazon/reviews",   ["评论", "review", "差评", "好评", "口碑"]),
            ("amazon/ads",       ["广告", "投放", "ad ", "ppc", "acos", "竞价", "出价"]),
            ("amazon/listing",   ["listing", "标题", "五点", "描述", "文案", "a+", "卖点"]),
            ("amazon/keywords",  ["关键词", "keyword", "搜索量", "长尾"]),
            ("amazon/competitor",["竞品", "对手", "competitor", "对比"]),
            ("amazon/market",    ["市场", "选品", "类目", "趋势", "market", "调研"]),
            ("amazon",           ["asin", "亚马逊", "amazon", "产品", "商品"]),
        ]
        for cat, kws in _CAT_RULES:
            if any(k in idea_l for k in kws):
                category = cat
                break

    # Keep frontmatter's category in sync so the saved SKILL.md carries it.
    if category:
        fm["category"] = category

    return GenerateFromIdeaResponse(
        name=name,
        category=category or None,
        frontmatter=fm,
        body=body_text,
        preview=full_text,
    )


async def architect_plan(body: ArchitectPlanBody) -> ArchitectPlanResponse:
    """Rigorous mode phase 1: understand → (clarify?) → plan → review → optimize."""
    from app.services import skill_architect
    try:
        result = await skill_architect.run_plan(
            body.idea.strip(), body.category or None,
            body.ref_skill or None, body.clarifications,
        )
    except Exception as exc:  # noqa: BLE001
        raise ServiceError(502, f"方案生成失败: {exc}")
    return ArchitectPlanResponse(**result)


async def architect_generate(body: ArchitectGenerateBody) -> ArchitectGeneratedResponse:
    """Rigorous mode phase 2: render the confirmed plan into a validated SKILL.md."""
    from app.services import skill_architect
    if not body.plan or not isinstance(body.plan, dict):
        raise ServiceError(400, "plan 不能为空")
    try:
        result = await skill_architect.generate_and_validate(body.plan)
    except Exception as exc:  # noqa: BLE001
        raise ServiceError(502, f"生成失败: {exc}")
    return ArchitectGeneratedResponse(**result)


async def architect_oneshot(body: ArchitectOneshotBody) -> ArchitectGeneratedResponse:
    """Fast mode: run the whole pipeline end-to-end in one request."""
    from app.services import skill_architect
    try:
        result = await skill_architect.run_oneshot(
            body.idea.strip(), body.category or None, body.ref_skill or None,
        )
    except Exception as exc:  # noqa: BLE001
        raise ServiceError(502, f"生成失败: {exc}")
    return ArchitectGeneratedResponse(**result)


def architect_prompts() -> dict:
    """Return the editable stage prompts (seeding defaults on first access)."""
    from app.services import skill_architect
    return skill_architect.list_prompts()


def agent_skills_register(user: str) -> dict:
    """重新把技能库挂给 IvyeaAgent。

    正常情况下开机自动挂好，**技能改完立即生效、不需要同步**。这个入口是给
    "手工动过 agent 的 settings.json"之后重新挂上用的，幂等。
    """
    res = agent_skills.register_roots()
    studio_audit.record(
        "skill.agent_mount", actor=user, skill_name="",
        details={"changed": res.get("changed"), "roots": res.get("roots")},
    )
    return {**res, **agent_skills.status()}
