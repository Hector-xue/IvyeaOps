"""领星 (LingXing) ERP gateway — the single chokepoint for all LingXing MCP traffic.

Design (see project_lingxing_mcp): panels, AI analysis, and the weekly
automation ALL go through this module. Agents never talk to LingXing directly
and never see the key — the gateway:

* holds ``X-Mcp-Key`` server-side and injects it on every request;
* enforces a **global 1 request/second** token bucket (LingXing hard limit);
* classifies every tool read vs write and **gates writes** behind the master +
  operate switches (read-only until both are on);
* writes a full **audit row** for every call (read/write/probe), including
  denials and errors;
* speaks MCP **Streamable HTTP** (JSON-RPC 2.0) over httpx — no extra deps.

P0 scope: client + limiter + classification + audit + read passthrough +
``probe`` (the live ``tools/list`` that resolves whether ad-write tools exist).
The write-execution path (triple review, guardrails, rollback) lands in P3 and
will reuse :func:`is_operate_active`, :func:`classify_tool`, and the audit table.
"""
from __future__ import annotations

import asyncio
import logging
import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.core import hub_settings as _hs
from app.core.db_migrations import checked_connect
from app.core.config import settings
from app.services import lingxing_openapi as _openapi
from app.services import store_accounts as _accts
from app.services.lingxing_switches import is_master_enabled, is_operate_active

logger = logging.getLogger("ivyea.services.lingxing_service")

# --- MCP protocol constants -------------------------------------------------
_PROTOCOL_VERSION = "2025-06-18"
_CLIENT_INFO = {"name": "ivyea-ops-lingxing-gateway", "version": "0.1.0"}
_REQUEST_TIMEOUT_S = 60.0
_RATE_MIN_INTERVAL_S = 1.05  # >= 1/s with a small safety margin


class LingXingError(RuntimeError):
    """Any gateway-level failure (config, transport, protocol, or policy)."""


# --- tool read/write classification ----------------------------------------
# Known tools from the official docs (authoritative for these names). The live
# ``probe`` may surface more; unknown tools default to WRITE (gated) so a
# never-before-seen tool can never slip through as an unguarded read.
_KNOWN_READ = {
    "get_fba_stock_list", "erp_listing", "query_product_performance_asin_lists",
    "get_profit_report_msku", "query_order_profit_list_gross_profit",
    "query_erp_keyword_ranking_keyword", "query_erp_keyword_ranking_asin",
    "query_erp_competitive_monitor", "query_erp_follow_sale_monitor",
    "query_erp_new_monitor",
}
_KNOWN_WRITE = {
    "create_erp_keyword", "create_erp_competitive_monitor",
    "create_erp_follow_sale_monitor", "create_erp_new_monitor",
}
_READ_PREFIXES = ("get_", "query_", "list_", "search_", "fetch_", "describe_",
                  "read_", "export_", "show_", "find_")
_WRITE_PREFIXES = ("create_", "update_", "delete_", "set_", "modify_", "adjust_",
                   "add_", "remove_", "edit_", "put_", "post_", "sync_", "batch_",
                   "enable_", "disable_", "pause_", "start_", "stop_", "apply_",
                   "submit_", "cancel_", "archive_", "bid_", "budget_")


def classify_tool(name: str) -> str:
    """Return ``read`` | ``write`` | ``unknown`` for a tool name.

    ``unknown`` is treated as write everywhere a gate is applied — fail closed.
    """
    n = (name or "").strip().lower()
    if not n:
        return "unknown"
    if n in _KNOWN_READ:
        return "read"
    if n in _KNOWN_WRITE:
        return "write"
    if n.startswith(_WRITE_PREFIXES):
        return "write"
    if n.startswith(_READ_PREFIXES):
        return "read"
    return "unknown"


# --- audit store ------------------------------------------------------------
def _db_path() -> Path:
    return settings.data_dir / "lingxing.sqlite3"


def _connect() -> sqlite3.Connection:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = checked_connect(str(_db_path()), 0, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def connect() -> sqlite3.Connection:
    """Public handle to the shared lingxing SQLite db (audit + cache + tickets)."""
    return _connect()


def init_db() -> None:
    conn = _connect()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lingxing_audit (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ts          TEXT NOT NULL,
                caller      TEXT,            -- panel|agent|automation|probe|service
                tool        TEXT,
                kind        TEXT,            -- read|write|unknown|meta
                args_json   TEXT,           -- redacted/truncated args
                ok          INTEGER,         -- 1/0
                status      TEXT,            -- ok|denied|blocked|error
                detail      TEXT,
                latency_ms  INTEGER
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_lingxing_audit_ts ON lingxing_audit(ts)"
        )
        # Local read cache / warehouse (regulates the rate limit, instant panels).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lingxing_cache (
                dataset     TEXT NOT NULL,
                params_hash TEXT NOT NULL,
                params_json TEXT,
                payload_json TEXT,
                synced_at   TEXT,
                PRIMARY KEY (dataset, params_hash)
            )
            """
        )
        # Weekly advisory automation runs (P2 — analyse + recommend only).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lingxing_auto_runs (
                id          TEXT PRIMARY KEY,
                started_at  TEXT,
                finished_at TEXT,
                status      TEXT,            -- collecting|analyzing|done|failed
                trigger     TEXT,            -- scheduled|manual
                scope_json  TEXT,
                metrics_json TEXT,
                proposals_json TEXT,
                summary     TEXT,
                error       TEXT
            )
            """
        )
        # P3 operation tickets (write ops: review → guardrails → human → execute).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lingxing_op_ticket (
                id          TEXT PRIMARY KEY,
                created_at  TEXT,
                updated_at  TEXT,
                source      TEXT,            -- run:<id> | manual
                status      TEXT,
                intent_json TEXT,
                reviews_json TEXT,
                guardrail_json TEXT,
                snapshot_json TEXT,          -- pre-execution state for rollback
                result_json TEXT,
                decided_by  TEXT,
                error       TEXT
            )
            """
        )
        # Rule-engine optimizer runs (background jobs with progress + result).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS lingxing_optimizer_runs (
                id          TEXT PRIMARY KEY,
                sid         INTEGER,
                started_at  TEXT,
                finished_at TEXT,
                status      TEXT,            -- running|done|failed
                phase       TEXT,            -- human-readable current step
                done        INTEGER,         -- progress numerator
                total       INTEGER,         -- progress denominator
                summary     TEXT,
                result_json TEXT,
                error       TEXT
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def _audit(caller: str, tool: str, kind: str, args: Any, ok: bool,
           status: str, detail: str = "", latency_ms: int = 0) -> None:
    try:
        raw = json.dumps(args, ensure_ascii=False, default=str) if args is not None else ""
        if len(raw) > 2000:
            raw = raw[:2000] + "…"
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO lingxing_audit "
                "(ts,caller,tool,kind,args_json,ok,status,detail,latency_ms) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(), caller, tool, kind, raw,
                 1 if ok else 0, status, (detail or "")[:500], int(latency_ms)),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        # Audit must never break the call path; swallow.
        logger.debug("json.dumps 失败（旁路，已忽略）", exc_info=True)


def recent_audit(limit: int = 100) -> List[Dict[str, Any]]:
    try:
        conn = _connect()
        try:
            cur = conn.execute(
                "SELECT ts,caller,tool,kind,ok,status,detail,latency_ms "
                "FROM lingxing_audit ORDER BY id DESC LIMIT ?", (int(limit),))
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
        finally:
            conn.close()
    except Exception:
        return []


# --- global rate limiter (1 req/s) ------------------------------------------
class _RateLimiter:
    """Process-wide async limiter: serialises queries and spaces them >= 1s."""

    def __init__(self, min_interval: float) -> None:
        self._min = min_interval
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait = self._min - (now - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.monotonic()


_limiter = _RateLimiter(_RATE_MIN_INTERVAL_S)          # MCP backend (1/s hard limit)
_openapi_limiter = _RateLimiter(0.34)                 # OpenAPI backend (configurable)


# --- config helpers ---------------------------------------------------------
def _cfg() -> Dict[str, Any]:
    return _hs.load()


def _key() -> str:
    return (_hs.get("lingxing_mcp_key") or "").strip()


def _url() -> str:
    """领星 MCP 地址。**http 会被升到 https。**

    实测（2026-08-23）：``http://openmcp.lingxing.com/...`` 返回 302 跳到 https，
    而 httpx 默认**不跟随重定向**、POST 更不会 —— 表现是"地址填得对、key 也对，
    就是连不上"。历史默认值写的正是 http，存量安装库里存的也是 http，
    所以这里在读的时候纠正：只改默认值救不了已经存了 http 的那些机器。
    """
    url = (_hs.get("lingxing_mcp_url") or "").strip()
    if url.lower().startswith("http://") and "lingxing.com" in url.lower():
        return "https://" + url[len("http://"):]
    return url


def _ticket_counts() -> Dict[str, int]:
    """Ticket status counts for the UI badge (awaiting_human / reviewing)."""
    out = {"awaiting_human": 0, "reviewing": 0, "executing": 0}
    try:
        conn = _connect()
        try:
            cur = conn.execute(
                "SELECT status, COUNT(*) FROM lingxing_op_ticket "
                "WHERE status IN ('awaiting_human','reviewing','executing') GROUP BY status")
            for status_, n in cur.fetchall():
                out[str(status_)] = int(n)
        finally:
            conn.close()
    except Exception:
        logger.debug("_connect 失败（旁路，已忽略）", exc_info=True)
    return out


def status() -> Dict[str, Any]:
    """Config/health snapshot for the UI (no secrets)."""
    cfg = _cfg()
    raw_exp = cfg.get("lingxing_operate_expires_at")
    exp = raw_exp if isinstance(raw_exp, str) else ""
    remaining = 0
    if exp:
        try:
            remaining = max(0, int(
                (datetime.fromisoformat(exp) - datetime.now(timezone.utc)).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            remaining = 0
    return {
        "key_present": bool(_key()),
        "url": _url(),
        "openapi_configured": _openapi.is_configured(),
        "openapi_host": (cfg.get("lingxing_openapi_host") or ""),
        # 最近一次真实换令牌的结果：ok=None 表示这次启动后还没试过。
        "connection": _openapi.connection_state(),
        "master_enabled": is_master_enabled(),
        "operate_enabled": cfg.get("lingxing_operate_enabled") is True,
        "operate_active": is_operate_active(),
        "operate_expires_at": exp,
        "operate_remaining_seconds": remaining,
        # 开着而且没有到期时间 = 选了「一直开着，直到手动关」
        "operate_no_expiry": cfg.get("lingxing_operate_enabled") is True and raw_exp == "",
        "require_human": bool(cfg.get("lingxing_operate_require_human")),
        "circuit_reason": cfg.get("lingxing_circuit_reason") or "",
        "scope_stores": cfg.get("lingxing_scope_stores") or "",
        "scope_asins": cfg.get("lingxing_scope_asins") or "",
        "max_ops_per_run": cfg.get("lingxing_max_ops_per_run"),
        "max_change_pct": cfg.get("lingxing_max_change_pct"),
        "ticket_counts": _ticket_counts(),
    }


# --- MCP Streamable HTTP client ---------------------------------------------
def _parse_jsonrpc(resp: httpx.Response) -> Dict[str, Any]:
    """Extract the JSON-RPC message from a response that is either
    ``application/json`` (single object) or ``text/event-stream`` (SSE)."""
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype:
        last: Optional[Dict[str, Any]] = None
        for line in resp.text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            payload = line[len("data:"):].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                obj = json.loads(payload)
            except json.JSONDecodeError:
                continue
            # Prefer a message carrying result/error (the response to our call).
            if isinstance(obj, dict) and ("result" in obj or "error" in obj):
                last = obj
        if last is None:
            raise LingXingError("SSE 响应未包含 JSON-RPC 结果")
        return last
    try:
        return resp.json()
    except json.JSONDecodeError as e:
        raise LingXingError(f"非法 JSON 响应: {resp.text[:200]}") from e


class _McpSession:
    """One MCP session: initialize once, then call tools. Async context manager.

    Handshake (``initialize`` + ``notifications/initialized``) is NOT rate
    limited; only actual ``tools/*`` queries pass through the limiter.
    """

    def __init__(self, *, rate_limited: bool = True) -> None:
        self._check_restore()
        url, key = _url(), _key()
        if not url:
            raise LingXingError("未配置领星 MCP 地址 (lingxing_mcp_url)")
        if not key:
            raise LingXingError("未配置领星 MCP 密钥 (lingxing_mcp_key)")
        self._url = url
        self._headers = {
            "X-Mcp-Key": key,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self._rate_limited = rate_limited
        self._client: Optional[httpx.AsyncClient] = None
        self._session_id: Optional[str] = None
        self._server_proto: Optional[str] = None

    async def __aenter__(self) -> "_McpSession":
        self._client = httpx.AsyncClient(timeout=_REQUEST_TIMEOUT_S)
        await self._initialize()
        return self

    async def __aexit__(self, *exc) -> None:
        # Best-effort session termination + client close.
        try:
            if self._client and self._session_id:
                await self._client.delete(self._url, headers=self._req_headers())
        except Exception:
            logger.debug("self._client.delete 失败（旁路，已忽略）", exc_info=True)
        if self._client:
            await self._client.aclose()
        self._client = None

    def _req_headers(self) -> Dict[str, str]:
        h = dict(self._headers)
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        if self._server_proto:
            h["MCP-Protocol-Version"] = self._server_proto
        return h

    @staticmethod
    def _check_restore() -> None:
        try:
            _openapi._check_restore()
        except _openapi.LingXingOpenAPIError as exc:
            raise LingXingError(str(exc)) from exc

    def _check_current(self, body: Dict[str, Any]) -> None:
        self._check_restore()
        if self._url != _url() or self._headers["X-Mcp-Key"] != _key():
            raise LingXingError("领星 MCP 凭据已变化，结果不可用")
        if body.get("method") == "tools/call":
            kind = classify_tool(body["params"]["name"])
            if not is_master_enabled() or (kind != "read" and not is_operate_active()):
                raise LingXingError("领星 MCP 授权已变化，已发送的操作需另行核实")

    async def _post(self, body: Dict[str, Any]) -> httpx.Response:
        assert self._client is not None
        self._check_current(body)
        try:
            result = await self._client.post(self._url, headers=self._req_headers(),
                                             content=json.dumps(body, ensure_ascii=False))
            self._check_current(body)
            return result
        except httpx.HTTPError as e:
            raise LingXingError(f"领星 MCP 连接失败: {e}") from e

    async def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        body = {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": method}
        if params is not None:
            body["params"] = params
        resp = await self._post(body)
        if resp.status_code >= 400:
            raise LingXingError(f"领星 MCP HTTP {resp.status_code}: {resp.text[:200]}")
        msg = _parse_jsonrpc(resp)
        if isinstance(msg, dict) and msg.get("error"):
            err = msg["error"]
            raise LingXingError(f"领星 MCP 错误 {err.get('code')}: {err.get('message')}")
        return msg.get("result") if isinstance(msg, dict) else None

    async def _initialize(self) -> None:
        body = {
            "jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "initialize",
            "params": {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": _CLIENT_INFO,
            },
        }
        resp = await self._post(body)
        if resp.status_code >= 400:
            raise LingXingError(f"领星 MCP 初始化 HTTP {resp.status_code}: {resp.text[:200]}")
        self._session_id = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
        result = _parse_jsonrpc(resp)
        if isinstance(result, dict):
            inner = result.get("result") or {}
            self._server_proto = inner.get("protocolVersion") or _PROTOCOL_VERSION
        # Notify initialized (notification: no id, 202 expected).
        try:
            await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except LingXingError:
            logger.debug("self._post 失败（旁路，已忽略）", exc_info=True)

    async def list_tools(self) -> List[Dict[str, Any]]:
        if self._rate_limited:
            await _limiter.acquire()
        result = await self._rpc("tools/list")
        tools = (result or {}).get("tools") if isinstance(result, dict) else None
        return list(tools or [])

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> Any:
        if self._rate_limited:
            await _limiter.acquire()
        return await self._rpc("tools/call", {"name": name, "arguments": arguments or {}})


# --- public gateway API -----------------------------------------------------
async def probe(caller: str = "probe") -> Dict[str, Any]:
    """Connect with the configured key, run ``tools/list``, classify each tool.

    This is the P0 headline: it tells us the **real** tool inventory (and thus
    whether ad-write tools exist). Allowed whenever a key is present, even if
    the master switch is off — it is a read-only setup diagnostic.
    """
    t0 = time.monotonic()
    if not _key():
        _audit(caller, "tools/list", "meta", None, False, "denied", "no key")
        raise LingXingError("未配置领星 MCP 密钥，无法实测")
    try:
        async with _McpSession() as s:
            tools = await s.list_tools()
    except LingXingError as e:
        _audit(caller, "tools/list", "meta", None, False, "error", str(e),
               int((time.monotonic() - t0) * 1000))
        raise
    classified = {"read": [], "write": [], "unknown": []}
    for t in tools:
        name = t.get("name", "")
        kind = classify_tool(name)
        classified[kind].append({
            "name": name,
            "description": (t.get("description") or "")[:300],
        })
    out = {
        "tool_count": len(tools),
        "read": classified["read"],
        "write": classified["write"],
        "unknown": classified["unknown"],
        "has_write_tools": bool(classified["write"] or classified["unknown"]),
    }
    _audit(caller, "tools/list", "meta", {"count": len(tools)}, True, "ok",
           f"read={len(classified['read'])} write={len(classified['write'])} "
           f"unknown={len(classified['unknown'])}", int((time.monotonic() - t0) * 1000))
    return out


async def call_tool(tool: str, arguments: Optional[Dict[str, Any]] = None, *,
                    caller: str = "service", allow_write: bool = False) -> Any:
    """Policy-enforced tool call. P0 supports reads; writes require both the
    operate switch active AND ``allow_write`` (the P3 execution path passes it
    only after triple-review + human confirmation)."""
    arguments = arguments or {}
    if not is_master_enabled():
        _audit(caller, tool, "meta", arguments, False, "denied", "master disabled")
        raise LingXingError("领星集成未启用（总开关关闭）")
    kind = classify_tool(tool)
    if kind != "read":
        if not (allow_write and is_operate_active()):
            _audit(caller, tool, kind, arguments, False, "blocked",
                   "write blocked (operate switch off / not authorised)")
            raise LingXingError(f"写操作被拦截：{tool}（操作开关未开启或未授权）")
    t0 = time.monotonic()
    try:
        async with _McpSession() as s:
            result = await s.call_tool(tool, arguments)
    except LingXingError as e:
        _audit(caller, tool, kind, arguments, False, "error", str(e),
               int((time.monotonic() - t0) * 1000))
        raise
    _audit(caller, tool, kind, arguments, True, "ok", "",
           int((time.monotonic() - t0) * 1000))
    return result


async def call_read(tool: str, arguments: Optional[Dict[str, Any]] = None, *,
                    caller: str = "panel") -> Any:
    """Convenience for the read-only data plane (panels / AI analysis) — MCP."""
    if classify_tool(tool) != "read":
        raise LingXingError(f"{tool} 非只读工具，请走受控写通道")
    return await call_tool(tool, arguments, caller=caller, allow_write=False)


# --- OpenAPI backend (data + write operations) ------------------------------
def _openapi_limiter_for(acct_id: str) -> "_RateLimiter":
    """每个领星账号一个节流器：领星的令牌桶按账号算，两家公司的账号互不占额度。
    主账号沿用模块级的 _openapi_limiter（老代码、测试直接读它）。"""
    if acct_id == _accts.PRIMARY_ID:
        return _openapi_limiter
    lim = _openapi_limiters.get(acct_id)
    if lim is None:
        lim = _openapi_limiters[acct_id] = _RateLimiter(_openapi_limiter._min)
    return lim


_openapi_limiters: Dict[str, "_RateLimiter"] = {}


def _verify_report_account(route, payload, acct):
    # 先验证供应商原始 sid 再做号段换算，否则超界或负值可能正好落到另一已授权账号。
    endpoint = route.strip("/")
    profit = endpoint == "bd/profit/statistics/open/asin/list"
    if not profit and not endpoint.startswith("pb/openapi/newad/") and endpoint not in ("erp/sc/routing/fba/fbaStock/fbaList", "bd/productPerformance/openApi/asinList"):
        return
    stack = [payload]
    while stack:
        value = stack.pop()
        if isinstance(value, list):
            stack.extend(value)
        elif isinstance(value, dict):
            if "sid" in value:
                raw = str(value["sid"]).strip()
                if not raw.isascii() or not raw.isdigit() or len(raw) > 8 or not 0 < int(raw) < _accts.SID_SPAN:
                    raise LingXingError("报表原始店铺编号超出账号范围")
            if value.get("erp_account", acct.id) != acct.id:
                raise LingXingError("报表账号与本次请求冲突")
            if profit and "sid" not in value and value.get("storeName"):
                # 名称无法表达号段。保留实际调用账号，后续必须与名册唯一匹配。
                value["erp_account"] = acct.id
            stack.extend(v for v in value.values() if isinstance(v, (list, dict)))


async def _call_one(route: str, params: Dict[str, Any], method: str, caller: str, kind: str,
                    acct: "_accts.Account") -> Any:
    try:
        interval = max(0.05, float(_hs.get("lingxing_openapi_min_interval_ms")) / 1000.0)
    except (TypeError, ValueError):
        interval = _openapi_limiter._min
        logger.debug("读 lingxing_openapi_min_interval_ms 失败，沿用当前节流间隔", exc_info=True)
    lim = _openapi_limiter_for(acct.id)
    lim._min = interval
    version = _openapi.access_version(acct)
    await lim.acquire()
    if (not is_master_enabled() or (kind != "read" and not is_operate_active())
            or acct != _accts.by_id(acct.id) or version != _openapi.access_version(acct)):
        raise LingXingError("排队期间领星授权已变更，本次请求未发送")
    who = caller if acct.primary else f"{caller}@{acct.id}"
    t0 = time.monotonic()
    try:
        # 小时报表上游只接受活动和日期。sid 留在本地用于账号路由、缓存与回包检查。
        wire = params
        if route.strip("/") == "pb/openapi/newad/spCampaignHourData":
            wire = {k: v for k, v in params.items() if k != "sid"}
        result = await _openapi.call(route, wire, method=method, acct=acct)
    except _openapi.LingXingOpenAPIError as e:
        _audit(who, route, kind, params, False, "error", str(e),
               int((time.monotonic() - t0) * 1000))
        raise LingXingError(str(e) if acct.primary or not _accts.is_multi() else f"[{acct.name}] {e}") from e
    try:
        _verify_report_account(route, result, acct)
    except LingXingError as exc:
        _audit(who, route, kind, params, False, "error", str(exc), int((time.monotonic() - t0) * 1000))
        raise
    if route.strip("/").endswith("seller/lists") and isinstance(result, dict):
        # 验证真实编号再进行号段换算，避免负值或溢出伪装成其他账号的店铺。
        for row in result.get("data") or []:
            raw = str(row.get("sid") if isinstance(row, dict) else "").strip()
            if not raw.isascii() or not raw.isdigit() or len(raw) > 8 or not 0 < int(raw) < _accts.SID_SPAN:
                raise LingXingError("领星源店铺编号超出账号范围")
            if row.get("erp_account", acct.id) != acct.id:
                raise LingXingError("领星店铺所属账号与本次请求冲突")
    # Only the operation ticket verifies a write result against its target.
    read = kind == "read"
    _audit(who, route, kind, params, read, "ok" if read else "received",
           "" if read else "接口已返回，执行结果以工单核账为准", int((time.monotonic() - t0) * 1000))
    return result


async def call_openapi(route: str, params: Optional[Dict[str, Any]] = None, *,
                       method: str = "POST", caller: str = "service",
                       allow_write: bool = False) -> Any:
    """Policy-enforced LingXing OpenAPI call (same gating model as the MCP path).

    Reads pass when the master switch is on; writes additionally require the
    operate switch active AND ``allow_write`` (set only by the P3 execution path
    after triple-review + human confirmation).

    多账号（services/store_accounts）：参数里的 sid / sids 决定发给哪个账号；不带 sid 的
    查询发给每个启用账号再合并。只有主账号时走原来的单账号路径，一个字节都不变。"""
    params = params or {}
    if not is_master_enabled():
        _audit(caller, route, "meta", params, False, "denied", "master disabled")
        raise LingXingError("领星集成未启用（总开关关闭）")
    kind = _openapi.classify_route(route)
    if kind != "read":
        if not (allow_write and is_operate_active()):
            _audit(caller, route, kind, params, False, "blocked",
                   "write blocked (operate switch off / not authorised)")
            raise LingXingError(f"写操作被拦截：{route}（操作开关未开启或未授权）")
    if not _accts.is_multi():
        # 最后一个额外账号停用后，带该号段的读请求不能再发给主账号。
        if kind == "read":
            for key in ("sid", "sids"):
                if key in params and any(_accts.split_sid(s)[0] for s in _accts._sid_items(params[key])[1]):
                    raise LingXingError("这些店铺所属的领星账号已停用或删除")
        return await _call_one(route, params, method, caller, kind, _accts.primary())

    targets = _accts.plan(params, _accts.active())
    if not targets:
        raise LingXingError("这些店铺所属的领星账号已停用或删除")
    if kind != "read" and len(targets) > 1:
        # 写操作一次只许落一个账号：跨账号的批量写拆不出原子性，宁可拒绝
        raise LingXingError("一次写操作不能同时改两个领星账号的店铺，请分开提交")
    is_sellers = route.strip("/").endswith("seller/lists")
    results: List[tuple] = []
    errors: List[str] = []
    grants = {a.id: _openapi.access_version(a) for a, _ in targets}
    for acct, p in targets:
        try:
            if grants[acct.id] != _openapi.access_version(acct):
                raise LingXingError("领星授权在查询期间变化，请刷新后重试")
            res = await _call_one(route, p, method, caller, kind, acct)
        except LingXingError as e:
            if len(targets) == 1:
                raise
            errors.append(str(e))
            logger.warning("领星多账号调用 %s 在账号 %s 失败：%s", route, acct.id, e)
            continue
        if isinstance(res, dict):
            _accts.rewrite_sids(res, acct)
            if is_sellers:
                _accts.tag_sellers(res, acct)
        results.append((acct, res))
    if not results:
        raise LingXingError("；".join(errors) or "所有领星账号都调用失败")
    if not is_master_enabled() or any(
        acct != _accts.by_id(acct.id) or grants[acct.id] != _openapi.access_version(acct)
        for acct, _ in results
    ):
        raise LingXingError("合并前领星授权已变更，本次结果不可用")
    if len(results) > 1 and route.strip("/").startswith(("basicOpen/promotionalActivities/", "basicOpen/promotion/")):
        # 通用合并遇到异形数据会回退第一份。先确认各账号都有可合并的同形列表。
        from app.services.report_currency import promotion_shape
        try:
            if not all(isinstance(response, dict) for _, response in results):
                raise ValueError("无效的促销信封")
            shapes = {promotion_shape(response) for _, response in results}
        except ValueError as exc:
            raise LingXingError("部分账号促销列表无法核实") from exc
        if len(shapes) != 1:
            raise LingXingError("账号间促销列表格式不一致")
    if len(results) > 1 and route.strip("/") in {
            "bd/profit/statistics/open/asin/list", "erp/sc/routing/fba/fbaStock/fbaList",
            "bd/productPerformance/openApi/asinList"}:
        from app.services.report_currency import merge_reports
        try:
            merged = merge_reports([payload for _, payload in results])
        except ValueError as exc:
            raise LingXingError(str(exc)) from exc
    else:
        merged = _accts.merge(results)
    if errors and isinstance(merged, dict):
        merged = {**merged, "_account_errors": errors}
    return merged


async def call_openapi_read(route: str, params: Optional[Dict[str, Any]] = None, *,
                            method: str = "POST", caller: str = "panel") -> Any:
    if _openapi.classify_route(route) != "read":
        raise LingXingError(f"{route} 命中写标记，请走受控写通道")
    return await call_openapi(route, params, method=method, caller=caller, allow_write=False)


async def openapi_verify(caller: str = "probe") -> Dict[str, Any]:
    """End-to-end credential + signature check (token + one signed read)."""
    t0 = time.monotonic()
    try:
        res = await _openapi.verify()
    except _openapi.LingXingOpenAPIError as e:
        _audit(caller, "openapi/verify", "meta", None, False, "error", str(e),
               int((time.monotonic() - t0) * 1000))
        raise LingXingError(str(e)) from e
    _audit(caller, "openapi/verify", "meta", None, True, "ok",
           f"sellers={res.get('probe_seller_count')}", int((time.monotonic() - t0) * 1000))
    return res
