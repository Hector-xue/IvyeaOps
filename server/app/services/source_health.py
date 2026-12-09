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
from typing import Any, Callable, Dict, List, Optional, Tuple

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


async def _tools_list(source: str) -> List[Dict[str, Any]]:
    if source != "sorftime":
        raise ValueError(f"不支持的数据源：{source}")
    from app.services.sorftime_service import _HEADERS, _make_client, _url
    async with _make_client() as client:
        resp = await client.post(_url(), json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                                 headers=_HEADERS)
    text = resp.text
    body = json.loads(text[text.find("{"): text.rfind("}") + 1])
    if body.get("error"):
        raise RuntimeError(str(body["error"].get("message") or body["error"]))
    return list((body.get("result") or {}).get("tools") or [])


async def check_contract(source: str = "sorftime") -> Dict[str, Any]:
    started = time.time()
    try:
        tools = await _tools_list(source)
        problems, error = diff_contract(tools), None
        if not tools:
            problems, error = [], "接口清单是空的（Key 不对或服务异常）"
    except Exception as exc:   # noqa: BLE001
        tools, problems, error = [], [], str(exc)[:300]
    result = {"checked_at": started, "problems": problems, "error": error, "tools": len(tools)}
    with _LOCK:
        state = _load()
        _src(state, source)["contract"] = result
        _save(state)
    _notify_new(source, problems)
    return result


# ── 2. 金丝雀 ────────────────────────────────────────────────────────────────
CheckFn = Callable[[Any], List[str]]


async def _samples(client: Any, site: str) -> Dict[str, str]:
    """金丝雀用的样本：优先用用户自己监控的东西（数据一定是他关心、也一定存在的），
    一样都没有就从一个通用词起步现找。"""
    from app.services import category_service as cs
    from app.services.watchlist import store
    from app.services.sorftime_service import _safe_call, rows
    kw = asin = node = ""
    try:
        with store.connect() as conn:
            r = conn.execute("SELECT keyword FROM home_keyword WHERE marketplace=? AND data_source='sorftime' "
                             "ORDER BY ts LIMIT 1", (site,)).fetchone()
            kw = r["keyword"] if r else ""
            r = conn.execute("SELECT asin FROM home_watch WHERE marketplace=? AND data_source='sorftime' "
                             "ORDER BY (kind='own') DESC, ts LIMIT 1", (site,)).fetchone()
            asin = r["asin"] if r else ""
            r = conn.execute("SELECT node_id FROM home_market_node WHERE data_source='sorftime' AND node_id!='' "
                             "ORDER BY ts DESC LIMIT 1").fetchone()
            node = r["node_id"] if r else ""
    except Exception as exc:   # noqa: BLE001 —— 本地缓存读不到就用下面的默认词 / 现搜
        logger.debug("金丝雀取样本失败：%s", exc)
    kw = kw or "yoga mat"
    if not asin:
        _, res, _ = await _safe_call(client, "keyword_search_results", {"keyword": kw, "keyword_support_site": site}, 1)
        asin = next((str(x.get("asin") or "") for x in rows(res) if x.get("asin")), "")
    if not node and asin:
        node, _, _, _ = await cs._resolve_node(client, asin, site)
    return {"keyword": kw, "asin": asin, "node": node, "site": site}


def _canary_checks(s: Dict[str, str]) -> List[Tuple[str, Dict[str, Any], CheckFn]]:
    """(接口, 参数, 检查函数)。检查函数用**我们自己的解析函数**处理真实返回，返回问题描述列表。"""
    from app.services import category_service as cs
    from app.services import market_traffic_service as mts
    from app.services.selection import parse as sp
    from app.services.sorftime_service import record, rows

    def need(cond: bool, what: str) -> List[str]:
        return [] if cond else [what]

    def detail(r: Any) -> List[str]:
        kv = record(r)
        return (need(bool(kv.get("title")), "商品详情没有标题") + need(kv.get("price") is not None, "商品详情没有价格")
                + need(kv.get("monthly_sales_volume") is not None, "商品详情没有月销")
                + need(bool(sp.node_of_product_detail(r)[0]), "商品详情读不出类目节点"))

    a, k, node, site = s["asin"], s["keyword"], s["node"], s["site"]
    checks: List[Tuple[str, Dict[str, Any], CheckFn]] = []
    if a:
        checks += [
            ("product_detail", {"asin": a, "amz_site": site}, detail),
            ("product_content", {"asin": a, "amz_site": site},
             lambda r: need(bool(cs._first_image(record(r).get("main_image"))), "读不出主图")),
            ("product_trend", {"asin": a, "amz_site": site},
             lambda r: need(bool(mts.parse_product_trend(r)), "月销走势解析为空")),
            ("product_reviews", {"asin": a, "amz_site": site, "page": 1},
             lambda r: need(any(x.get("content") or x.get("title") for x in rows(r)), "评论列表为空或没有正文")),
            ("competitor_product_keywords", {"asin": a, "keyword_support_site": site},
             lambda r: need(any(x.get("keyword") for x in rows(r)), "竞品关键词为空")),
        ]
    if k:
        checks += [
            ("keyword_detail", {"keyword": k, "keyword_support_site": site},
             lambda r: (need(mts._parse_search_volume(r) is not None, "读不出月搜索量")
                        + need(record(r).get("cpc") is not None or record(r).get("recommended_cpc_bid") is not None, "读不出 CPC")
                        + need(fp_competition(r) is not None, "读不出首页坑位竞争（竞争度靠它算）"))),
            ("keyword_trend", {"keyword": k, "keyword_support_site": site},
             lambda r: need(bool(mts.parse_keyword_trend(r)), "搜索量走势解析为空")),
            ("keyword_search_results", {"keyword": k, "keyword_support_site": site},
             lambda r: need(any(x.get("asin") and x.get("price") is not None for x in rows(r)), "搜索排行没有 ASIN / 价格")),
            ("keyword_extends", {"keyword": k, "keyword_support_site": site},
             lambda r: need(any(x.get("keyword") and x.get("monthly_search_volume") is not None for x in rows(r)),
                            "拓展词没有月搜索量")),
        ]
    if node:
        checks += [
            ("category_products", {"node_id": node, "amz_site": site},
             lambda r: need(sum(1 for x in rows(r) if x.get("asin") and cs._first_image(x.get("main_image"))) >= 10,
                            "类目 TOP 榜少于 10 个带图商品")),
            ("category_report", {"node_id": node, "amz_site": site},
             lambda r: need(sp.category_report(r).get("top100_units") is not None, "类目报告读不出 Top100 月销")),
            ("category_trend", {"node_id": node, "amz_site": site},
             lambda r: need(bool(sp.category_trend(r)), "类目走势解析为空")),
        ]
    checks.append(("category_tree", {"amz_site": site},
                   lambda r: need(any(x.get("node_id") and x.get("category_name") for x in rows(r)), "类目树为空")))
    return checks


def fp_competition(detail: Any) -> Optional[float]:
    """关键词竞争度 0~100：首页「总坑位」里平均每个位置几个 ASIN 在抢（r），
    竞争度 = 100 × (1 − 1/r)。r=1 → 0，r=2.46 → 59，r=4 → 75。
    Sorftime 2026 年起去掉了 search_result_competitor_count，原来按竞品数算的口径用不了了。"""
    from app.services.sorftime_service import record
    arr = record(detail).get("pit_competition_of_fp")
    if not isinstance(arr, list):
        return None
    for item in arr:
        parts = [x.strip() for x in str(item).split(",")]
        if len(parts) >= 4 and ("总" in parts[0] or parts[0].lower().startswith("total")):
            try:
                ratio = float(parts[3])
            except ValueError:
                return None
            return round(max(0.0, min(100.0, 100 * (1 - 1 / ratio))), 1) if ratio > 0 else None
    return None


async def run_canary(source: str = "sorftime", site: str = "US") -> Dict[str, Any]:
    from app.services.sorftime_service import _make_client, _safe_call, record
    started = time.time()
    problems: List[Dict[str, Any]] = []
    error = None
    cost = None
    n = 0
    samples: Dict[str, str] = {}
    try:
        async with _make_client() as client:
            async def left() -> Optional[float]:
                _, d, _ = await _safe_call(client, "common_usage_query", {}, 1)
                v = record(d).get("credit_left")
                return float(v) if isinstance(v, (int, float)) else None
            before = await left()
            samples = await _samples(client, site)
            checks = _canary_checks(samples)
            n = len(checks)
            gate = asyncio.Semaphore(4)

            async def one(tool: str, args: Dict[str, Any], fn: CheckFn) -> None:
                async with gate:
                    _, res, err = await _safe_call(client, tool, args, 1)
                if err:
                    problems.append({"key": f"canary:{tool}:error", "tool": tool, "what": f"调用失败：{str(err)[:120]}"})
                    return
                try:
                    for what in fn(res):
                        problems.append({"key": f"canary:{tool}:{what}", "tool": tool, "what": what})
                except Exception as exc:   # noqa: BLE001 —— 解析函数自己崩了也是格式变了
                    problems.append({"key": f"canary:{tool}:crash", "tool": tool, "what": f"解析出错：{exc}"[:160]})
            await asyncio.gather(*(one(t, a, f) for t, a, f in checks))
            after = await left()
            if before is not None and after is not None:
                cost = int(before - after)
    except Exception as exc:   # noqa: BLE001
        error = str(exc)[:300]
    result = {"checked_at": started, "problems": sorted(problems, key=lambda p: p["key"]), "error": error,
              "checks": n, "cost": cost, "samples": samples}
    with _LOCK:
        state = _load()
        _src(state, source)["canary"] = result
        _save(state)
    _notify_new(source, problems)
    return result


# ── 读状态 ───────────────────────────────────────────────────────────────────
def canary_enabled() -> bool:
    from app.core import hub_settings
    return bool(hub_settings.get("source_canary_enabled"))


def configured(source: str = "sorftime") -> bool:
    from app.services.selection import sources
    return sources.configured(source)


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


# ── 后台定时 ─────────────────────────────────────────────────────────────────
async def tick(now: Optional[float] = None) -> List[str]:
    """该跑的跑一下，返回跑了哪些（测试用）。"""
    now = now or time.time()
    ran: List[str] = []
    if not configured("sorftime"):
        return ran
    s = _load().get("sorftime") or {}
    if now - float((s.get("contract") or {}).get("checked_at") or 0) > CONTRACT_EVERY_S:
        await check_contract("sorftime")
        ran.append("contract")
    if canary_enabled() and now - float((s.get("canary") or {}).get("checked_at") or 0) > CANARY_EVERY_S:
        await run_canary("sorftime")
        ran.append("canary")
    return ran


async def scheduler_loop() -> None:
    await asyncio.sleep(180)   # 等启动稳定
    while True:
        try:
            await tick()
        except Exception as exc:   # noqa: BLE001 —— 健康检查自己挂了不能拖垮服务
            logger.warning("数据源健康检查失败：%s", exc)
        await asyncio.sleep(3600)

