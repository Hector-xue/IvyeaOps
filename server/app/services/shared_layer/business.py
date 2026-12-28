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
    results: set[str] = field(default_factory=set)
    pending: set[str] = field(default_factory=set)


_live: dict[str, Turn] = {}


def handle() -> str | None:
    return _handle.get()


@contextmanager
def console_access(write: bool):
    """Bind once per attempt, including cancellation and CLI quota retries."""
    who = security.current_user.get()
    session = security.current_session.get()
    if not who or not session:
        # A delayed resume without a live login must not inherit a machine key.
        reset = _handle.set("")
        try:
            yield
        finally:
            _handle.reset(reset)
        return
    key = _PREFIX + secrets.token_urlsafe(32)
    bridge = ops.issue_bridge_token("none", principal=who)
    ctx = ops.bridge_context(bridge)
    reset = _handle.set(key)
    try:
        _live[key] = Turn(bridge, write, ops.result_owner(ctx.principal))
        yield
    finally:
        _live.pop(key, None)
        _handle.reset(reset)
        grants.revoke(ctx.jti)


def resolve(key: str):
    turn = _live.get(key)
    if not turn:
        return None
    try:
        ctx = ops.activate_bridge(turn.bridge)
        if turn.owner != ops.result_owner(ctx.principal):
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


def catalog(row: dict) -> dict:
    ctx, turn = row["ctx"], row["turn"]
    entries = {}
    for spec, _ in ops._catalog(ctx.principal):
        name = spec["name"]
        if name == "keyword_strategy" and spec["risk"] == "R1":
            if not turn.write:
                spec = {**spec, "description": "只读续查本人已有关键词策略任务。不能新建或消耗点数。",
                        "parameters": tools._schema({"job_id": {"type": "string"}}, ["job_id"])}
        elif name not in _READS or spec["risk"] != "R0":
            continue
        if spec["module"] in ("data_sources", "bi", "lingxing") and ctx.principal["role"] != "admin":
            continue
        entries[name.replace(".", "_")] = spec
    from app.services.capabilities.receipts import OpsToolResultBody, OpsToolTaskBody
    for wire, model, desc in (
        (_RESULT, OpsToolResultBody, "分段读取本轮 truncated.result_id。按 path 和 next_offset 读到末页。"),
        (_TASK, OpsToolTaskBody, "用本轮 pending 返回的 task_id 续取结果，不要重复提交。"),
    ):
        schema = model.model_json_schema()
        schema["properties"].pop("context", None)
        entries[wire] = dict(name=wire, description=desc, parameters=schema)
    return entries


def listed(entries: dict) -> list[dict]:
    return [{"name": wire, "description": spec["description"],
             "inputSchema": {**spec["parameters"], "additionalProperties": False}}
            for wire, spec in entries.items()]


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
        elif name == _TASK:
            req = OpsToolTaskBody(**args)
            if req.task_id not in turn.pending:
                raise ValueError("本轮没有这项任务")
            value = await tasks.collect(turn.owner, req.task_id, min(req.wait, 20))
        else:
            value = await ops.call_tool(name, args, ctx=ctx, wait=20)
            if value.get("pending") and value.get("task_id"):
                turn.pending.add(value["task_id"])
        rid = (value.get("truncated") or {}).get("result_id")
        if rid:
            turn.results.add(rid)
    except ValidationError:
        value = {"ok": False, "error": "bad_arguments", "detail": "请核对分页参数及范围"}
    except ValueError as exc:
        value = {"ok": False, "error": "bad_arguments", "detail": str(exc)}
    return tools._text(json.dumps(value, ensure_ascii=False, default=str), is_error=not value.get("ok"))
