"""选品页「数据源」下拉：列哪些家、哪家能选、用户选的落到哪家。

单独成文件（不放进 :mod:`sources`）：这里要读关键词数据源注册表（``insight.keyword_sources``），
而 insight 那一侧又会间接用到 ``selection.sources`` —— 放一起就成了循环依赖。只有服务层（``service``）导入本模块。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.insight import keyword_sources
from app.services.selection import sources

#: 选品 SOP 离不开的几项能力：缺一项就跑不出立项结论，这样的源不给当主数据源
REQUIRED = ("discover", "market", "competitors")


def _missing_note(label: str) -> str:
    return f"选品要找细分市场、类目报告和 Top100 竞品，{label} 的选品适配还没做"


def options() -> List[Dict[str, Any]]:
    """每一家关键词数据源都列出来。

    能跑完整选品 SOP 的（登记了 :data:`REQUIRED` 能力）照实判配好没有；跑不了的也列出来、灰掉、写明缺什么 ——
    不让用户以为「没有这个选项」，也不让他选了一个跑起来才报错的。
    """
    out: List[Dict[str, Any]] = []
    for src in keyword_sources.SOURCES.values():
        caps = set(sources.CAPABILITIES.get(src.id, ()))
        if not set(REQUIRED) <= caps:
            out.append({"id": src.id, "label": src.label, "ready": False, "note": _missing_note(src.label)})
        elif sources.configured(src.id):
            spec = sources.REGISTRY.get(src.id)
            note = "直接查已授权网页" if spec and spec.explicit else ""
            out.append({"id": src.id, "label": src.label, "ready": True, "note": note})
        else:
            ok, why = src.ready()
            out.append({"id": src.id, "label": src.label, "ready": bool(ok), "note": "" if ok else why})
    for spec in sources.REGISTRY.values():
        if spec.explicit and spec.id not in keyword_sources.SOURCES and sources.configured(spec.id):
            out.append({"id": spec.id, "label": spec.label, "ready": True, "note": "直接查已授权网页"})
    return out


def all_option() -> Dict[str, Any]:
    """下拉第一项「全部已接的」：默认那家出报告，其余已接的按统一口径核对核心指标（cross_source，ADR-0072）。
    凑不够两家能比的就灰掉、写明原因。"""
    from app.services import cross_source
    n = len(cross_source.all_ids("keyword"))
    primary = sources.primary()
    return {"id": cross_source.ALL, "label": cross_source.ALL_LABEL, "ready": n >= 2 and bool(primary),
            "note": cross_source.all_note(n), "cross": n, "primary_label": sources.LABELS.get(primary or "", "")}


def cross_wanted(source: Optional[str]) -> bool:
    """这次要不要交叉验证：没选（老接口、老页面）和选了「全部已接的」要；选了某一家就只用那一家。"""
    from app.services import cross_source
    return not str(source or "").strip() or cross_source.is_all(source)


def pick(source: Optional[str]) -> str:
    """页面选的数据源 → 这次用哪家。没选 / 「全部已接的」= ``sources.primary``；选了跑不了的直接拒（不悄悄换一家）。

    抛 ValueError，信息给用户看。
    """
    from app.services import cross_source
    value = str(source or "").strip().lower()
    if not value or cross_source.is_all(value):
        chosen = sources.primary()
        if not chosen:
            raise ValueError("选品需要一家有类目数据的数据源：Sorftime（系统配置 → 市场数据 填 Key），"
                             "或在「系统配置 → 数据源」接入 Helium 10 / 西柚")
        return chosen
    row = next((r for r in options() if r["id"] == value), None)
    if row is None:
        raise ValueError(f"选品不认识数据源「{value}」")
    if not row["ready"]:
        raise ValueError(row["note"] or f"{row['label']} 现在用不了")
    return value
