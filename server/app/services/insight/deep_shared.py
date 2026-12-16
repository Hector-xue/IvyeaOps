"""深度分析几个工具共用的收尾：插入 AI 解读、附数据声明和页眉。从 deep.py 拆出来，
评论聚类（reviews.py）也用 —— 两边各自 import 这里，免得 deep ↔ reviews 互相引用。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.insight import ai, common as C, jobs, keyword_sources
from app.services.insight.market import _insert_ai


def finish(ctx: jobs.Ctx, doc: Dict[str, Any], facts: Dict[str, Any], res: Dict[str, Any], site: str,
           calls: List[Dict[str, Any]], spent: int, after_key: str = "verdict", extra: Optional[List[str]] = None,
           source: str = "sorftime") -> Dict[str, Any]:
    src = keyword_sources.get(source)
    _insert_ai(doc, res, after_key=after_key)
    doc["sections"].append(C.declaration(src.label, spent, calls, extra, unit=src.unit))
    doc["meta"] = f"数据源 {src.label} · 站点 {site} · 约扣 {spent} {src.unit}" + (f" · AI {res['provider']}" if res.get("provider") else "")
    return {"doc": doc, "facts": facts, "ai": res, "calls": calls, "spent": spent}


async def interpret(ctx: jobs.Ctx, task: str, structure: str, facts: Dict[str, Any], limit: int = 700) -> Dict[str, Any]:
    ctx.step("ai", "running")
    res = await ai.interpret(task, structure, facts, limit=limit)
    ctx.step("ai", "ok" if res["text"] else "error", res.get("error") or "")
    return res
