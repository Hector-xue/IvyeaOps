"""把业务接口变成任务台能力：参数结构从接口定义自动取，人工标注在 table.py。"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Optional

from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.services.capabilities import table

logger = logging.getLogger("ivyea.services.capabilities")

_PREFIX = "app.routers."


@dataclass(frozen=True)
class Capability:
    name: str
    board: str
    title: str
    description: str
    risk: str
    method: str
    path: str                                   # 带 {x:path} 的原始路径
    parameters: dict[str, Any]                  # 拍平后的 JSON Schema
    path_params: tuple[str, ...] = ()
    query_params: tuple[str, ...] = ()
    body_params: tuple[str, ...] = ()
    body_is_raw: bool = False                   # 自由结构的请求体：整个放在 body 参数里
    files: tuple[str, ...] = ()                 # 上传字段
    multi_files: tuple[str, ...] = ()
    form_fields: tuple[str, ...] = ()
    long_running: bool = False
    legacy: str = ""
    haystack: str = field(default="", compare=False)

    @property
    def gate(self) -> str:
        return table.BOARDS[self.board][1]

    @property
    def page(self) -> str:
        return table.BOARDS[self.board][2]

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name, "module": self.board,
            "board": table.BOARDS[self.board][0], "title": self.title,
            "description": self.description, "parameters": self.parameters,
            "risk": self.risk, "destructive": self.risk in ("R2", "R3"),
            "long_running": self.long_running, "page": self.page,
        }


def board_of(route: APIRoute) -> str:
    """接口属于哪个板块；不是业务板块返回空串。"""
    mod = route.endpoint.__module__
    if not mod.startswith(_PREFIX):
        return ""
    key = mod[len(_PREFIX):].split(".")[0]
    return key if key in table.BOARDS else ""


def business_routes(app: FastAPI) -> list[tuple[str, APIRoute, str]]:
    """(METHOD, route, 板块)，只含业务板块的接口。"""
    out = []
    for r in app.routes:
        if not isinstance(r, APIRoute):
            continue
        board = board_of(r)
        if board:
            out.extend((m, r, board) for m in sorted(r.methods or ()) if m != "HEAD")
    return out


def _deref(schema: Any, comps: dict[str, Any], depth: int = 0) -> Any:
    """展开 $ref，并去掉对模型没用的噪音（title）。嵌套过深就放成任意对象。"""
    if isinstance(schema, list):
        return [_deref(s, comps, depth) for s in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        if depth > 6:
            return {"type": "object"}
        target = comps.get(str(schema["$ref"]).rsplit("/", 1)[-1], {})
        merged = _deref(target, comps, depth + 1)
        extra = {k: v for k, v in schema.items() if k != "$ref"}
        return {**merged, **extra} if extra else merged
    out = {}
    for k, v in schema.items():
        # 只删"标题"这个注解，不能删名叫 title 的**字段**：字段在 properties 下面
        if k == "title" and isinstance(v, str):
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: _deref(pv, comps, depth + 1) for pk, pv in v.items()}
        else:
            out[k] = _deref(v, comps, depth + 1)
    # Optional[X] → anyOf[X, null]：模型看一层就够了
    any_of = out.get("anyOf")
    if isinstance(any_of, list):
        real = [s for s in any_of if not (isinstance(s, dict) and s.get("type") == "null")]
        if len(real) == 1 and isinstance(real[0], dict):
            out.pop("anyOf")
            out = {**real[0], **out}
    return out


def _is_upload(schema: dict[str, Any]) -> bool:
    return (schema.get("format") == "binary"
            or schema.get("contentMediaType") == "application/octet-stream")


def _build(method: str, route: APIRoute, board: str, note: table.Note,
           openapi: dict[str, Any]) -> Capability:
    comps = (openapi.get("components") or {}).get("schemas") or {}
    op = (openapi.get("paths") or {}).get(route.path_format, {}).get(method.lower()) or {}
    props: dict[str, Any] = {}
    required: list[str] = []
    path_params, query_params, body_params = [], [], []
    for p in op.get("parameters") or []:
        if p.get("in") not in ("path", "query"):
            continue                              # cookie/header 由调用层自己带
        sch = dict(_deref(p.get("schema") or {}, comps))
        if p.get("description"):
            sch.setdefault("description", p["description"])
        props[p["name"]] = sch
        (path_params if p["in"] == "path" else query_params).append(p["name"])
        if p.get("required"):
            required.append(p["name"])

    raw_body, files, multi, forms = False, [], [], []
    content = (op.get("requestBody") or {}).get("content") or {}
    if "multipart/form-data" in content:
        sch = _deref(content["multipart/form-data"].get("schema") or {}, comps)
        for name, ps in (sch.get("properties") or {}).items():
            if _is_upload(ps):
                files.append(name)
                props[name] = {"type": "string", "description":
                               "文件：已绑定目录的工作区里的路径，或站内图片/附件地址"}
            elif ps.get("type") == "array" and _is_upload(ps.get("items") or {}):
                multi.append(name)
                props[name] = {"type": "array", "items": {"type": "string"}, "description":
                               "文件列表：工作区里的路径，或站内图片/附件地址"}
            else:
                forms.append(name)
                props[name] = ps
            if name in (sch.get("required") or []):
                required.append(name)
    elif content:
        sch = _deref(next(iter(content.values())).get("schema") or {}, comps)
        fields = sch.get("properties") or {}
        # 和路径/查询参数撞名，或根本没写字段 → 整个请求体放进 body，别猜
        if not fields or set(fields) & set(props):
            raw_body = True
            props["body"] = {**sch, "description": "请求体"} if fields else {
                "type": "object", "description": "请求体（自由结构）"}
            if (op.get("requestBody") or {}).get("required"):
                required.append("body")
        else:
            for name, ps in fields.items():
                props[name] = ps
                body_params.append(name)
            required.extend(sch.get("required") or [])

    label = table.BOARDS[board][0]
    return Capability(
        name=note.name, board=board, title=note.title, description=note.description,
        risk=note.risk, method=method, path=route.path,
        parameters={"type": "object", "properties": props, "required": required},
        path_params=tuple(path_params), query_params=tuple(query_params),
        body_params=tuple(body_params), body_is_raw=raw_body,
        files=tuple(files), multi_files=tuple(multi), form_fields=tuple(forms),
        long_running=note.long_running, legacy=note.legacy,
        haystack=f"{note.name} {label} {note.title} {note.description}".lower(),
    )


_lock = threading.Lock()
_app: Optional[FastAPI] = None
_caps: Optional[dict[str, Capability]] = None


def set_app(app: FastAPI) -> None:
    """main.py 在所有路由挂完之后调一次（测试里也用它换成小应用）。"""
    global _app, _caps
    with _lock:
        _app, _caps = app, None


def get_app() -> Optional[FastAPI]:
    return _app


def capabilities() -> dict[str, Capability]:
    """名字 → 能力（含 R4，不含 X）。第一次用时才生成，不拖慢启动。"""
    global _caps
    with _lock:
        if _caps is not None:
            return _caps
        if _app is None:
            return {}
        openapi = _app.openapi()
        caps: dict[str, Capability] = {}
        for method, route, board in business_routes(_app):
            note = table.NOTES.get((method, route.path))
            if note is None:
                # 没登记 = 没评过风险 = 不开放。测试会拦，这里只是运行时的最后一道。
                logger.warning("接口没登记能力，任务台不可用：%s %s", method, route.path)
                continue
            if note.risk != "X":
                caps[note.name] = _build(method, route, board, note, openapi)
        _caps = caps
        return caps


def get(name: str) -> Optional[Capability]:
    return capabilities().get((name or "").strip())


# ── 检索 ────────────────────────────────────────────────────────────────────

_WORD = re.compile(r"[a-z0-9_]+")
_CJK = re.compile(r"[一-鿿]+")


def terms(query: str) -> list[str]:
    """查询切词：英文按词，中文按二字组。整句匹配在中文里几乎必然落空。"""
    q = (query or "").lower()
    out = _WORD.findall(q)
    for run in _CJK.findall(q):
        out.extend([run] if len(run) < 2 else [run[i:i + 2] for i in range(len(run) - 1)])
    return list(dict.fromkeys(out))


def score(query: str, title: str, haystack: str) -> float:
    ts = terms(query)
    if not ts:
        return 1.0
    low_title = title.lower()
    total = 0.0
    for t in ts:
        if t in low_title:
            total += 3.0
        elif t in haystack:
            total += 1.0
    return total / len(ts)
