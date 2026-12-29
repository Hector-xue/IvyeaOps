"""共享层的数据源直通：任何 Agent 都能调 ops 里配好的数据源 MCP 的**原生工具**。

为什么要直通而不只给几个封装好的工具：深度分析、打法报告的提示词是按 Sorftime 原生工具写的
（「依次调用 keyword_detail、keyword_trend…」）。IvyeaAgent 自己挂着这些 MCP，换成 Claude /
Codex 后它们手里没有 —— 而把 Sorftime / 卖家精灵的 key 抄进每家 Agent 的配置，等于把密钥撒得到处都是。

所以 ops 做中转：Agent 只拿本机令牌，调 ``ivyea_datasource_call(source, tool, arguments)``，
ops 用自己保管的 key 去调真正的数据源，原样把结果交回。参数规整（驼峰转下划线、英国站 UK→GB）
沿用各数据源服务里已有的规则。
"""
from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from typing import Any, Optional

logger = logging.getLogger("ivyea.services.shared_layer.datasources")

#: 交回给 Agent 的单次结果上限。Sorftime 的类目报告能有几百 KB，整包塞进上下文只会挤掉正事
_RESULT_MAX = 60_000
turn_result: ContextVar[Any] = ContextVar("shared_result", default=None)


# Provider catalogs can include mutations (e.g. favorite_keyword). Never let a
# read token pass an arbitrary method to a provider, even on a cache hit.
_BUILTIN_READS = {
    "sorftime": frozenset({
        "ali1688_similar_product", "category_keywords", "category_name_search",
        "category_report", "category_report_from_history", "category_search_from_product_name",
        "category_search_from_top_node", "category_tree", "category_trend",
        "competitor_product_keywords", "get_favorite_keyword", "get_favorite_keyword_dict",
        "get_time", "keyword_detail", "keyword_extends",
        "keyword_list", "keyword_list_from_history", "keyword_search_results",
        "keyword_trend", "potential_product", "product_detail",
        "product_ranking_trend_by_keyword", "product_report", "product_reviews",
        "product_search", "product_search_from_history", "product_traffic_terms",
        "product_trend", "product_variations", "search_categories_broadly",
        "similar_product_feature", "tiktok_author", "tiktok_category_name_search",
        "tiktok_category_report", "tiktok_product_detail", "tiktok_product_trend",
        "tiktok_product_video", "tiktok_product_video_author", "tiktok_similar_product",
        "walmart_category_report_by_node_id", "walmart_get_favorite_keyword", "walmart_get_favorite_keyword_dict",
        "walmart_keyword_detail", "walmart_keyword_extends", "walmart_keyword_list",
        "walmart_keyword_search_results", "walmart_product_detail_by_product_id", "walmart_product_traffic_terms",
        "walmart_product_trend_by_product_id", "walmart_product_variations_by_product_id", "product_detail_list",
    }),
    "sellersprite": frozenset({
        "keyword_research", "keyword_research_trends", "aba_research_trend", "keyword_purchases",
        "asin_detail", "asin_sales_trend", "traffic_keyword_stat", "market_research",
        "market_product_concentration",
    }),
}


def _reads(source: str, cfg: dict) -> set | frozenset:
    return _BUILTIN_READS[source] if source in _BUILTIN_READS else _registered(cfg)


def _registered(cfg: dict) -> set:
    names = set()
    for spec in (cfg.get("capabilities") or {}).values():
        for step in (spec, *(spec.get("steps") or [])):
            names.update(t for t in (step.get("tool"), step.get("extra_tool")) if t)
    return names


def _builtin(source: str) -> Optional[dict]:
    """内置数据源的连接配置（custom_source_mcp.session 认的格式）；没配 key 返回 None。"""
    from app.core import hub_settings
    if source == "sorftime":
        from app.services import sorftime_service
        key = sorftime_service.api_key()
        if not key:
            return None
        return {"url": sorftime_service._SORFTIME_BASE, "auth": {"mode": "query", "name": "key", "value": key},  # noqa: SLF001
                "handshake": True, "timeout": 90}
    if source == "sellersprite":
        key = str(hub_settings.get("sellersprite_key") or "").strip()
        if not key:
            return None
        from app.services import sellersprite_service
        return {"url": sellersprite_service._BASE, "auth": {"mode": "query", "name": "secret-key", "value": key},  # noqa: SLF001
                "handshake": True, "timeout": 90}
    return None


_LABELS = {"sorftime": "Sorftime", "sellersprite": "卖家精灵"}


def sources() -> list[dict]:
    """现在能用的数据源（只列配了 key 的）。"""
    out = [{"id": sid, "label": label} for sid, label in _LABELS.items() if _builtin(sid)]
    try:
        from app.services import custom_source_registry
        for item in custom_source_registry.list_all(redact=True):
            if item.get("enabled", True):
                out.append({"id": custom_source_registry.full_id(str(item.get("id"))),
                            "label": str(item.get("name") or item.get("id"))})
    except Exception:  # noqa: BLE001
        logger.debug("读自建数据源失败（旁路）", exc_info=True)
    return out


def _config(source: str) -> dict:
    cfg = _builtin(source)
    if cfg:
        return cfg
    from app.services import custom_source_registry
    custom = custom_source_registry.get(source)
    if custom:
        return custom
    known = "、".join(s["id"] for s in sources()) or "（一个都没配）"
    raise LookupError(f"没有可用的数据源 {source!r}。现在能用的：{known}")


def _normalize(source: str, arguments: dict) -> dict:
    if source == "sorftime":
        from app.services import sorftime_service
        return sorftime_service.normalize_args(arguments)
    return arguments


def _params(schema: Any) -> list[str]:
    """参数名，必填的带 *。"""
    if not isinstance(schema, dict):
        return []
    req = set(schema.get("required") or [])
    return [f"{k}*" if k in req else k for k in (schema.get("properties") or {})]


async def list_tools(source: str, query: str = "", names: Optional[list[str]] = None) -> dict:
    """工具清单，两段式（2026-12-16：Helium 10 有 214 个工具，整份带参数说明 1MB，一调就把上下文撑爆）。

    - 默认：每个工具只给名字、一句说明、参数名（必填带 *）；``query`` 按名字 / 说明里的词筛。
    - ``names``：只给这几个工具的完整 inputSchema（调用前看参数用）。
    """
    from app.services import custom_source_transport as _tx    # MCP / REST 同一份协议
    cfg = _config(source)
    async with _tx.session(cfg) as state:
        tools = await _tx.list_tools(state)
    allowed = _reads(source, cfg)
    tools = [t for t in tools if t.get("name") in allowed]
    if names:
        wanted = set(names)
        found = [{"name": t.get("name"), "description": str(t.get("description") or "")[:1500],
                  "inputSchema": t.get("inputSchema") or {}} for t in tools if t.get("name") in wanted]
        missing = sorted(wanted - {t["name"] for t in found})
        return {"tools": found, **({"missing": missing} if missing else {})}
    words = [w for w in str(query or "").lower().split() if w]
    rows = []
    for t in tools:
        desc = str(t.get("description") or "")
        hay = f"{t.get('name')} {desc}".lower()
        if words and not all(w in hay for w in words):
            continue
        rows.append({"name": t.get("name"), "description": desc.split("\n")[0][:160],
                     "params": _params(t.get("inputSchema"))})
    return {"total": len(tools), "matched": len(rows), "tools": rows,
            "hint": "要某个工具的完整参数说明：再调一次并传 tool=<工具名>（多个用逗号）"}


async def call(source: str, tool: str, arguments: dict) -> Any:
    from app.services import custom_source_transport as _tx, warehouse
    if not tool:
        raise ValueError("tool 不能为空")
    cfg = _config(source)
    if tool not in _reads(source, cfg):
        raise PermissionError("这项工具没有登记为取数能力")
    args = _normalize(source, arguments or {})
    wh = warehouse.for_source(source, "relay")   # 数据仓（和报告那条分开存：客户端不同，返回形状不保证一样）：有效期内问过同样的就直接给，不再扣数据源的点
    hit = wh.lookup(tool, args) if wh else None
    from app.services.custom_source_mcp import checked_payload
    if hit is not None:
        result = checked_payload(tool, hit.data) if not _tx.is_rest(cfg) else hit.data
    else:
        async with _tx.session(cfg) as state:
            result = await _tx.call_tool(state, tool, args)
        if not _tx.is_rest(cfg):
            checked_payload(tool, result)
        if wh:
            wh.remember(tool, args, result)
    turn = turn_result.get()
    if turn:
        from app.services.capabilities import results
        shaped, more = results.shape(turn.owner, result)
        if more:
            if more.get("result_id"):
                turn.results.add(more["result_id"])
            return {"source": source, "tool": tool, "result": shaped, "truncated": more}
        return result
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > _RESULT_MAX:
        return {"truncated": True, "chars": len(text), "head": text[:_RESULT_MAX],
                "hint": "结果太长只给了前一段；需要更细的数据请换更具体的参数再调"}
    return result


def tool_name_hint() -> str:
    """写给非 IvyeaAgent 的提示：老提示词里的 ``mcp_<源>_<工具>`` 该怎么调。"""
    names = "、".join(s["id"] for s in sources()) or "（暂无）"
    return ("数据源工具调用方式：提示词里写的 `mcp_sorftime_<工具名>` / `mcp_sellersprite_<工具名>` 这类名字，"
            "在你这里统一用 ivyea-ops 的 `ivyea_datasource_call` 调用，参数 source=数据源 id（如 sorftime）、"
            "tool=<工具名>（去掉前缀）、arguments=原参数。不确定参数时先用 `ivyea_datasource_tools` 看工具清单。"
            f"当前可用数据源：{names}。")
