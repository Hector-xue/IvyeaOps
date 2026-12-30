"""以用户本人的身份，在进程内调用业务接口。

**不直接调路由函数。** 直接调会绕过路由上挂的 ``require_module`` / ``require_admin``，
等于在对话里给每个人开了管理员后门；还会把 ``Query(...)`` 默认值对象当成参数传进去。
这里为用户签一个短期会话，走完整的 HTTP 栈（中间件、鉴权、参数校验），页面能做什么
对话就能做什么，一分不多一分不少。
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from app.services.capabilities.registry import Capability, get_app

logger = logging.getLogger("ivyea.services.capabilities")

_MAX_UPLOAD = 50 * 1024 * 1024
_MAX_UPLOAD_FILES = 20


class InvokeError(Exception):
    def __init__(self, detail: Any, status: int = 400, code: str = "http_error"):
        super().__init__(str(detail))
        self.detail, self.status, self.code = detail, status, code


def resolve_user_id(principal: dict[str, Any]) -> Any:
    """principal 的 id 可能是邮箱（定时任务就是），换成签会话要的用户 id。"""
    from app.core.config import settings
    from app.core.security import ADMIN_ID
    pid = principal.get("id")
    email = str(principal.get("email") or "")
    if pid == ADMIN_ID or (email and email == settings.admin_user):
        return ADMIN_ID
    if isinstance(pid, int) or (isinstance(pid, str) and pid.isdigit()):
        return int(pid)
    from app.core import users as users_service
    for u in users_service.list_users():
        if u.get("email") in (pid, email):
            return u["id"]
    raise InvokeError("找不到这个用户，或账号已停用。", 403, "permission_denied")


def _cookie(principal: dict[str, Any]) -> tuple[str, str]:
    from app.core.config import settings
    from app.core.security import ADMIN_ID, issue_session
    uid = resolve_user_id(principal)
    # 角色以 id 为准，不信 principal 里自报的：普通用户带 role=admin 进来也只按普通用户签
    role = "admin" if uid == ADMIN_ID else "user"
    return settings.session_cookie_name, issue_session(uid, role)


def _origin() -> str:
    """一个能过 CSRF 来源检查的 Origin（取 main 里那份真实名单，不自己另猜一套）。"""
    app = get_app()
    allowed = getattr(getattr(app, "state", None), "allowed_origins", None) or ()
    return next((str(o) for o in sorted(allowed) if o and o != "*"), "http://localhost")


# ── 文件参数 ────────────────────────────────────────────────────────────────

def _read_file(ref: str, principal: dict | None = None) -> tuple[str, bytes]:
    from app.services import agent_context
    ref = str(ref or "").strip()
    if not ref:
        raise InvokeError("文件参数为空")
    m = re.match(r"^/api/assistant/session-(image|file)/([\w.-]+)$", ref)
    if m and m.group(1) == "file" and m.group(2).startswith("u-"):
        from app.core.errors import ServiceError
        from app.services import file_uploads

        if not principal:
            raise InvokeError("需要附件所属账号")
        try:
            target = file_uploads.original(resolve_user_id(principal), m.group(2))
        except ServiceError as exc:
            raise InvokeError("这个附件不存在或无权访问") from exc
        if target.stat().st_size > _MAX_UPLOAD:
            raise InvokeError("文件超过 50MB")
        name, data = target.name, target.read_bytes()
    elif m:
        from app.services import assistant_media
        base = assistant_media.media_dir(m.group(1))
        target = (base / m.group(2)).resolve()
        if base.resolve() not in target.parents or not target.is_file():
            raise InvokeError("这个附件不存在或已被清理")
        name, data = target.name, target.read_bytes()
    else:
        roots = agent_context.bound_workspace_roots()
        try:
            target = Path(ref).expanduser().resolve()
        except OSError as exc:
            raise InvokeError(f"路径解不开：{exc}") from exc
        # resolve 已展开符号链接，软链指到工作区外也会被这里拦下
        if not any(r in target.parents for r in roots):
            raise InvokeError("文件不在任何已绑定目录的工作区里，不能上传。"
                              f"当前允许：{'、'.join(map(str, roots)) or '（还没有绑定目录的工作区）'}")
        if not target.is_file():
            raise InvokeError(f"{target} 不是文件或不存在")
        if target.stat().st_size > _MAX_UPLOAD:
            raise InvokeError("文件超过 50MB")
        name, data = target.name, target.read_bytes()
    if len(data) > _MAX_UPLOAD:
        raise InvokeError("文件超过 50MB")
    return name, data


def _form(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def build_request(cap: Capability, args: dict[str, Any], *, principal: dict | None = None) -> dict[str, Any]:
    """拍平的参数 → httpx 请求。多余的参数**报错而不是丢掉** ——
    静默丢参正是「改预算的工单没带新值」那类错的来源。"""
    known = set(cap.parameters.get("properties") or {})
    unknown = sorted(set(args) - known)
    if unknown:
        raise InvokeError(f"没有这些参数：{'、'.join(unknown)}。可用参数：{'、'.join(sorted(known)) or '（无）'}",
                          422, "bad_arguments")
    missing = [k for k in cap.parameters.get("required") or [] if args.get(k) in (None, "")]
    if missing:
        raise InvokeError(f"缺必填参数：{'、'.join(missing)}", 422, "bad_arguments")

    path = cap.path
    for name in cap.path_params:
        raw = str(args[name])
        wild = "{" + name + ":path}" in path
        if ".." in raw.split("/") or raw.startswith("/"):
            raise InvokeError(f"参数 {name} 不合法", 422, "bad_arguments")
        if not wild and "/" in raw:
            raise InvokeError(f"参数 {name} 不能包含 /", 422, "bad_arguments")
        path = re.sub(r"\{" + re.escape(name) + r"(:[^}]*)?\}",
                      lambda _m, r=raw, w=wild: urllib.parse.quote(r, safe="/" if w else ""), path)
    query = [(k, _form(x)) for k in cap.query_params if args.get(k) not in (None, "")
             for x in (args[k] if isinstance(args[k], list) else [args[k]])]
    req: dict[str, Any] = {"method": cap.method, "url": path, "params": query}
    if cap.files or cap.multi_files:
        parts = []
        for f in cap.files:
            if args.get(f):
                name, data = _read_file(args[f], principal)
                parts.append((f, (name, data)))
        for f in cap.multi_files:
            refs = args.get(f) or []
            refs = refs if isinstance(refs, list) else [refs]
            if len(refs) > _MAX_UPLOAD_FILES:
                raise InvokeError(f"一次最多 {_MAX_UPLOAD_FILES} 个文件")
            for ref in refs:
                name, data = _read_file(ref, principal)
                parts.append((f, (name, data)))
        req["files"] = parts
        req["data"] = {k: _form(args[k]) for k in cap.form_fields if args.get(k) not in (None, "")}
    elif cap.body_is_raw:
        req["json"] = args.get("body") if args.get("body") is not None else {}
    elif cap.body_params:
        req["json"] = {k: args[k] for k in cap.body_params if k in args and args[k] is not None}
    return req


# ── 响应 ────────────────────────────────────────────────────────────────────

_TEXT_KEYS = ("text", "delta", "content", "chunk", "token")


def parse_sse(raw: str) -> dict[str, Any]:
    """把一条跑完的 SSE 流收成结果：正文拼起来，末尾那条带数据的事件原样留下。"""
    text: list[str] = []
    last: dict[str, Any] = {}
    errors: list[str] = []
    for frame in re.split(r"\r?\n\r?\n", raw):
        event, data_lines = "message", []
        for line in frame.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if not data_lines:
            continue
        payload = "\n".join(data_lines)
        if payload.strip() == "[DONE]":
            continue
        try:
            data = json.loads(payload)
        except ValueError:
            text.append(payload)
            continue
        if not isinstance(data, dict):
            continue
        kind = str(data.get("type") or data.get("event") or event)
        if kind == "error" or (data.get("error") and not data.get("ok", False)):
            errors.append(str(data.get("error") or data.get("message") or data.get("detail") or data)[:500])
            continue
        piece = next((data[k] for k in _TEXT_KEYS if isinstance(data.get(k), str)), None)
        if piece is not None and len(data) <= 4:
            text.append(piece)
        elif kind in ("done", "final", "result", "complete", "report") or len(data) > 4:
            last = data
    out: dict[str, Any] = {}
    if text:
        out["text"] = "".join(text)
    if last:
        out["result"] = last
    if errors:
        out["errors"] = errors
    return out


def _file_response(resp: Any, req: dict[str, Any]) -> Optional[dict[str, Any]]:
    """文件类响应不把字节塞进对话，只回一个用户能点开的站内地址。"""
    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    disp = resp.headers.get("content-disposition") or ""
    textual = ctype in ("application/json", "text/plain", "text/markdown", "") or ctype.endswith("+json")
    if textual and "attachment" not in disp.lower():
        return None
    qs = urllib.parse.urlencode(req.get("params") or [])
    url = req["url"] + (f"?{qs}" if qs else "")
    return {"download": url, "content_type": ctype, "bytes": len(resp.content),
            "note": f"把 `[下载]({url})` 写进回答，用户点开就能下载/查看。"}


async def invoke(cap: Capability, args: dict[str, Any], principal: dict[str, Any]) -> Any:
    import httpx

    app = get_app()
    if app is None:
        raise InvokeError("能力注册表还没就绪", 503)
    req = build_request(cap, args, principal=principal)
    name, token = _cookie(principal)
    # raise_app_exceptions=False：接口内部异常按 500 处理，别把这一轮对话也带崩
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url=_origin(), timeout=None,
                                 cookies={name: token}) as client:
        resp = await client.request(headers={"origin": _origin(), "x-ivyea-caller": "console"}, **req)
    ctype = resp.headers.get("content-type") or ""
    if resp.status_code >= 400:
        try:
            detail = resp.json()
            detail = detail.get("detail", detail) if isinstance(detail, dict) else detail
        except ValueError:
            detail = resp.text[:1000]
        code = {401: "permission_denied", 403: "permission_denied", 404: "not_found",
                422: "bad_arguments"}.get(resp.status_code, "http_error")
        raise InvokeError(detail, resp.status_code, code)
    if "text/event-stream" in ctype:
        out = parse_sse(resp.text)
        if out.get("errors") and not out.get("result") and not out.get("text"):
            raise InvokeError("；".join(out["errors"]), 502, "tool_error")
        return out
    as_file = _file_response(resp, req)
    if as_file:
        return as_file
    if "json" in ctype:
        try:
            return resp.json()
        except ValueError:
            return resp.text
    return resp.text
