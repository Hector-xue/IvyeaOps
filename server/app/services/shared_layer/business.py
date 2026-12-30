"""Authenticated console turns can reuse selected Ops reads. Static MCP keys cannot.

An opaque handle stays local to the worker running the CLI. The signed bridge
credential, identity, session and result ownership never enter the CLI config.
"""
from __future__ import annotations

import json
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from app.core import security
from app.core.errors import ServiceError
from app.services import ivyea_ops_tools as ops
from app.services.capabilities import grants, results, tasks

from . import tools

_PREFIX = "ivturn_"
_handle: ContextVar[str | None] = ContextVar("mcp_turn", default=None)


@dataclass
class Turn:
    bridge: str = field(repr=False)
    write: bool
    owner: str
    scheduled: bool
    results: set[str] = field(default_factory=set)
    pending: set[str] = field(default_factory=set)
    summary_only: bool = False
    outstanding: dict[str, str] = field(default_factory=dict, repr=False)
    answered: set[str] = field(default_factory=set, repr=False)


_live: dict[str, Turn] = {}


def handle() -> str | None:
    return _handle.get()


@contextmanager
def console_access(write: bool, *, summary_only: bool = False):
    """Bind once per attempt, including cancellation and CLI quota retries."""
    who = security.current_user.get()
    session = security.current_session.get()
    if summary_only and (write or not session or not who or who.get("role") != "admin"):
        raise ServiceError(403, "当前会话不可读取经营汇总")
    if not who or not session:
        # A delayed resume without a live login must not inherit a machine key.
        reset = _handle.set("")
        try:
            yield
        finally:
            _handle.reset(reset)
        return
    active = security.session_principal(session)
    if not active or active["id"] != who.get("id") or active["role"] != who.get("role"):
        raise ServiceError(403, "请重新核实登录身份")
    with _access(who, write, False, summary_only=summary_only):
        yield


@contextmanager
def scheduled_access(principal: dict):
    """Scheduled jobs have an owner, never a delegated browser login."""
    if not principal.get("id") or not principal.get("email"):
        raise ServiceError(403, "缺少任务所有者")
    token = security.current_session.set("")
    user = security.current_user.set(principal)
    try:
        with _access(principal, False, True):
            yield
    finally:
        security.current_user.reset(user)
        security.current_session.reset(token)


@contextmanager
def _access(who: dict, write: bool, scheduled: bool, *, summary_only: bool = False):
    key = _PREFIX + secrets.token_urlsafe(32)
    bridge = ops.issue_bridge_token("scheduled" if scheduled else "none", principal=who)
    ctx = ops.bridge_context(bridge)
    reset = _handle.set(key)
    try:
        if not _eligible(ctx.principal):
            raise ServiceError(403, "智能体授权已变化")
        _live[key] = Turn(bridge, write, ops.result_owner(ctx.principal), scheduled, summary_only=summary_only)
        yield
    finally:
        _live.pop(key, None)
        _handle.reset(reset)
        grants.revoke(ctx.jti)


def _eligible(principal: dict) -> bool:
    if principal.get("role") == "admin":
        from app.core.config import settings
        return principal.get("id") == security.ADMIN_ID and principal.get("email") == settings.admin_user
    return "agents" in (principal.get("permissions") or [])


def resolve(key: str):
    turn = _live.get(key)
    if not turn:
        return None
    try:
        ctx = ops.activate_bridge(turn.bridge)
        if not _eligible(ctx.principal) or turn.owner != ops.result_owner(ctx.principal):
            return None
    except ServiceError:
        return None
    return {"id": ctx.jti, "name": "任务台共享层", "scopes": "read,write" if turn.write else "read",
            "ctx": ctx, "turn": turn}


def is_turn(token: str) -> bool:
    return token.startswith(_PREFIX)


# Explicit projection. Adding an API or changing its risk never opts it in.
_READS = frozenset({
    "bi_query", "bi_margin_diagnosis", "bi.status", "store_inventory", "store_profit",
    "lingxing_datasets", "lingxing_read", "lingxing_dashboard", "market.history",
    "data_sources.warehouse", "data_sources.local_products", "data_sources.local_report",
    "data_sources.local_advice", "data_sources.local_board", "data_sources.product_profile",
    "data_sources.strategy_ads", "data_sources.configured",
})
_RESULT = "ivyea_ops_read_result"
_TASK = "ivyea_ops_task"


def allow_shared(row: dict, name: str) -> bool:
    if "turn" not in row:
        return True
    if row["turn"].scheduled or row["turn"].summary_only:
        return False
    principal = row["ctx"].principal
    if principal["role"] == "admin":
        return True
    if name == "ivyea_health":
        return True
    permission = {"ivyea_ads_findings": "tools", "ivyea_memory_search": "brain",
                  "ivyea_memory_get": "brain", "ivyea_memory_save": "brain",
                  "ivyea_knowledge_search": "brain", "ivyea_knowledge_card": "brain",
                  "ivyea_skills_list": "skill-hub", "ivyea_skill_read": "skill-hub",
                  "ivyea_skill_file": "skill-hub"}.get(name)
    return bool(permission and permission in (principal.get("permissions") or []))


def summary_confirmed() -> bool:
    """A model response alone does not prove that this turn read a scoped local result."""
    row = resolve(handle() or "")
    if not row or not row["turn"].summary_only:
        return False
    turn = row["turn"]
    return bool(turn.answered and not turn.outstanding)


def scheduled() -> bool:
    turn = _live.get(handle() or "")
    return bool(turn and turn.scheduled)


def catalog(row: dict) -> dict:
    ctx, turn = row["ctx"], row["turn"]
    entries = {}
    for spec, _ in ops._catalog(ctx.principal):
        name = spec["name"]
        if turn.scheduled and name not in {"bi_query", "bi_margin_diagnosis", "data_sources.local_report",
                                           "data_sources.local_products", "data_sources.local_board",
                                           "data_sources.local_advice", "market.history"}:
            continue
        if name == "keyword_strategy" and spec["risk"] == "R1":
            if not turn.write or ctx.principal["role"] != "admin":
                spec = {**spec, "description": "只读续查本人已有关键词策略任务。不能新建或消耗点数。",
                        "parameters": tools._schema({"job_id": {"type": "string"}}, ["job_id"])}
        elif name not in _READS or spec["risk"] != "R0":
            continue
        if spec["module"] in ("data_sources", "bi", "lingxing") and ctx.principal["role"] != "admin":
            continue
        if turn.summary_only:
            from app.services.bi import local_summary
            if name not in local_summary.TOOLS:
                continue
            spec = local_summary.restricted(spec)
        elif name == "bi.status":
            spec = {**spec, "description": "仅用于确认本机覆盖日期、店铺编号和同步状态。"
                    "省略 source 时沿用本人店铺来源。网页 web 自动核对当前授权，省略 revision。"
                    "查销售额和利润请直接用 bi_query。",
                    "parameters": {"type": "object", "required": [], "properties": {
                        "source": {"type": "string", "enum": ["web", "api"]}}}}
        entries[name.replace(".", "_")] = spec
    from app.services.capabilities.receipts import OpsToolResultBody, OpsToolTaskBody
    for wire, model, desc in (
        (_RESULT, OpsToolResultBody, "分段读取本轮 truncated.result_id。经营表从 truncated.paths 选 path，"
                                    "例如 series 或 prev.series，不加 result 前缀。用 next_read 续读到末页。"),
        (_TASK, OpsToolTaskBody, "用本轮 pending 返回的 task_id 续取结果，不要重复提交。"),
    ):
        schema = model.model_json_schema()
        schema["properties"].pop("context", None)
        entries[wire] = {"name": wire, "description": desc, "parameters": schema}
    return entries


def listed(entries: dict) -> list[dict]:
    return [{"name": wire, "description": spec["description"],
             "inputSchema": {**spec["parameters"], "additionalProperties": False},
             # 只声明只读查询。保留调用时的用户身份、参数、授权和结果归属校验。
             **({"annotations": {"readOnlyHint": True}}
                if spec.get("risk") == "R0" and spec["name"] in _READS or wire == _RESULT else {})}
            for wire, spec in entries.items()]


def list_tools(row: dict) -> list[dict]:
    """服务端 tools/list 与客户端临时白名单共用同一份授权投影。"""
    scopes = set((row.get("scopes") or "").split(","))
    shared = [t for t in tools.listed(scopes) if allow_shared(row, t["name"])]
    return shared + (listed(catalog(row)) if "turn" in row else [])


def _validate(schema, args):
    props = schema.get("properties", {})
    if not isinstance(args, dict) or args.keys() - props.keys():
        raise ValueError("请核对参数，只接受 " + "、".join(props))
    for key in schema.get("required", []):
        if key not in args or (isinstance(args[key], str) and not args[key].strip()):
            raise ValueError("缺少必填参数 " + key)
    types = {"integer": int, "string": str, "boolean": bool, "object": dict, "array": list}
    for key, value in args.items():
        expected = types.get(props[key].get("type"))
        if expected and type(value) is not expected:
            raise ValueError("参数格式错误 " + key)
        if "enum" in props[key] and value not in props[key]["enum"]:
            raise ValueError(key + " 可选 " + "、".join(map(str, props[key]["enum"])))
        if expected is int and not props[key].get("minimum", value) <= value <= props[key].get("maximum", value):
            raise ValueError("参数超出范围 " + key)


async def _dispatch(turn: Turn, ctx, name: str, args: dict) -> dict:
    # 只关联本轮等参的只读请求，绝不把前次读取的业务值当缓存。新读取仍需核对实时授权。
    if name not in {"bi_query", "bi_margin_diagnosis", "bi.status"}:
        return await ops.call_tool(name, args, ctx=ctx, wait=20)
    if name == "bi.status" and "source" not in args:
        # HTTP 接口默认 API，MCP 查询与 bi_query 保持同一店铺来源，拒绝时不切换。
        from app.services.data_gateway.store_scope import preferred
        args = {**args, "source": preferred(ctx.principal)}
    query = json.dumps([name, args], sort_keys=True)
    if query in turn.outstanding:
        tid = turn.outstanding[query]
        if tid:
            return {"ok": True, "pending": True, "task_id": tid, "hint": "相同查询正在处理，请用 ivyea_ops_task 续取"}
        return {"ok": False, "error": "pending", "detail": "已有相同查询在执行，请等待原调用返回"}
    turn.outstanding[query] = ""
    try:
        value = await ops.call_tool(name, args, ctx=ctx, wait=20, summary_only=turn.summary_only)
        if value.get("pending") and value.get("task_id"):
            turn.outstanding[query] = value["task_id"]
        elif value.get("ok"):
            if query in turn.answered:
                value["hint"] = "本轮已查询过相同条件。本次为重新读取，不能把两次结果累加。"
            turn.answered.add(query)
        return value
    finally:
        if not turn.outstanding.get(query):
            turn.outstanding.pop(query, None)


async def call(row: dict, spec: dict, args: dict) -> dict:
    from app.services.capabilities.receipts import OpsToolResultBody, OpsToolTaskBody
    from pydantic import ValidationError
    turn, ctx = row["turn"], row["ctx"]
    name = spec["name"]
    try:
        _validate(spec["parameters"], args)
        if name == _RESULT:
            req = OpsToolResultBody(**args)
            if req.result_id not in turn.results:
                raise ValueError("本轮没有这份结果")
            value = {"ok": True, **results.read(turn.owner, req.result_id, path=req.path, offset=req.offset,
                                                  limit=req.limit, query=req.query)}
            if value.get("next_offset") is not None:
                value["next_read"] = {**args, "offset": value["next_offset"]}
        elif name == _TASK:
            req = OpsToolTaskBody(**args)
            if req.task_id not in turn.pending:
                raise ValueError("本轮没有这项任务")
            value = await tasks.collect(turn.owner, req.task_id, min(req.wait, 20))
            if not value.get("pending"):
                turn.pending.discard(req.task_id)
                for query, task_id in list(turn.outstanding.items()):
                    if task_id == req.task_id:
                        del turn.outstanding[query]
                        if value.get("ok"):
                            turn.answered.add(query)
        else:
            value = await _dispatch(turn, ctx, name, args)
            if value.get("pending") and value.get("task_id"):
                turn.pending.add(value["task_id"])
        rid = (value.get("truncated") or {}).get("result_id")
        if rid:
            turn.results.add(rid)
    except ValidationError:
        value = {"ok": False, "error": "bad_arguments", "detail": "请核对分页参数及范围"}
    except ValueError as exc:
        value = {"ok": False, "error": "bad_arguments", "detail": str(exc)}
    if turn.summary_only and not value.get("ok"):
        # 不向临时汇总模型回传诊断原文。字段错误只提示该模式允许的条件。
        code = value.get("error", "unknown")
        value = {"ok": False, "error": code, "detail": ops.HINTS.get(code, "无法确认汇总，请核对授权或覆盖范围")}
        if code == "bad_arguments":
            value["hint"] = ("只读本机 API 的全部授权店铺，source=api。日期用 start、end，币种只选一种口径。"
                             "用户指定网页、特定店铺或单品时请停止，不得改查其他来源或全部店铺。"
                             "续读只使用本轮返回的路径和编号。")
    elif value.get("error") == "bad_arguments" or value.get("status_code") == 422:
        if name == "bi.status":
            value["hint"] = "source 只能用 web 或 api，不要猜测 revision。已有版本冲突时停止，不能删去授权条件重试。"
        elif name in ("bi_query", "bi_margin_diagnosis"):
            value["hint"] = ("保留原查询范围。source 用 web 或 api，sids 用逗号分隔的编号字符串，"
                             "日期用 start、end。不要提交 revision。原币省略 currency，折算时省略 report_currency。")
            if name == "bi_query":
                value["hint"] += "每日趋势用 view=overview 的 series，单品用 view=asin 和 q，勿删去筛选条件重试。"
        elif name == _RESULT:
            value["hint"] = ("只用本轮 result_id。path 用存档中的字段名，不含 result 前缀。"
                             "不确定时省略 path 查看根目录，按返回的 next_read 继续。")
    return tools._text(json.dumps(value, ensure_ascii=False, default=str), is_error=not value.get("ok"))
