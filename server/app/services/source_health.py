"""数据源健康：外部数据源（Sorftime 等）改了接口时，第一时间知道，而不是几个月后才发现面板是空的。

为什么有这一层
--------------
2026-12-02 一次全量审计查出 Sorftime 悄悄改了 6 处：日历史接口下线、两种趋势改成平铺数组、
评论翻页参数变必填、关键词详情去掉了竞品数、类目报告不再带商品清单。每一处在我们这边的表现
都不是报错，而是**静静地变成空数据或错数据** —— 类目 TOP 榜空了好几个月才被看出来。

三层，从便宜到贵：

1. **接口契约（每天，不花点数）**：拉 ``tools/list``，和 ``CONTRACT`` 登记表比 —— 我们用的接口
   还在不在、我们传的参数它还认不认、有没有新增必填参数。``CONTRACT`` 由守卫测试
   （tests/test_source_health.py）保证和代码里的真实调用一致：新加调用不登记，测试就红。
2. **金丝雀（每周，约 30 点，默认关）**：用你自己监控的关键词 / ASIN / 类目真调一遍，把结果
   交给**我们自己的解析函数**，检查该有值的字段是不是有值。返回格式一变当周就知道。
   要花数据源的点数，所以默认关，在连接中心里打开。
3. **运行时漂移（随时）**：解析函数遇到「接口回了东西，却解析出空」时调 ``drift()`` 记一笔；
   之后同一个接口解析成功调 ``ok()``，这条就自动消失。

主动检查（第 1、2 层和定时）在 ``source_canary``；本模块只管状态：记漂移、记恢复、发通知、
给连接中心 / 收件箱读。这样各数据层调 ``drift()`` / ``ok()`` 时不会反过来依赖到检查器
（2026-12-08 解耦整改，见 ADR-0062）。

三层发现的问题都进收件箱（inbox_service._source_health），新问题按「数据源连不上或接口变了」
这个通知事件推一次（同一个问题 24 小时内只推一次）。

状态存在 ``data_dir/source_health.json``（全局一份，不分用户：数据源是整台机器共用的）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional

from app.core.config import settings

logger = logging.getLogger("ivyea.services.source_health")

#: 同一个问题多久内只推一次通知
_NOTIFY_GAP_S = 24 * 3600
#: 运行时漂移多久没再出现就不再显示
_DRIFT_TTL_S = 14 * 86400
CONTRACT_EVERY_S = 24 * 3600
CANARY_EVERY_S = 7 * 86400

LABEL = {"sorftime": "Sorftime"}

# ── 1. 接口契约登记表 ────────────────────────────────────────────────────────
#: 我们调用的每个 Sorftime 接口 → 我们会传的参数 + 用在哪（出问题时告诉用户哪块受影响）。
#: 守卫测试会扫全仓库的 _safe_call / _call，接口或参数没登记就失败 —— 这张表不会过期。
CONTRACT: Dict[str, Dict[str, Any]] = {
    "product_detail": {"params": {"asin", "amz_site"},
                       "where": "ASIN 监控、ASIN 分析、选品、Listing 文案、市场调研（ASIN）、打法推荐、深度分析五个工具"},
    "product_content": {"params": {"asin", "amz_site"}, "where": "TOP 榜和 ASIN 监控的商品图、Listing 改写"},
    "product_trend": {"params": {"asin", "amz_site", "period", "query_start", "query_end", "type"},
                      "where": "市场看板「导入历史」/「按日拉」的 ASIN 销量走势、ASIN 分析、市场调研（ASIN）、流量异动"},
    "product_variations": {"params": {"asin", "amz_site"}, "where": "ASIN 监控的变体数、ASIN 分析、市场调研（ASIN）"},
    "product_reviews": {"params": {"asin", "amz_site", "page", "review_type"}, "where": "ASIN 分析的评论、市场调研（ASIN）、评论聚类"},
    "product_traffic_terms": {"params": {"asin", "amz_site", "page"},
                              "where": "ASIN 分析的流量词、市场调研（ASIN）、打法推荐、竞品反查、流量异动、Listing 改写"},
    "product_search_from_name": {"params": {"name", "amz_site"}, "where": "ASIN 监控按标题找图（兜底）"},
    "product_customers_say": {"params": {"asin", "site"}, "where": "选品分析的买家痛点、市场调研（ASIN）、评论聚类"},
    "competitor_product_keywords": {"params": {"asin", "keyword_support_site"}, "where": "ASIN 分析、Listing 文案、市场调研（ASIN）、竞品反查"},
    "keyword_detail": {"params": {"keyword", "keyword_support_site"},
                       "where": "关键词看板、市场看板记录、市场调研、选品、交叉验证、周报"},
    "keyword_trend": {"params": {"keyword", "keyword_support_site"},
                      "where": "关键词看板走势、市场看板「导入历史」、选品、周报"},
    "keyword_extends": {"params": {"keyword", "keyword_support_site"}, "where": "关键词拓展词、市场调研、打法推荐的出价、关键词竞争、周报"},
    "keyword_search_results": {"params": {"keyword", "keyword_support_site"}, "where": "市场看板搜索排行、市场调研、打法推荐、关键词竞争"},
    "category_products": {"params": {"node_id", "amz_site"}, "where": "市场看板类目 TOP 榜、选品"},
    "category_report": {"params": {"node_id", "amz_site", "query_start", "query_date"},
                        "where": "市场看板「按日拉类目销量」、选品、市场调研"},
    "category_products_extended_report": {"params": {"node_id", "amz_site"}, "where": "选品分析"},
    "category_trend": {"params": {"node_id", "amz_site"}, "where": "选品分析"},
    "category_keywords": {"params": {"node_id", "amz_site"}, "where": "选品分析"},
    "category_tree": {"params": {"amz_site"}, "where": "选品「按大类找」"},
    "category_search_from_product_name": {
        "params": {"product_name", "amz_site", "page", "price_min", "price_max", "month_sales_volume_min",
                   "month_sales_volume_max", "top3_product_sales_share_max", "amazon_owned_sales_share_max",
                   "newproduct_sales_share_min", "ratings_count_max"},
        "where": "选品「找机会」、市场看板类目解析、市场调研"},
    "category_search_from_top_node": {
        "params": {"top_node", "amz_site", "page", "price_min", "price_max", "month_sales_volume_min",
                   "month_sales_volume_max", "top3_product_sales_share_max", "amazon_owned_sales_share_max",
                   "newproduct_sales_share_min", "ratings_count_max"},
        "where": "选品「按大类找」"},
    "search_categories_broadly": {
        "params": {"amz_site", "page", "price_min", "price_max", "month_sales_volume_min",
                   "month_sales_volume_max", "top3_product_sales_share_max", "amazon_owned_sales_share_max",
                   "newproduct_sales_share_min", "ratings_count_max"},
        "where": "选品「条件海选」"},
    "potential_product": {"params": {"search_name", "amz_site"}, "where": "市场调研"},
    "similar_product_feature": {"params": {"product_name", "amz_site"}, "where": "市场调研"},
    "ali1688_similar_product": {"params": {"search_name"}, "where": "选品的 1688 货源、打法推荐没填成本时的采购价"},
    "patent_search_from_keyword": {"params": {"keyword"}, "where": "选品的专利风险"},
    "common_usage_query": {"params": set(), "where": "选品的余额显示、金丝雀扣点统计"},
}


# ── 状态文件 ─────────────────────────────────────────────────────────────────
_LOCK = threading.Lock()


def _path():
    return settings.data_dir / "source_health.json"


def _load() -> Dict[str, Any]:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except Exception:   # noqa: BLE001 —— 没有或坏了就当空的
        return {}


def _save(state: Dict[str, Any]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _src(state: Dict[str, Any], source: str) -> Dict[str, Any]:
    return state.setdefault(source, {"contract": {}, "canary": {}, "drift": {}, "ok": {}, "notified": {}})


# ── 3. 运行时漂移 ────────────────────────────────────────────────────────────
def drift(source: str, tool: str, what: str) -> None:
    """解析函数发现「接口回了东西，却解析不出该有的字段」时调。绝不上抛。"""
    try:
        key = f"{tool}:{what}"
        now = time.time()
        with _LOCK:
            state = _load()
            s = _src(state, source)
            item = s["drift"].get(key) or {"tool": tool, "what": what, "first": now, "count": 0}
            item.update(last=now, count=int(item.get("count") or 0) + 1)
            s["drift"][key] = item
            _save(state)
        logger.warning("数据源格式漂移 %s/%s：%s", source, tool, what)
        _notify_new(source, [{"key": "drift:" + key, "tool": tool, "what": what}])
    except Exception as exc:   # noqa: BLE001
        logger.debug("drift 记录失败：%s", exc)


def ok(source: str, tool: str) -> None:
    """同一个接口解析成功了：之前记的漂移就当已恢复。只在状态真有变化时写盘。"""
    try:
        with _LOCK:
            state = _load()
            s = state.get(source)
            if not s or not any(d.get("tool") == tool for d in (s.get("drift") or {}).values()):
                return
            s.setdefault("ok", {})[tool] = time.time()
            _save(state)
    except Exception as exc:   # noqa: BLE001 —— 记「恢复」失败不能影响本次取数
        logger.warning("记录 %s/%s 解析恢复失败：%s", source, tool, exc)


# ── 通知 ─────────────────────────────────────────────────────────────────────
def _notify_new(source: str, problems: List[Dict[str, Any]]) -> None:
    """只推「新出现的 / 24 小时内没推过的」问题。"""
    if not problems:
        return
    now = time.time()
    with _LOCK:
        state = _load()
        s = _src(state, source)
        fresh = [p for p in problems if now - float(s["notified"].get(p["key"]) or 0) > _NOTIFY_GAP_S]
        for p in fresh:
            s["notified"][p["key"]] = now
        if fresh:
            _save(state)
    if not fresh:
        return
    label = LABEL.get(source, source)
    title = f"{label} 接口变了：{len(fresh)} 处" if len(fresh) > 1 else f"{label} 接口变了：{fresh[0]['what']}"
    body = "\n".join(f"· {p['tool']}：{p['what']}" + (f"（影响：{CONTRACT.get(p['tool'], {}).get('where')}）"
                                                      if CONTRACT.get(p["tool"]) else "") for p in fresh[:8])
    from app.services import notify
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop:
        loop.create_task(notify.send("connection.failed", title, body, level="warn"))
    else:
        threading.Thread(target=notify.send_sync, args=("connection.failed", title, body),
                         kwargs={"level": "warn"}, daemon=True).start()


# ── 1. 契约检查 ──────────────────────────────────────────────────────────────
def diff_contract(tools: List[Dict[str, Any]], contract: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """tools/list 的结果和登记表比，返回问题列表（纯函数，测试直接喂数据）。"""
    contract = contract if contract is not None else CONTRACT
    by_name = {t.get("name"): t for t in tools if isinstance(t, dict)}
    problems: List[Dict[str, Any]] = []
    for name, spec in contract.items():
        t = by_name.get(name)
        if not t:
            problems.append({"key": f"contract:{name}:gone", "tool": name, "what": "接口已下线或改名"})
            continue
        schema = t.get("inputSchema") or {}
        props = set((schema.get("properties") or {}).keys())
        required = set(schema.get("required") or [])
        for p in sorted(set(spec["params"]) - props):
            problems.append({"key": f"contract:{name}:param:{p}", "tool": name, "what": f"不再接受参数 {p}"})
        for p in sorted(required - set(spec["params"])):
            problems.append({"key": f"contract:{name}:required:{p}", "tool": name, "what": f"新增了必填参数 {p}"})
    return problems


# ── 读状态 ───────────────────────────────────────────────────────────────────
def canary_enabled() -> bool:
    from app.core import hub_settings
    return bool(hub_settings.get("source_canary_enabled"))


def configured(source: str = "sorftime") -> bool:
    if source == "sorftime":
        from app.services.sorftime_service import api_key
        return bool(api_key())
    return False


def status(source: str = "sorftime") -> Dict[str, Any]:
    """给连接中心和收件箱用：当前还没解决的问题 + 上次检查时间。只读本地文件。"""
    s = _load().get(source) or {}
    now = time.time()
    okm = s.get("ok") or {}
    drifts = [
        {"key": "drift:" + k, "tool": d.get("tool"), "what": d.get("what"), "ts": d.get("last"), "kind": "drift"}
        for k, d in (s.get("drift") or {}).items()
        if now - float(d.get("last") or 0) < _DRIFT_TTL_S and float(d.get("last") or 0) > float(okm.get(d.get("tool")) or 0)
    ]
    contract = s.get("contract") or {}
    canary = s.get("canary") or {}
    problems = ([{**p, "ts": contract.get("checked_at"), "kind": "contract"} for p in contract.get("problems") or []]
                + [{**p, "ts": canary.get("checked_at"), "kind": "canary"} for p in canary.get("problems") or []]
                + drifts)
    for p in problems:
        p["where"] = CONTRACT.get(p.get("tool") or "", {}).get("where", "")
    return {
        "source": source, "label": LABEL.get(source, source), "configured": configured(source),
        "problems": problems,
        "contract": {k: contract.get(k) for k in ("checked_at", "error", "tools")},
        "canary": {k: canary.get(k) for k in ("checked_at", "error", "checks", "cost")},
        "canary_enabled": canary_enabled(),
    }
