"""所有数据源的一份总清单：内置的几家 + 用户自己接的（Helium 10、西柚这类自定义 MCP）。

内置几家的名单在 source_builtins（底层，谁都能引）；这里只做汇总（要读连接状态、智能体的 MCP）。

为什么要有这一份（2026-12-16）：能力市场「授权」页写死了四家，「MCP」页只读智能体自己的
``~/.ivyea/mcp.json``，连接中心「市场数据」只探测三家内置的 —— 后来按「自定义数据源」接进来的
Helium 10、西柚哪儿都不算，用户以为漏接了。各处要的是同一件事：**有哪些数据源、填没填、
上次检查好不好、智能体怎么用得到它**，就从这里取，别再各写一份名单。

这个模块只读：不出网（探测在 connections._check_market 里做，结果落在连接状态缓存，这里读缓存）。
所以放心在页面请求里调。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.source_builtins import BUILTINS, Builtin

_AUTH_LABEL = {"oauth": "账号登录授权", "header": "请求头令牌", "bearer": "访问令牌",
               "query": "API Key", "none": "不需要", "auto": "API Key"}


def _builtin_configured(b: Builtin) -> Optional[bool]:
    """填了没有。名单里既没键也没判断函数的（亚马逊：凭据在 IvyeaAgent 那边）返回 None，只能看上次检查。"""
    from app.core import hub_settings as hs
    keys = b.keys or ((b.key,) if b.key else ())
    if any(str(hs.get(k) or "").strip() for k in keys):
        return True
    if b.configured_by:
        import importlib
        mod, fn = b.configured_by.split(":")
        return bool(getattr(importlib.import_module(mod), fn)())
    return False if keys else None


def _custom_configured(item: Dict[str, Any]) -> tuple[bool, str]:
    """(填好了没有, 没好时的状态)。item 是脱敏后的配置。"""
    auth = item.get("auth") or {}
    mode = str(auth.get("mode") or "auto")
    if mode == "oauth":
        from app.services import mcp_oauth
        st = mcp_oauth.status(str(item.get("url") or ""))
        if not st.get("connected"):
            return False, "login"
        if st.get("expired"):
            return False, "expired"
        return True, ""
    if mode == "none":
        return True, ""
    return bool(auth.get("value_set") or item.get("headers_set")), ""


def _custom_use(item: Dict[str, Any]) -> str:
    """自定义源能干什么：按它实际接上的能力写（配置里的 note 是自动配置的过程说明，不是用途）。"""
    from app.services.custom_source_registry import cap_label
    caps = [cap_label(c) for c in (item.get("capabilities") or {})]
    if not caps:
        return "自己接的数据源（MCP / REST，还没接上任何板块）"
    return "、".join(caps[:4]) + (f" 等 {len(caps)} 项" if len(caps) > 4 else "")


def _agent_servers() -> Dict[str, Dict[str, Any]]:
    try:
        from app.services import agent_mcp
        return {r["name"]: r for r in agent_mcp.list_servers()}
    except Exception:  # noqa: BLE001 —— 读不到就当没有，不影响清单本身
        return {}


def _checks() -> tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """(市场数据卡里每一家的检查结果 按 key, 各连接卡的缓存 按 id)。"""
    from app.services import connections
    state = connections._load_state()  # noqa: SLF001 —— 同一功能的两半，只读缓存
    market = state.get("market") or {}
    per = {str(s.get("key")): {**s, "checked_at": market.get("checked_at")}
           for s in ((market.get("extra") or {}).get("sources") or []) if isinstance(s, dict)}
    return per, state


def _status(configured: Optional[bool], check: Optional[Dict[str, Any]], *, pending: str = "") -> Dict[str, Any]:
    if pending == "login":
        return {"status": "unset", "status_label": "没登录授权"}
    if pending == "expired":
        return {"status": "bad", "status_label": "登录已过期", "detail": "到系统配置 → 数据源重新登录一次"}
    if configured is False:
        return {"status": "unset", "status_label": "未配置"}
    if check and check.get("ok") is not None:
        if check.get("ok"):
            return {"status": "ok", "status_label": "可用", "checked_at": check.get("checked_at")}
        return {"status": "bad", "status_label": str(check.get("kind_label") or check.get("summary") or "检查没通过"),
                "detail": str(check.get("detail") or ""), "checked_at": check.get("checked_at")}
    if configured is None:
        return {"status": "unknown", "status_label": "还没检查过"}
    return {"status": "set", "status_label": "已填写，还没检查"}


def catalog() -> List[Dict[str, Any]]:
    """全部数据源，内置的在前。不含任何密钥。"""
    from app.services import custom_source_registry as registry
    from app.services.shared_layer import endpoint

    market, state = _checks()
    servers = _agent_servers()
    relay_on = endpoint.SERVER_NAME in servers
    customs = registry.list_all(redact=True)
    wired = {str(c.get("id")) for c in customs if c.get("enabled", True)}
    rows: List[Dict[str, Any]] = []

    for b in BUILTINS:
        configured = _builtin_configured(b)
        check = market.get(b.key) if b.market else (state.get(b.conn) if b.conn else None)
        # 没配的不算直连：~/.ivyea/mcp.json 里可能还留着清空密钥前同步进去的那台（同步只增不删）
        direct = b.agent_server if b.agent_server in servers and configured is not False else ""
        relay = b.relay or (b.custom_id in wired if b.custom_id else False)
        rows.append({
            "id": b.id, "label": b.label, "kind": "builtin", "use": b.use, "auth": b.auth,
            "configured": configured, "enabled": True,
            **_status(configured, check),
            "agent": {"ivyea": f"direct:{direct}" if direct else ("native" if b.agent_native and configured is not False
                      else "relay" if relay and relay_on and configured else "none"),
                      "others": "relay" if relay and configured else "none"},
        })

    merged = {b.custom_id for b in BUILTINS if b.custom_id}
    for item in customs:
        if str(item.get("id")) in merged:
            continue
        sid = registry.full_id(str(item.get("id")))
        enabled = bool(item.get("enabled", True))
        ok, pending = _custom_configured(item)
        mode = str((item.get("auth") or {}).get("mode") or "auto")
        status = (_status(ok, market.get(sid), pending=pending) if enabled
                  else {"status": "off", "status_label": "已停用"})
        usable = enabled and ok
        rows.append({
            "id": sid, "label": str(item.get("name") or item.get("id")), "kind": "custom",
            "use": _custom_use(item),
            "auth": _AUTH_LABEL.get(mode, "API Key"), "configured": ok, "enabled": enabled, **status,
            "agent": {"ivyea": "relay" if usable and relay_on else "none", "others": "relay" if usable else "none"},
        })
    return rows
