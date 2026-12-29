"""共享层的工具清单：所有 Agent 通过 ops 的 MCP 用的是同一份知识、记忆、技能和数据。

为什么放在 ops 而不是每家各配一套
--------------------------------
- **换 Agent 不丢东西**：记忆、知识库存在 IvyeaAgent 的库里，技能在 Skill 中心目录里，
  数据源的密钥在 ops 的配置里。各家 Agent 只拿到一个本机令牌，通过这里读写同一份 ——
  在 Claude 里记下的一条，切到 Codex 照样查得到。
- **密钥不出 ops**：Sorftime / 卖家精灵这些 key 不下发给任何一家 Agent 的配置文件。
- **一处登记**：加一个工具只改这里，五家同时有。

以前这些工具写在路由文件里（违反分层：路由只该收参、调服务、回响应），2026-12-09 搬到这里。

每个工具：``description`` 给模型看，``scope`` 是令牌要有的权限（read / write），
``handler(args) -> 任意可 JSON 化的值``。出错抛异常，由 :func:`call` 统一变成 MCP 的错误结果。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from app.services.tool_outcome import HINTS, exception_code, safe_detail

logger = logging.getLogger("ivyea.services.shared_layer.tools")

Handler = Callable[[dict], Awaitable[Any]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict
    scope: str
    handler: Handler
    #: 分组，界面按组展示「这家 Agent 共享了什么」
    group: str


def _schema(props: Optional[dict] = None, required: Optional[list] = None) -> dict:
    return {"type": "object", "properties": props or {}, "required": required or [],
            "additionalProperties": False}


def _int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(n, hi))


# ── 基础 ──────────────────────────────────────────────────────────────────

async def _health(_args: dict) -> Any:
    from app.core.version import app_version
    from app.services import skill_market
    return {"version": app_version(), "skill_market_enabled": skill_market.market_enabled()}


async def _ads_findings(args: dict) -> Any:
    from app.services.ad_audit import get_job
    job = get_job(str(args.get("job_id") or ""))
    if not job:
        raise LookupError("没有这个广告审计任务")
    # get_job 已经把结论归一成 FindingList：带证据、带护栏，不是一段散文
    return {"status": job.get("status"), "findings": job.get("findings", {})}


# ── 知识库（存放在 IvyeaAgent） ─────────────────────────────────────────────

async def _knowledge_search(args: dict) -> Any:
    from app.services import ivyea_agent_service as ia
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("query 不能为空")
    return await asyncio.to_thread(ia.knowledge_search, query, _int(args.get("limit"), 8, 1, 20))


async def _knowledge_card(args: dict) -> Any:
    from app.services import ivyea_agent_service as ia
    card_id = str(args.get("card_id") or "").strip()
    if not card_id:
        raise ValueError("card_id 不能为空")
    return await asyncio.to_thread(ia.knowledge_card, card_id)


# ── 记忆（存放在 IvyeaAgent，所有 Agent 共用一份） ───────────────────────────

_WORD = re.compile(r"[A-Za-z0-9_]+|[一-鿿]")


def _terms(text: str) -> set[str]:
    """中英混排的粗分词：英文按词、中文按字二元组。记忆就几百条，不值得上检索引擎。"""
    tokens = _WORD.findall((text or "").lower())
    out = {t for t in tokens if len(t) > 1 and not re.match(r"[一-鿿]", t)}
    han = [t for t in tokens if re.match(r"[一-鿿]", t)]
    out.update(a + b for a, b in zip(han, han[1:]))
    return out


async def _memory_search(args: dict) -> Any:
    from app.services import ivyea_agent_service as ia
    query = str(args.get("query") or "").strip()
    limit = _int(args.get("limit"), 8, 1, 30)
    payload = await asyncio.to_thread(ia.memory_list)
    if not _valid_agent(payload, "entries"):
        return _failure(payload)
    entries = payload["entries"]
    q = _terms(query)
    scored = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        hay = _terms(" ".join(str(e.get(k) or "") for k in ("name", "description", "keywords", "category")))
        score = len(q & hay) if q else 1
        if score:
            scored.append((score, e))
    scored.sort(key=lambda p: -p[0])
    hits = [{k: e.get(k) for k in ("category", "name", "description", "keywords", "updated")}
            for _s, e in scored[:limit]]
    return {"query": query, "total": len(entries), "results": hits,
            "hint": "用 ivyea_memory_get(category, name) 读全文"}


async def _memory_get(args: dict) -> Any:
    from app.services import ivyea_agent_service as ia
    name = str(args.get("name") or "").strip()
    if not name:
        raise ValueError("name 不能为空")
    return await asyncio.to_thread(ia.memory_get, name, str(args.get("category") or "").strip())


_MEMORY_CATEGORIES = ("user", "feedback", "project", "reference", "domain")


async def _memory_save(args: dict) -> Any:
    from app.services import ivyea_agent_service as ia
    name = str(args.get("name") or "").strip()
    content = str(args.get("content") or "").strip()
    if not name or not content:
        raise ValueError("name 和 content 都不能为空")
    category = str(args.get("category") or "project").strip()
    if category not in _MEMORY_CATEGORIES:
        raise ValueError(f"category 只能是 {' / '.join(_MEMORY_CATEGORIES)}")
    for key, limit in (("name", 120), ("content", 8000), ("keywords", 300), ("description", 300)):
        if key in args and (not isinstance(args[key], str) or len(args[key].strip()) > limit):
            raise ValueError(f"{key} 必须是最多 {limit} 字的文本")
    if not isinstance(args.get("replace", False), bool):
        raise ValueError("replace 必须为布尔值")
    op = "update" if args.get("replace") else "add"
    return await asyncio.to_thread(ia.memory_write, {
        "operation": op, "name": name[:120], "content": content[:8000], "category": category,
        "description": str(args.get("description") or "").strip()[:300],
        "keywords": str(args.get("keywords") or "").strip()[:300],
    })


# ── 技能（Skill 中心的 amazon 域） ────────────────────────────────────────────

def _exposed(name: str) -> bool:
    from app.services.agent_skills import EXPOSED_DOMAINS
    return name.split("/", 1)[0] in EXPOSED_DOMAINS


async def _skills_list(args: dict) -> Any:
    from app.services import skill_repo
    query = str(args.get("query") or "").strip().lower()
    out = []
    for meta in skill_repo.list_skills():
        if not _exposed(meta.name):
            continue
        desc = meta.description_zh or meta.description or ""
        if query and query not in meta.name.lower() and query not in desc.lower():
            continue
        out.append({"name": meta.name, "description": desc[:300]})
    return {"skills": out, "hint": "用 ivyea_skill_read(name) 读完整说明书"}


async def _skill_read(args: dict) -> Any:
    from app.services import skill_repo
    name = str(args.get("name") or "").strip()
    if not _exposed(name):
        raise PermissionError("这个技能不在共享范围里（只共享 amazon 域）")
    detail = skill_repo.get_skill(name)
    return {"name": detail.name, "frontmatter": detail.frontmatter, "body": detail.content_body,
            "files": [f.path for f in detail.linked_files if not f.is_binary]}


async def _skill_file(args: dict) -> Any:
    from app.services import skill_repo
    name = str(args.get("name") or "").strip()
    rel = str(args.get("path") or "").strip()
    if not _exposed(name):
        raise PermissionError("这个技能不在共享范围里（只共享 amazon 域）")
    p = skill_repo._safe_path(name, rel)  # noqa: SLF001 —— 唯一的路径安全收口
    if not p.is_file():
        raise LookupError(f"{name} 里没有 {rel}")
    data = p.read_bytes()
    if b"\x00" in data[:4096]:
        raise ValueError("这是二进制文件，读不了")
    return {"name": name, "path": rel, "content": data[:200_000].decode("utf-8", errors="replace")}


# ── 数据源 ─────────────────────────────────────────────────────────────────

async def _keyword_research(args: dict) -> Any:
    from app.services import sorftime_service
    data, errors = await sorftime_service.keyword_pipeline(
        str(args.get("keyword") or ""), str(args.get("marketplace") or "US"))
    # errors 一起回：数据源半瘫时对面得知道哪几块缺了，别拿不完整的当完整的用
    if errors:
        code = "partial" if data else "failed"
        return {"ok": False, "error": code, "detail": HINTS[code], "data": data, "errors": safe_detail(errors)}
    return {"data": data, "errors": errors}


async def _datasource_list(_args: dict) -> Any:
    from . import datasources
    return {"sources": datasources.sources()}


async def _datasource_tools(args: dict) -> Any:
    from . import datasources
    names = [n.strip() for n in str(args.get("tool") or "").split(",") if n.strip()]
    return {"source": args.get("source"),
            **await datasources.list_tools(str(args.get("source") or ""), str(args.get("query") or ""), names or None)}


async def _datasource_call(args: dict) -> Any:
    from . import datasources
    arguments = args.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError as exc:
            raise ValueError("arguments 要是 JSON 对象") from exc
    return await datasources.call(str(args.get("source") or ""), str(args.get("tool") or ""),
                                  arguments if isinstance(arguments, dict) else {})


_TOOLS: tuple[Tool, ...] = (
    Tool("ivyea_health", "IvyeaOps 版本与集成开关状态。用于确认连接是否正常。",
         _schema(), "read", _health, "基础"),
    Tool("ivyea_ads_findings",
         "读取一次广告审计的结论：每条带证据（指标/数值/时间窗/来源）与带护栏的建议动作。job_id 来自 IvyeaOps 广告审计页。",
         _schema({"job_id": {"type": "string", "description": "广告审计任务 id"}}, ["job_id"]),
         "read", _ads_findings, "数据"),
    Tool("ivyea_knowledge_search", "检索本机亚马逊运营知识库（政策、打法、站点差异），返回带出处的条目。回答政策/规则类问题前先查这里。",
         _schema({"query": {"type": "string"}, "limit": {"type": "integer", "default": 8}}, ["query"]),
         "read", _knowledge_search, "知识库"),
    Tool("ivyea_knowledge_card", "读知识库里一张卡片的全文（card_id 来自 ivyea_knowledge_search 的结果）。",
         _schema({"card_id": {"type": "string"}}, ["card_id"]), "read", _knowledge_card, "知识库"),
    Tool("ivyea_memory_search",
         "查用户的长期记忆（偏好、要求、项目背景、以前的结论）。这份记忆所有智能体共用，开始一件事之前先查一下有没有相关的。",
         _schema({"query": {"type": "string"}, "limit": {"type": "integer", "default": 8}}, ["query"]),
         "read", _memory_search, "记忆"),
    Tool("ivyea_memory_get", "读一条记忆的全文（category、name 来自 ivyea_memory_search）。",
         _schema({"name": {"type": "string"}, "category": {"type": "string"}}, ["name"]),
         "read", _memory_get, "记忆"),
    Tool("ivyea_memory_save",
         "把值得长期记住的事写进共享记忆（用户明确说「记住」、反复强调的要求、定下的决定）。"
         "category 取 user/feedback/project/reference/domain；replace=true 覆盖同名记忆。不要记一次性的、对话里的临时信息。",
         _schema({"name": {"type": "string", "description": "简短标题"},
                  "content": {"type": "string"},
                  "category": {"type": "string", "enum": list(_MEMORY_CATEGORIES)},
                  "description": {"type": "string", "description": "一句话摘要，检索时用"},
                  "keywords": {"type": "string", "description": "逗号分隔"},
                  "replace": {"type": "boolean", "default": False}}, ["name", "content"]),
         "write", _memory_save, "记忆"),
    Tool("ivyea_skills_list", "列出可用的亚马逊运营技能（Skill 中心）。做一件专业的事之前先看有没有现成技能。",
         _schema({"query": {"type": "string", "description": "按名称/描述过滤，可空"}}), "read", _skills_list, "技能"),
    Tool("ivyea_skill_read", "读一个技能的完整说明书（SKILL.md）和它附带的文件清单，然后照着做。",
         _schema({"name": {"type": "string"}}, ["name"]), "read", _skill_read, "技能"),
    Tool("ivyea_skill_file", "读技能附带的参考文件 / 模板 / 脚本（path 来自 ivyea_skill_read 的 files）。",
         _schema({"name": {"type": "string"}, "path": {"type": "string"}}, ["name", "path"]),
         "read", _skill_file, "技能"),
    Tool("ivyea_keyword_research", "关键词调研：搜索量、竞争度、相关词与在架商品概况（走已配置的数据源）。",
         _schema({"keyword": {"type": "string"}, "marketplace": {"type": "string", "default": "US"}}, ["keyword"]),
         "read", _keyword_research, "数据"),
    Tool("ivyea_datasource_list", "列出 IvyeaOps 里已配好的数据源（Sorftime、卖家精灵、自建 MCP 等）。",
         _schema(), "read", _datasource_list, "数据"),
    Tool("ivyea_datasource_tools",
         "列某个数据源的原生工具（source 来自 ivyea_datasource_list）：默认只给名字、一句说明和参数名（必填带 *），"
         "可用 query 按词筛；要调某个工具前传 tool=<工具名> 看它的完整参数说明。",
         _schema({"source": {"type": "string"},
                  "query": {"type": "string", "description": "按工具名 / 说明里的词筛，空格分隔表示都要有"},
                  "tool": {"type": "string", "description": "只看这几个工具的完整参数说明，逗号分隔"}}, ["source"]),
         "read", _datasource_tools, "数据"),
    Tool("ivyea_datasource_call",
         "调用已登记的只读取数工具，可能消耗供应商额度。先核实适用站点、授权和工具参数。"
         "例：source=sorftime, tool=keyword_detail, arguments={keyword, keyword_support_site}。",
         _schema({"source": {"type": "string"}, "tool": {"type": "string"},
                  "arguments": {"type": "object", "description": "该工具的参数"}}, ["source", "tool"]),
         "read", _datasource_call, "数据"),
)

TOOLS: dict[str, Tool] = {t.name: t for t in _TOOLS}


def listed(scopes: set[str]) -> list[dict]:
    """``tools/list``：只列这个令牌调得动的。列一个必然 401 的工具，对面只会反复重试。"""
    return [{"name": t.name, "description": t.description, "inputSchema": t.input_schema}
            for t in TOOLS.values() if t.scope in scopes]


def groups() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for t in TOOLS.values():
        out.setdefault(t.group, []).append(t.name)
    return out


def _text(text: str, *, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


_AGENT_FIELDS = {"ivyea_memory_get": "entry", "ivyea_memory_save": "",
                 "ivyea_knowledge_card": "card", "ivyea_knowledge_search": "results"}


def _valid_agent(value: Any, field: str) -> bool:
    if not isinstance(value, dict) or value.get("ok") is not True:
        return False
    if not field:
        return True
    item = value.get(field)
    if field in ("entries", "results"):
        return isinstance(item, list) and all(isinstance(row, dict) for row in item)
    return isinstance(item, dict) and isinstance(item.get("body"), str)


def _failure(value: Any) -> dict:
    if not isinstance(value, dict) or value.get("ok") is not False:
        return {"ok": False, "error": "unknown", "detail": HINTS["unknown"]}
    code = str(value.get("error") or "failed")
    if code not in HINTS:
        code = "failed"
    return {"ok": False, "error": code, "detail": HINTS[code],
            "message": safe_detail(str(value.get("message") or HINTS[code]))}


async def call(name: str, args: dict) -> dict:
    """HTTP 正常应答与业务执行分开。保留可供客户端反序列化的错误及部分结果。"""
    tool = TOOLS.get(name)
    if tool is None:
        return _text(f"未知工具：{name}", is_error=True)
    from app.services.ivyea_agent_service import IvyeaAgentError
    try:
        if not isinstance(args, dict):
            raise ValueError("arguments 应为对象")
        if args.keys() - tool.input_schema["properties"].keys():
            raise ValueError("请按工具声明传参，不接受额外字段")
        for key in tool.input_schema.get("required", []):
            if not isinstance(args.get(key), str) or not args[key].strip():
                raise ValueError(f"{key} 应为非空字符串")
        result = await tool.handler(args)
        if name in _AGENT_FIELDS and not _valid_agent(result, _AGENT_FIELDS[name]):
            result = _failure(result)
        if name == "ivyea_ads_findings" and result["status"] != "done":
            code = {"failed": "failed", "cancelled": "cancelled", "queued": "pending",
                    "running": "pending", "uploaded": "pending"}.get(result["status"], "unknown")
            result.update(ok=False, error=code, detail=HINTS[code])
        if name == "ivyea_datasource_tools" and result.get("missing"):
            code = "partial" if result.get("tools") else "not_found"
            result.update(ok=False, error=code, detail=HINTS[code])
    except Exception as exc:  # CancelledError 由上层处理
        code = exception_code(exc, write=tool.scope == "write" and not isinstance(exc, ValueError))
        detail = HINTS[code]
        if not isinstance(exc, IvyeaAgentError) and code in ("bad_arguments", "failed", "not_found", "permission_denied"):
            detail += "。" + safe_detail(str(exc))
        result = {"ok": False, "error": code, "detail": detail}
    failed = isinstance(result, dict) and (result.get("ok") is False or result.get("isError") is True)
    return _text(json.dumps(result, ensure_ascii=False, default=str), is_error=failed)
