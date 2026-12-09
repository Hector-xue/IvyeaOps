"""数据源健康的主动检查：接口契约（每天）、金丝雀（每周，默认关）和定时任务。

说明见 ``source_health`` 模块头。状态读写都在 ``source_health``，这里只负责去拉、去调、
把结果交回去 —— 检查器要用各个数据层的解析函数，而数据层又要往健康状态里报漂移，
两件事放一个模块就绕成了循环（2026-12-08 解耦整改，见 ADR-0062）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.services import source_health as _health

logger = logging.getLogger("ivyea.services.source_canary")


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
        problems, error = _health.diff_contract(tools), None
        if not tools:
            problems, error = [], "接口清单是空的（Key 不对或服务异常）"
    except Exception as exc:   # noqa: BLE001
        tools, problems, error = [], [], str(exc)[:300]
    result = {"checked_at": started, "problems": problems, "error": error, "tools": len(tools)}
    with _health._LOCK:
        state = _health._load()
        _health._src(state, source)["contract"] = result
        _health._save(state)
    _health._notify_new(source, problems)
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
    with _health._LOCK:
        state = _health._load()
        _health._src(state, source)["canary"] = result
        _health._save(state)
    _health._notify_new(source, problems)
    return result


# ── 后台定时 ─────────────────────────────────────────────────────────────────
async def tick(now: Optional[float] = None) -> List[str]:
    """该跑的跑一下，返回跑了哪些（测试用）。"""
    now = now or time.time()
    ran: List[str] = []
    if not _health.configured("sorftime"):
        return ran
    s = _health._load().get("sorftime") or {}
    if now - float((s.get("contract") or {}).get("checked_at") or 0) > _health.CONTRACT_EVERY_S:
        await check_contract("sorftime")
        ran.append("contract")
    if _health.canary_enabled() and now - float((s.get("canary") or {}).get("checked_at") or 0) > _health.CANARY_EVERY_S:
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
