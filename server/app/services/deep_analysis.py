"""分析工具（深度分析）：五个诊断工具的业务逻辑 + 分析报告历史库。

原来全部写在 ``routers/deep_analysis.py`` 里，于是 Agent 工具要跑一次分析只能拼路由的
请求模型去调路由函数，ASIN 详情页（routers/asin）要查历史只能读路由的私有连接函数
（2026-12-08 解耦整改，见 docs/decisions/0062）。

流式的两个工具（评论聚类 / Listing 批量改写）产出事件字典，编码成 SSE 是路由的事。
Tools:
  1. keyword    — 关键词竞争分析 (market_get_keyword_competition)
  2. competitor — 竞品反查 (market_get_asin_keyword_signals)
  3. traffic    — 流量异动诊断 (analyze_traffic_anomaly)
  4. reviews    — 评论聚类 (AI agent analysis)
  5. listing    — Listing 批量改写 (listing service)
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from typing import Any, AsyncGenerator, Dict, List

from app.core.errors import ServiceError
from app.services import report_history, sif_service

logger = logging.getLogger("ivyea.services.deep_analysis")

# ── History (analysis reports) ────────────────────────────────────────────────
HISTORY_MAX = 60
_HIST_INITED: set = set()
_DEEP_TOOLS = {"keyword": "关键词竞争分析", "competitor": "竞品反查", "traffic": "流量异动诊断"}


def history_db_path() -> str:
    from app.core.security import user_data_dir
    return str(user_data_dir() / "deep_analysis_history.sqlite3")


def history_connect() -> sqlite3.Connection:
    path = history_db_path()
    conn = sqlite3.connect(path, isolation_level=None, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        report_history.enable_wal(conn)
        if path not in _HIST_INITED:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS deep_history (
                    id        TEXT PRIMARY KEY,
                    tool      TEXT NOT NULL,
                    title     TEXT NOT NULL DEFAULT '',
                    query     TEXT NOT NULL,
                    country   TEXT NOT NULL DEFAULT 'US',
                    provider  TEXT NOT NULL DEFAULT '',
                    elapsed_s REAL NOT NULL DEFAULT 0,
                    ts        INTEGER NOT NULL,
                    report    TEXT NOT NULL DEFAULT ''
                )
            """)
            report_history.initialize_managed(conn, path, "deep_history")
            _HIST_INITED.add(path)
    except Exception:
        conn.close()
        raise
    return conn


def save_history(*, tool: str, title: str, query: str, country: str = "US", provider: str = "",
                 elapsed_s: float = 0.0, ts: int | None = None, report: str = "",
                 entry_id: str = "") -> str:
    ts = int(ts if ts is not None else time.time())
    entry_id = entry_id or uuid.uuid4().hex
    return report_history.store(
        history_connect, "deep_history", HISTORY_MAX, id=entry_id,
        tool=tool, title=title, query=query, country=country, provider=provider,
        elapsed_s=elapsed_s, ts=ts, report=report)["id"]


def list_history() -> List[dict]:
    rows = report_history.read(history_connect, "deep_history", HISTORY_MAX)
    for row in rows:
        del row["version"]
    return rows


def delete_history(entry_id: str) -> dict:
    return report_history.delete(history_connect, "deep_history", entry_id)


def history_mentioning(asin: str, limit: int = 20) -> List[Dict[str, Any]]:
    """查询对象里提到这个 ASIN 的分析记录（ASIN 详情页用）。"""
    conn = history_connect()
    try:
        rows = conn.execute(
            "SELECT id, tool, title, query, country, ts FROM deep_history "
            "WHERE upper(query) LIKE ? ORDER BY ts DESC LIMIT ?", (f"%{asin}%", limit)).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


async def generate_report(tool: str, query: str, country: str = "US") -> dict:
    """Run one structured analysis (keyword/competitor/traffic), synthesize a
    Markdown narrative, persist it to the 分析工具 history, and return it. Used by
    the IvyeaAgent bridge. Synthesis skips ivyea-agent (anti-recursion)."""
    tool = (tool or "").strip().lower()
    if not (query or "").strip():
        raise ValueError("query (keyword or ASIN) is required")
    country = (country or "US").strip().upper()
    # Sorftime 配好了就走统一报告引擎（程序算数、AI 只解读，报告进「分析工具」新历史，带 HTML/Excel 下载）
    from app.services.insight import bridge
    kind = {"keyword": "deep_keyword", "competitor": "deep_competitor", "traffic": "deep_traffic",
            "reviews": "deep_reviews", "listing": "deep_listing", "spec": "deep_spec"}.get(tool)
    if kind and bridge.available():
        key = {"keyword": "keyword", "listing": "asins", "spec": "query"}.get(tool, "asin")
        res = await bridge.run(kind, {key: query.strip(), "site": country})
        return {"id": res["id"], "tool": tool, "title": res["job"].get("kind_label") or tool, "query": query,
                "country": country, "elapsed_s": res["elapsed_s"], "report": res["report"],
                "saved_to": "insight_jobs", "verdict": res["job"].get("verdict")}
    label = _DEEP_TOOLS.get(tool)
    if not label:
        raise ValueError(f"unsupported tool: {tool} (keyword/competitor/traffic/reviews/listing/spec；后三个需要配好 Sorftime)")
    start = time.time()
    if tool == "keyword":
        data = await sif_service.keyword_competition(query, country, "")
    elif tool == "competitor":
        data = await sif_service.competitor_keyword_signals(query, country, "lately", "7")
    else:
        data = await sif_service.traffic_anomaly(query, country)
    from app.services import ai_synthesis_service
    prompt = (f"你是亚马逊数据分析专家。基于以下「{label}」的结构化数据，写一份简洁、有结论的中文分析报告"
              f"（对象：{query}，站点：{country}），用 Markdown 表格 + 要点呈现，只用数据里的真实数字，"
              f"缺失标 N/A。\n\n数据：\n{json.dumps(data, ensure_ascii=False)[:24000]}")
    report = (await ai_synthesis_service.generate_text(prompt)).strip()
    if not report:
        raise RuntimeError("AI 合成返回空")
    elapsed = round(time.time() - start, 1)
    entry_id = save_history(tool=tool, title=label, query=query, country=country,
                            elapsed_s=elapsed, report=report)
    return {"id": entry_id, "tool": tool, "title": label, "query": query,
            "country": country, "elapsed_s": elapsed, "report": report}


# ── 1~3. 结构化工具（结果按 JSON 存进历史）─────────────────────────────────

def _save_structured_history(tool: str, query: str, country: str,
                             elapsed_s: float, data: dict) -> dict:
    """Persist a structured (JSON) tool result. provider='sorftime' + JSON
    report is what the frontend history view keys on to re-render the
    structured result view instead of a Markdown report."""
    try:
        save_history(tool=tool, title=_DEEP_TOOLS.get(tool, tool), query=query,
                     country=country, provider="sorftime", elapsed_s=elapsed_s,
                     report=json.dumps(data, ensure_ascii=False))
    except Exception as exc:
        logger.warning("分析已完成，历史未保存 (%s)", type(exc).__name__)
        return {"ok": True, "data": data, "history_saved": False, "warning": "分析已完成，历史未保存，请保留本次结果"}
    return {"ok": True, "data": data, "history_saved": True}


async def keyword_competition(keyword: str, country: str = "US", asin: str = "") -> dict:
    """关键词竞争格局分析，返回 Top ASIN、集中度、可进入性评估。"""
    start = time.time()
    try:
        data = await sif_service.keyword_competition(keyword, country, asin)
        return _save_structured_history("keyword", keyword, country, round(time.time() - start, 1), data)
    except Exception as exc:
        raise ServiceError(502, f"Sorftime 调用失败：{exc}")


async def competitor_lookup(asin: str, country: str = "US", time_type: str = "lately", time_value: str = "7") -> dict:
    """竞品 ASIN 流量词反查，返回关键词信号、排名演变、健康分级。"""
    start = time.time()
    try:
        data = await sif_service.competitor_keyword_signals(asin, country, time_type, time_value)
        return _save_structured_history("competitor", asin, country, round(time.time() - start, 1), data)
    except Exception as exc:
        raise ServiceError(502, f"Sorftime 调用失败：{exc}")


async def traffic_diagnosis(asin: str, country: str = "US") -> dict:
    """ASIN 流量下跌根因分析，自动识别异常窗口并逐层拆因。"""
    start = time.time()
    try:
        data = await sif_service.traffic_anomaly(asin, country)
        return _save_structured_history("traffic", asin, country, round(time.time() - start, 1), data)
    except Exception as exc:
        raise ServiceError(502, f"Sorftime 调用失败：{exc}")


# ── 4~5. 流式工具（AI 原生采集 + 合成）──────────────────────────────────────

async def _native_events(phase: str, query: str, site: str, prompt: str,
                         *, tool: str, title: str) -> AsyncGenerator[dict, None]:
    from app.services import ai_synthesis_service

    start = time.time()
    yield {"type": "phase", "phase": phase}
    collected: list[str] = []
    provider_used = ""
    try:
        async for prov, chunk in ai_synthesis_service.synthesize_native(
            "asin", query, site, prompt_override=prompt
        ):
            if prov == "_attempt":
                yield {"type": "attempt", "provider": chunk}
            elif prov == "error":
                yield {"type": "error", "detail": chunk}
                return
            else:
                collected.append(chunk)
                provider_used = prov
                yield {"type": "token", "text": chunk, "provider": prov}
        elapsed = round(time.time() - start, 1)
        report = "".join(collected).strip()
        if report:
            save_history(tool=tool, title=title, query=query,
                         country=site, provider=provider_used,
                         elapsed_s=elapsed, report=report)
        yield {"type": "done", "provider": provider_used or "hermes", "elapsed_s": elapsed}
    except (report_history.HistoryUnavailable, report_history.HistoryConflict):
        yield {"type": "error", "detail": "分析已完成，历史未保存，请保留本次结果"}
    except Exception as exc:
        yield {"type": "error", "detail": str(exc)}


def review_events(asin: str, country: str = "US") -> AsyncGenerator[dict, None]:
    """评论聚类分析 — 差评差异化成因识别与修复建议。"""
    prompt = f"""你是一位 Amazon 产品评论分析专家。
请对 ASIN {asin}（站点 {country}）的评论进行聚类分析：

1. 收集该 ASIN 的评论数据（使用 sorftime product_reviews 工具）
2. 对差评（1-3星）进行主题聚类，识别 Top 5 差评原因
3. 对好评（4-5星）进行主题聚类，识别 Top 3 产品优势
4. 针对每个差评原因，给出具体的改进建议（Listing 文案优化 / 产品改进 / 售后策略）
5. 输出格式：
   - 差评聚类表格：主题 | 占比 | 典型评论摘要 | 改进建议
   - 好评聚类表格：主题 | 占比 | 可利用的卖点
   - 优先级排序的行动建议

请用中文输出，数据尽量用表格呈现。"""
    return _native_events("collecting", asin, country, prompt, tool="reviews", title="评论聚类")


def listing_rewrite_events(asins: List[str], marketplace: str = "US",
                           fields: List[str] | None = None, style: str = "professional") -> AsyncGenerator[dict, None]:
    """批量 Listing 改写 — 多 ASIN 标题/五点/QA 批量生成。"""
    fields = list(fields or ["title", "bullets"])
    asin_list = ", ".join(asins)
    fields_str = ", ".join(fields)

    prompt = f"""你是一位 Amazon Listing 文案专家。
请对以下 ASIN 进行批量文案改写：{asin_list}
站点：{marketplace}
改写字段：{fields_str}
改写风格：{style}

要求：
1. 先抓取每个 ASIN 的现有 Listing 内容
2. 分析各 ASIN 的卖点差异和目标受众
3. 针对每个 ASIN 逐一改写指定字段
4. 改写原则：
   - 标题：亚马逊 2026-07-27 新规所有品类 ≤75 字符（含空格），核心关键词放前 60 字符，只写「它是什么」；放不下的属性进商品亮点
   - 商品亮点（Item Highlights）：≤125 字符，短语逗号分隔，放标题里没有的核心词
   - 五点：每点150-200字符，以利益点开头，融入关键词
   - 描述：情感化叙述，突出使用场景
   - QA：预测买家常见问题并给出专业回答
5. 输出格式：每个 ASIN 独立一节，包含改写前后对比

请用中文输出分析过程，英文输出改写文案。"""
    return _native_events("rewriting", asin_list, marketplace, prompt,
                          tool="listing_rewrite", title="Listing 批量改写")
