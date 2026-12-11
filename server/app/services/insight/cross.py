"""报告引擎里的多源交叉验证（市场调研、关键词策略共用）。

比对逻辑本身在 :mod:`app.services.cross_source`（各家按统一口径取核心指标、程序判一致 / 有出入 / 差异大）；
这里只管报告引擎这一层：取数失败写成提醒不拖垮主报告、把比对表放进文档结构、给 AI 的事实里带上结论。
原来写在 insight/market.py 里，关键词策略也要用，挪出来共用（2026-12-10，ADR-0072）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.insight import doc as D
from app.services.insight import jobs


async def run(ctx: jobs.Ctx, mode: str, query: str, site: str, ids: List[str]) -> Optional[Dict[str, Any]]:
    """按给定的几家（第一家是主数据源）取数比对；凑不够两家、或取数失败，写一条提醒返回 None。"""
    from app.services import cross_source
    if len(ids) < 2:
        ctx.warn("交叉验证：能比对的数据源不足两家，这次没做")
        return None
    try:
        snaps = await cross_source.collect(ids, mode, query, site)
        return cross_source.compare(snaps, mode)
    except Exception as exc:  # noqa: BLE001 — 交叉验证失败不影响主报告
        ctx.warn(f"交叉验证没做成：{str(exc)[:160]}")
        return None


def facts(cross: Dict[str, Any]) -> List[str]:
    """给 AI 的事实：每个指标的结论（都没取到的不列）。"""
    return [f"{r['label']}：{r['level']}" for r in cross.get("rows") or [] if r["level"] != "none"]


def section(cross: Dict[str, Any]) -> Dict[str, Any]:
    """交叉验证表放进文档结构。"""
    from app.services import cross_source
    tone = {"agree": "good", "differ": "warn", "diverge": "bad"}
    rows = []
    for row in cross.get("rows") or []:
        if row["level"] == "none":
            continue
        verdict = cross_source.LEVEL_ZH[row["level"]]
        gap = cross_source._gap_text(row)
        rows.append([row["label"]] + [cross_source._fmt(row["values"].get(x["id"]), row["key"]) for x in cross["sources"]]
                    + [D.cell(verdict + (f"（{gap}）" if gap else ""), tone=tone.get(row["level"]))])
    fails = [f"{x['label']} 没取到：{str(x['error'])[:120]}" for x in cross["sources"] if x.get("error")]
    return D.section("交叉验证", [
        D.table(["指标"] + [x["label"] for x in cross["sources"]] + ["一致性"], rows,
                num=list(range(1, len(cross["sources"]) + 1)), sheet="交叉验证"),
        D.items(fails + ["各家统计口径和更新时间不同，10% 以内的出入属正常。"]),
    ], desc=f"同一组核心指标，{len(cross['sources'])} 家数据源各取一遍，程序直接比对（不经过 AI）", key="cross")
