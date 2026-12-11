"""审计（智能体取证型）的「数据源」选项：用哪家的数据取证。

和报告类不同，审计不是程序按固定接口取数，而是智能体经共享层调已接好的数据源工具自己取证 ——
所以这里不换适配器，只决定**告诉智能体优先用哪一家**：

- ``""``（默认）= 全部已接的：智能体按技能说明自己挑，和加这个选项之前完全一样；
- 指定一家 = 证据优先从它取，它给不了的项才用别家补，报告里写明每项数据的出处。

候选就是报告类主数据源那张登记表（``insight.keyword_sources``：Sorftime / Helium 10 / 西柚），
配好没有也照它判 —— 不在这里另写一份「谁算配好」。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List

logger = logging.getLogger("ivyea.services.audit_sources")

#: 不指定 = 全部已接的数据源
ALL = ""
ALL_LABEL = "全部已接的"


def _registry() -> Dict[str, Any]:
    from app.services.insight import keyword_sources
    return keyword_sources.SOURCES


def options() -> List[Dict[str, Any]]:
    """选择器的选项：第一项是「全部已接的」；其余每家照实判配好没有，没配好的列出来、灰掉、写明缺什么。"""
    rows: List[Dict[str, Any]] = [{"id": ALL, "label": ALL_LABEL, "ready": True, "note": ""}]
    for src in _registry().values():
        try:
            ok, why = src.ready()
        except Exception:  # noqa: BLE001 —— 判不出来按没配好处理，不让一家的异常拖垮整个选择器
            logger.warning("判断数据源 %s 是否就绪失败", getattr(src, "id", "?"), exc_info=True)
            ok, why = False, "暂时判断不了这个数据源能不能用"
        rows.append({"id": src.id, "label": src.label, "ready": bool(ok), "note": "" if ok else (why or "未就绪")})
    return rows


def clean(source: Any) -> str:
    """校验页面传来的数据源：空 = 全部已接的；不认识或没配好抛 ValueError（原因给用户看）。"""
    value = str(source or "").strip().lower()
    if not value:
        return ALL
    src = _registry().get(value)
    if src is None:
        names = "、".join(s.label for s in _registry().values())
        raise ValueError(f"不认识的数据源「{value}」，可选：{ALL_LABEL}、{names}")
    ok, why = src.ready()
    if not ok:
        raise ValueError(f"{src.label} 现在用不了：{why or '未就绪'}")
    return src.id


def label(source: str) -> str:
    if not source:
        return ALL_LABEL
    src = _registry().get(source)
    return src.label if src is not None else source


def brief(source: str) -> str:
    """拼进审计任务说明的那一段。不写任何一家智能体的工具名（怎么找数据源工具是适配器 / 共享层的事）。"""
    if not source:
        return ""
    name = label(source)
    return (f"\n\n**数据源**：这次指定用「{name}」取证。证据优先从 {name} 取；它给不了的项（它没有的指标）"
            f"再用别的已接数据源补，并在报告里写明每一项数据来自哪个数据源，不要把别家的数据算到 {name} 头上。"
            "哪家都取不到的照实写「未获取到」。")
