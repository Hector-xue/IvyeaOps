"""自定义数据源的 REST 客户端（transport = "rest"）：任何「HTTP + JSON」的取数接口，包括自建的数据网关。

和 MCP 客户端（custom_source_mcp）对外是同一份协议 —— ``session(cfg)`` + ``call_tool(state, tool, arguments)``，
provider 不知道背后是哪种（经 custom_source_transport 分派）。字段映射、拆信封、能力契约一行不改。

一项能力的「工具」写成**请求行**：``GET /v1/asin/{asin}``、``POST /search``。
- 路径里的 ``{名字}`` 从参数里取（取了就不再放进查询串 / 请求体）；
- 其余参数：GET 放查询串，POST 放 JSON 请求体；
- 路径以 ``http(s)://`` 开头时按完整地址发，否则接在 url（基址）后面。

鉴权沿用 MCP 那套：query（?key=）/ header / bearer / none；auto 在 REST 里没有「挨个试」的探测，按
「填了参数名 → 当请求头；没填 → Bearer」处理。失败判定和 MCP 一致：HTTP 非 2xx、``{"code": "ERR"}``、
短说明文字都当失败，原文给用户看；429 / 限流字样按对方说的等一会儿重试一次。
"""
from __future__ import annotations

import asyncio
import json as _json
import re
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

import httpx

from app.services import custom_source_mcp as _mcp
from app.services import custom_source_request as _line

_CONN_TIMEOUT = 10.0
_OK_CODES = ("OK", "0", "200", "SUCCESS", "TRUE")


class RestError(_mcp.CustomSourceError):
    """REST 源调用失败：消息原样给用户看。"""


def parse_line(tool: str) -> Tuple[str, str]:
    """「GET /v1/asin/{asin}」→ ("GET", "/v1/asin/{asin}")；格式不对抛 RestError（取数时的错误口径）。"""
    try:
        return _line.parse_line(tool)
    except _line.RequestLineError as exc:
        raise RestError(str(exc)) from None


def build(base: str, tool: str, arguments: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
    """(方法, 完整地址, 剩下的参数)。路径占位符缺参数时抛 RestError（不发一个缺了 ASIN 的请求）。"""
    method, path = parse_line(tool)
    rest = dict(arguments or {})

    def fill(m: "re.Match[str]") -> str:
        name = m.group(1)
        if rest.get(name) in (None, ""):
            raise RestError(f"请求路径要 {{{name}}}，但没给这个参数")
        return quote(str(rest.pop(name)), safe="")
    path = re.sub(r"\{(\w+)\}", fill, path)
    url = path if path.lower().startswith(("http://", "https://")) else str(base or "").rstrip("/") + "/" + path.lstrip("/")
    return method, url, rest


def _auth(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """auto 在 REST 里落成具体档位：填了参数名当请求头，没填当 Bearer。"""
    auth = dict(cfg.get("auth") or {})
    if str(auth.get("mode") or "") == "auto" and auth.get("value"):
        auth["mode"] = "header" if str(auth.get("name") or "").strip() else "bearer"
    return {**cfg, "auth": auth}


def check(tool: str, status: int, text: str) -> Any:
    """一次响应 → 数据；各种「失败装成成功」都在这里拦下（可单测）。"""
    if status == 429:
        _mcp._raise_if_rate_limited(tool, "429 too many requests " + text[:120])     # noqa: SLF001
    if status >= 400:
        raise RestError(f"{tool}：HTTP {status} {text.strip()[:200]}")
    try:
        parsed = _json.loads(text) if text.strip() else None
    except ValueError:
        _mcp._raise_if_rate_limited(tool, text)                                       # noqa: SLF001
        if _mcp._is_non_data_text(text):                                              # noqa: SLF001
            raise RestError(f"{tool}：{text.strip()[:200]}") from None
        return {"_text": text[:8000]}
    if parsed is None:
        raise RestError(f"{tool}：返回内容为空")
    if isinstance(parsed, dict):
        code = parsed.get("code")
        ok_flag = parsed.get("success")
        if (code not in (None, "") and str(code).upper() not in _OK_CODES) or ok_flag is False:
            msg = str(parsed.get("message") or parsed.get("msg") or parsed.get("error") or "")
            _mcp._raise_if_rate_limited(tool, msg)                                    # noqa: SLF001
            raise RestError(f"{tool} {code if code not in (None, '') else ''}：{msg[:200] or '对方返回失败'}".replace("  ", " "))
    return parsed


@asynccontextmanager
async def session(cfg: Dict[str, Any]):
    cfg = _auth(cfg)
    timeout = float(cfg.get("timeout") or 40.0)
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=_CONN_TIMEOUT), follow_redirects=True) as client:
        yield {"cfg": cfg, "client": client}


async def call_tool(state: Dict[str, Any], tool: str, arguments: Dict[str, Any],
                    timeout: Optional[float] = None) -> Any:
    cfg, client = state["cfg"], state["client"]
    method, url, rest = build(str(cfg.get("url") or ""), tool, arguments)
    headers = _mcp._headers(cfg)                                                      # noqa: SLF001
    headers["Accept"] = "application/json"
    key = _mcp._rate_key(cfg)                                                         # noqa: SLF001
    params: Dict[str, Any] = {}
    auth = cfg.get("auth") or {}
    if str(auth.get("mode")) == "query" and auth.get("value"):
        params[str(auth.get("name") or "key")] = str(auth["value"])
    for attempt in (1, 2):
        await _mcp._pace(key)                                                         # noqa: SLF001
        try:
            if method == "GET":
                resp = await client.get(url, params={**rest, **params}, headers=headers,
                                        **({"timeout": timeout} if timeout else {}))
            else:
                resp = await client.post(url, params=params, json=rest, headers=headers,
                                         **({"timeout": timeout} if timeout else {}))
            return check(tool, resp.status_code, resp.text)
        except _mcp.RateLimited as exc:
            if attempt == 2:
                raise
            _mcp._learn_limit(key)                                                    # noqa: SLF001
            await asyncio.sleep(exc.retry_after or 5.0)
        except httpx.HTTPError as exc:
            raise RestError(f"{tool}：连不上 {url[:80]}（{type(exc).__name__}）") from exc
    raise RestError(f"{tool}：没拿到结果")       # 走不到：两次都限流会在上面抛出


async def list_tools(state: Dict[str, Any]) -> list:
    """REST 没有工具清单：把各项能力里配好的请求行当「工具」列出来（智能体经共享层看到的就是这些）。

    参数 = 路径占位符（必填）+ 入参模板里的键。同一请求行被几项能力用到只列一次。
    """
    from app.services.custom_source_registry import cap_label
    seen: Dict[str, Dict[str, Any]] = {}
    for cap, spec in ((state.get("cfg") or {}).get("capabilities") or {}).items():
        spec = spec or {}
        entries = [(spec.get("tool"), spec.get("args"))] + [(st.get("tool"), st.get("args")) for st in spec.get("steps") or []]
        for line, args in entries:
            if not line or line in seen:
                continue
            try:
                _method, path = parse_line(str(line))
            except RestError:
                continue
            required = _line.path_params(path)
            props = {name: {"type": "string"} for name in [*required, *((args or {}).keys() if isinstance(args, dict) else [])]}
            seen[line] = {"name": line, "description": f"{cap_label(cap)}（REST 请求，参数照下面填）",
                          "inputSchema": {"type": "object", "properties": props, "required": required}}
    return list(seen.values())


async def probe(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """REST 没有工具清单：只确认基址连得上（任何 HTTP 响应都算连上），工具要按能力自己填请求行。"""
    cfg = _auth(cfg)
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=_CONN_TIMEOUT), follow_redirects=True) as client:
        try:
            resp = await client.get(str(cfg.get("url") or ""), headers=_mcp._headers(cfg))  # noqa: SLF001
        except httpx.HTTPError as exc:
            raise RestError(f"连不上 {str(cfg.get('url'))[:80]}（{type(exc).__name__}）") from exc
    return {"ok": True, "count": 0, "tools": [], "status": resp.status_code,
            "note": "REST 接口没有工具清单：在每项能力里填请求，如 GET /asin/{asin}，再点「试一下」看字段对不对"}
