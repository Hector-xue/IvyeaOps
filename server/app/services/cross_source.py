"""多家市场数据源交叉验证（市场调研 / 打法推荐）。

只配了一家就只用一家。配了两家以上，用户可以选「交叉验证」：主数据源照常跑完整采集、
写报告；同时让每一家都按**统一口径**取一遍核心指标，程序把同一个指标在各家的数并排放、
算出差多少，判成「一致 / 有出入 / 差异大」，再把这张表交给写报告的 AI。

为什么不直接拿几家的原始数据去比：各家的采集流水线调的工具和字段完全不同（Sorftime 一次
十来个工具，卖家精灵两三个），原样对不上。市场看板那一层已经有各家都实现了的统一接口
（``home_market_metrics`` / ``home_keyword_pulse`` / ``home_asin_pulse``），字段名逐字一致，
就建在那一层上。

数字由程序比，AI 只负责引用：它看到的是算好的「差 6%，一致」，不用自己去两堆 JSON 里找数。
"""
from __future__ import annotations

import asyncio
import logging
import statistics
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("ivyea.services.cross_source")

BUILTIN = {"sorftime": "Sorftime", "sellersprite": "卖家精灵"}
_KEYS = {"sorftime": "sorftime_key", "sellersprite": "sellersprite_key"}

# 一家取核心指标最多等这么久。交叉验证是附加信息，不能因为某一家慢就把整份报告拖住。
SNAPSHOT_TIMEOUT_S = 90.0
# 主数据源采完以后，最多再等交叉验证这么久；没回的那家标「先不等了」，报告照常写
GRACE_AFTER_PRIMARY_S = 20.0

# 交叉验证要的是统一口径的核心指标。自定义源光有「调研流水线」不够：关键词要「大盘指标」或
# 「关键词卡片」，ASIN 要「ASIN 卡片」，缺了就取不到可比的数，不该出现在可选项里。
_MODE_CAPS = {"keyword": ("home_market_metrics", "home_keyword_pulse"), "asin": ("home_asin_pulse",)}

# (key, 中文名, 种类)。种类决定「差多少算一致」：
#   ratio —— 按相对差：(最大 − 最小) ÷ 中位数
#   rank  —— 排名天然波动大，阈值放宽
#   rating —— 评分按绝对差（4.3 和 4.5 差 0.2 分，不是 5%）
KEYWORD_METRICS = [
    ("search_volume", "月搜索量", "ratio"),
    ("total_sales", "类目月销量", "ratio"),
    ("avg_price", "类目均价", "ratio"),
    ("cpc", "建议 CPC", "ratio"),
    ("competitors", "搜索结果竞品数", "ratio"),
]
ASIN_METRICS = [
    ("price", "价格", "ratio"),
    ("est_sales", "预估月销", "ratio"),
    ("bsr", "大类排名", "rank"),
    ("rating", "评分", "rating"),
    ("review_count", "评论数", "ratio"),
]
# 一致 / 有出入 的上限
_THRESHOLDS = {"ratio": (0.10, 0.30), "rank": (0.15, 0.40), "rating": (0.1, 0.3)}

LEVEL_ZH = {"agree": "一致", "differ": "有出入", "diverge": "差异大", "single": "只有一家", "none": "都没取到"}


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        cleaned = str(value).replace(",", "").replace("$", "").replace("%", "").strip()
        return float(cleaned) if cleaned else None
    except (TypeError, ValueError):
        return None


def _pick(row: Dict[str, Any], *keys: str) -> Optional[float]:
    for key in keys:
        value = _num(row.get(key))
        if value is not None:
            return value
    return None


# ── 「全部已接的」──────────────────────────────────────────────────────────
#
# 各报告页「数据源」下拉的第一项（2026-12-10，ADR-0072）：默认那家出报告，其余已接的每家按统一口径取一遍核心指标，
# 程序比对。选了某一家 = 只用那一家、不做交叉验证。选品、关键词策略在后端认这个值；市场调研 / 打法推荐在页面上把它
# 展开成 cross_sources（那两页的后端本来就收 cross_sources）。

ALL = "all"
ALL_LABEL = "全部已接的"


def is_all(value: Any) -> bool:
    return str(value or "").strip().lower() == ALL


def all_ids(mode: str = "keyword", surface: str = "market", first_label: str = "") -> List[str]:
    """「全部已接的」这次要比对哪几家：这个板块已配好、这个模式下能出可比数的全部。

    first_label：主数据源的名字，同名那家排第一（选品 / 关键词策略的数据源 id 和这里不是一套 —— 那边叫 helium10，
    这里是 custom:helium10 —— 按名字对上，不按 id 写特例）。"""
    rows = [s for s in configured(surface) if mode in s.get("modes", ["keyword", "asin"])]
    if first_label:
        rows.sort(key=lambda s: s.get("label") != first_label)
    return [s["id"] for s in rows]


def all_note(n: int) -> str:
    """「全部已接的」用不了时给用户的原因（凑不够两家没法比）。"""
    return "" if n >= 2 else f"能核对数字的数据源只接了 {n} 家，接两家以上才能交叉验证"


# ── 哪些源配好了 ─────────────────────────────────────────────────────────────

def configured(surface: str = "market") -> List[Dict[str, str]]:
    """这个板块现在真能取数的数据源：内置的要填了密钥，自定义的要启用且接了这个板块。"""
    from app.core import hub_settings
    from app.services import custom_source_registry as registry

    out: List[Dict[str, str]] = []
    for sid, label in BUILTIN.items():
        if str(hub_settings.get(_KEYS[sid]) or "").strip():
            out.append({"id": sid, "label": label})
    for item in registry.list_all(redact=True):
        if not (item.get("enabled", True) and surface in (item.get("surfaces") or [])):
            continue
        caps = set((item.get("capabilities") or {}).keys())
        modes = [m for m, need in _MODE_CAPS.items() if caps & set(need)]
        if modes:
            out.append({"id": registry.full_id(str(item.get("id"))), "label": str(item.get("name") or item.get("id")),
                        "modes": modes})
    for row in out:
        row.setdefault("modes", ["keyword", "asin"])   # 内置两家两种模式都有统一接口
    return out


def finish(task: "asyncio.Task", sources: List[str], got: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """收尾：都回了就用完整结果；还有没回的就不等了，已回的照用、没回的标出来。"""
    if task.done() and not task.cancelled():
        try:
            return task.result()
        except Exception:  # noqa: BLE001
            logger.debug("交叉验证收尾失败（旁路）", exc_info=True)
    else:
        task.cancel()
    return [got.get(s) or {"source": s, "label": label_of(s), "metrics": {},
                           "error": "主报告的数据已经齐了，这家还没回，这次先不等它"} for s in sources]


def label_of(source: str) -> str:
    from app.services import custom_source_registry as registry
    cfg = registry.get(source)
    if cfg:
        return str(cfg.get("name") or source)
    return BUILTIN.get(source, source)


# ── 每一家按统一口径取核心指标 ───────────────────────────────────────────────

async def _sorftime_keyword(query: str, marketplace: str) -> Dict[str, Any]:
    from app.services import category_service
    from app.services.sorftime_service import _make_client, _safe_call, record

    async with _make_client() as client:
        _, detail, err = await _safe_call(client, "keyword_detail",
                                          {"keyword": query, "keyword_support_site": marketplace}, 1)
    row = record(detail) if detail else {}
    cat = await category_service.fetch_category(query, marketplace)
    summary = cat.get("summary") or {}
    metrics = {
        "search_volume": _pick(row, "monthly_search_volume", "月搜索量", "searchVolume"),
        "cpc": _pick(row, "recommended_cpc_bid", "推荐cpc竞价", "cpc"),
        # 2026-12 起 Sorftime 的关键词详情不再给搜索结果竞品数：取不到就是 None，交叉验证会显示「只有一家」，
        # 不拿别的数顶替（口径不同的数放在一起比只会误导）。
        "competitors": _pick(row, "search_result_competitor_count", "搜索结果竞品数量"),
        "total_sales": _num(summary.get("total_sales")),
        "avg_price": _num(summary.get("avg_price")),
    }
    errors = [e for e in (err, cat.get("error")) if e]
    return {"metrics": metrics, "error": "；".join(map(str, errors)) if not any(v is not None for v in metrics.values()) else None}


async def _generic_keyword(provider: Any, query: str, marketplace: str) -> Dict[str, Any]:
    """卖家精灵和自定义源：两个统一接口各取一半。"""
    market, pulse = await asyncio.gather(
        provider.home_market_metrics(query, marketplace),
        provider.home_keyword_pulse(query, marketplace),
        return_exceptions=True,
    )
    m = market if isinstance(market, dict) else {}
    p = pulse if isinstance(pulse, dict) else {}
    detail = p.get("detail") if isinstance(p.get("detail"), dict) else {}
    metrics = {
        "search_volume": _num(m.get("search_volume")) if m.get("search_volume") is not None
        else _pick(detail, "monthly_search_volume", "searchVolume", "月搜索量"),
        "total_sales": _num(m.get("total_sales")),
        "avg_price": _num(m.get("avg_price")),
        "cpc": _pick(detail, "averageCpc", "recommended_cpc_bid", "推荐cpc竞价", "bid"),
        "competitors": _pick(detail, "products", "search_result_competitor_count"),
    }
    errors = [str(x) for x in (market, pulse) if isinstance(x, Exception)]
    errors += [str(e) for e in (m.get("error"), p.get("detail_error")) if e]
    has_any = any(v is not None for v in metrics.values())
    return {"metrics": metrics, "error": None if has_any else ("；".join(errors) or "没有返回数据")}


async def _asin(source: str, asin: str, marketplace: str) -> Dict[str, Any]:
    if source == "sorftime":
        from app.services import asin_pulse_service
        pulse = await asin_pulse_service.fetch_asin_pulse(asin, marketplace)
    else:
        pulse = await _provider(source).home_asin_pulse(asin, marketplace)
    pulse = pulse if isinstance(pulse, dict) else {}
    metrics = {key: _num(pulse.get(key)) for key, _label, _kind in ASIN_METRICS}
    has_any = any(v is not None for v in metrics.values())
    return {"metrics": metrics, "error": None if has_any else (str(pulse.get("error") or "") or "没有返回数据")}


def _provider(source: str) -> Any:
    from app.services import custom_source_provider
    custom = custom_source_provider.provider_for(source)
    if custom:
        return custom
    if source == "sellersprite":
        from app.services import sellersprite_service
        return sellersprite_service
    raise ValueError(f"不支持的数据源：{source}")


async def snapshot(source: str, mode: str, query: str, marketplace: str) -> Dict[str, Any]:
    """一家的核心指标。失败不抛，写进 error —— 一家挂了，其它家的对比照样出。"""
    label = label_of(source)
    try:
        if mode == "asin":
            got = await asyncio.wait_for(_asin(source, query.strip().upper(), marketplace), SNAPSHOT_TIMEOUT_S)
        elif source == "sorftime":
            got = await asyncio.wait_for(_sorftime_keyword(query, marketplace), SNAPSHOT_TIMEOUT_S)
        else:
            got = await asyncio.wait_for(_generic_keyword(_provider(source), query, marketplace), SNAPSHOT_TIMEOUT_S)
    except asyncio.TimeoutError:
        got = {"metrics": {}, "error": f"超过 {int(SNAPSHOT_TIMEOUT_S)} 秒没返回"}
    except Exception as exc:  # noqa: BLE001 — 交叉验证是附加信息，不能把报告拖垮
        logger.debug("交叉验证取数失败 %s", source, exc_info=True)
        got = {"metrics": {}, "error": str(exc)[:200]}
    return {"source": source, "label": label, **got}


async def collect(sources: List[str], mode: str, query: str, marketplace: str,
                  on_done: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None) -> List[Dict[str, Any]]:
    """并行取每一家；每完成一家回调一次（给界面报进度）。返回顺序和 sources 一致。"""
    async def one(src: str) -> Dict[str, Any]:
        snap = await snapshot(src, mode, query, marketplace)
        if on_done:
            try:
                await on_done(snap)
            except Exception:  # noqa: BLE001
                logger.debug("交叉验证进度回调失败（旁路）", exc_info=True)
        return snap
    return list(await asyncio.gather(*(one(s) for s in sources)))


# ── 比 ─────────────────────────────────────────────────────────────────────

def _judge(values: List[float], kind: str) -> tuple[str, float]:
    """返回 (等级, 差异)。差异：ratio/rank 是相对差（0.06 = 6%），rating 是分差。"""
    lo, hi = min(values), max(values)
    if kind == "rating":
        gap = hi - lo
    else:
        mid = statistics.median(values)
        gap = (hi - lo) / abs(mid) if mid else (0.0 if hi == lo else float("inf"))
    agree, differ = _THRESHOLDS[kind]
    level = "agree" if gap <= agree else "differ" if gap <= differ else "diverge"
    return level, gap


def compare(snaps: List[Dict[str, Any]], mode: str) -> Dict[str, Any]:
    spec = ASIN_METRICS if mode == "asin" else KEYWORD_METRICS
    ok = [s for s in snaps if not s.get("error")]
    rows: List[Dict[str, Any]] = []
    for key, label, kind in spec:
        values = {s["source"]: (s.get("metrics") or {}).get(key) for s in snaps}
        present = {k: v for k, v in values.items() if v is not None}
        if not present:
            level, gap, mid, outlier = "none", None, None, None
        elif len(present) == 1:
            level, gap, mid, outlier = "single", None, next(iter(present.values())), None
        else:
            level, gap = _judge(list(present.values()), kind)
            mid = statistics.median(present.values())
            # 三家以上才谈得上「谁偏了」：离中位数最远的那家
            outlier = None
            if len(present) >= 3 and level != "agree":
                outlier = max(present, key=lambda k: abs(present[k] - mid))
        rows.append({"key": key, "label": label, "kind": kind, "values": values,
                     "level": level, "gap": gap, "median": mid, "outlier": outlier})
    compared = [r for r in rows if r["level"] in ("agree", "differ", "diverge")]
    counts = {lv: sum(1 for r in compared if r["level"] == lv) for lv in ("agree", "differ", "diverge")}
    return {
        "mode": mode,
        "sources": [{"id": s["source"], "label": s["label"], "error": s.get("error")} for s in snaps],
        "ok_sources": len(ok),
        "rows": rows,
        "counts": counts,
        "compared": len(compared),
    }


# ── 给人看 / 给 AI 看 ────────────────────────────────────────────────────────

def _fmt(value: Optional[float], key: str) -> str:
    if value is None:
        return "—"
    if key in ("avg_price", "price", "cpc"):
        return f"{value:,.2f}"
    if key == "rating":
        return f"{value:.1f}"
    return f"{value:,.0f}"


def _gap_text(row: Dict[str, Any]) -> str:
    if row["gap"] is None:
        return ""
    if row["kind"] == "rating":
        return f"差 {row['gap']:.1f} 分"
    if row["gap"] == float("inf"):
        return "一家为 0"
    return f"差 {row['gap'] * 100:.0f}%"


def to_markdown(result: Dict[str, Any]) -> str:
    """报告开头那一段。写进报告正文，历史记录和下载的文件里都带着。"""
    sources = result["sources"]
    head = "| 指标 | " + " | ".join(s["label"] for s in sources) + " | 一致性 |"
    sep = "|---|" + "---:|" * len(sources) + "---|"
    lines = ["## 多源交叉验证", "",
             f"同一组核心指标，{len(sources)} 家数据源各取一遍，程序直接比对（不经过 AI）。", "", head, sep]
    for row in result["rows"]:
        if row["level"] == "none":
            continue
        cells = [_fmt(row["values"].get(s["id"]), row["key"]) for s in sources]
        verdict = LEVEL_ZH[row["level"]]
        gap = _gap_text(row)
        if gap:
            verdict += f"（{gap}）"
        if row.get("outlier"):
            verdict += f"，{label_of(row['outlier'])} 偏离最大"
        lines.append(f"| {row['label']} | " + " | ".join(cells) + f" | {verdict} |")
    c = result["counts"]
    lines.append("")
    if result["compared"]:
        parts = [f"{c['agree']} 项一致"]
        if c["differ"]:
            parts.append(f"{c['differ']} 项有出入")
        if c["diverge"]:
            parts.append(f"{c['diverge']} 项差异大")
        lines.append(f"**结论**：能对上的 {result['compared']} 项里，" + "、".join(parts) + "。"
                     + ("差异大的指标下文会把各家的数都列出来，不只用一家。" if c["diverge"] else ""))
    else:
        lines.append("**结论**：各家能对上的指标不足两家，这次没法交叉比对。")
    failed = [s for s in sources if s.get("error")]
    for s in failed:
        lines.append(f"\n> {s['label']} 这次没取到数据：{str(s['error'])[:120]}")
    lines.append("\n> 各家的统计口径和更新时间不同，10% 以内的出入属正常。")
    return "\n".join(lines) + "\n\n---\n\n"


_LEVEL_TONE = {"agree": "good", "differ": "warn", "diverge": "bad", "single": None}


def to_html(result: Dict[str, Any], title: str = "多源交叉验证", n: str = "") -> str:
    """下载 HTML 里的交叉验证区块：和 to_markdown 同一份内容，一致性列着色。"""
    from app.services.insight import html_kit as k

    sources = result["sources"]
    rows = []
    for row in result["rows"]:
        if row["level"] == "none":
            continue
        verdict = LEVEL_ZH[row["level"]]
        gap = _gap_text(row)
        if gap:
            verdict += f"（{gap}）"
        if row.get("outlier"):
            verdict += f"，{label_of(row['outlier'])} 偏离最大"
        rows.append([row["label"]] + [_fmt(row["values"].get(s["id"]), row["key"]) for s in sources]
                    + [k.Cell(verdict, _LEVEL_TONE.get(row["level"]))])
    c = result["counts"]
    if result["compared"]:
        parts = [f"{c['agree']} 项一致"] + ([f"{c['differ']} 项有出入"] if c["differ"] else []) \
            + ([f"{c['diverge']} 项差异大"] if c["diverge"] else [])
        summary = f"能对上的 {result['compared']} 项里，" + "、".join(parts) + "。"
    else:
        summary = "各家能对上的指标不足两家，这次没法交叉比对。"
    tail = [f"{s['label']} 这次没取到数据：{str(s['error'])[:120]}" for s in sources if s.get("error")]
    tail.append("各家的统计口径和更新时间不同，10% 以内的出入属正常。")
    return k.section(
        title,
        k.table(["指标"] + [s["label"] for s in sources] + ["一致性"], rows,
                num_cols=tuple(range(1, len(sources) + 1))),
        k.note(summary, "bad" if c.get("diverge") else None),
        k.bullets(tail),
        n=n, desc=f"同一组核心指标，{len(sources)} 家数据源各取一遍，程序直接比对（不经过 AI）。",
    )


def prompt_block(result: Dict[str, Any], primary_label: str) -> str:
    """交给写报告的 AI：怎么用这张表。"""
    return (
        "\n\n---\n多源交叉验证（程序已比对，报告开头已经放了这张表，你不要再重复画一遍）：\n"
        + to_markdown(result).replace("## 多源交叉验证", "").strip()
        + f"\n\n写报告时：主体数据来自「{primary_label}」。引用上表里的指标时——"
        "「一致」的直接用；「有出入」的用主数据源的数，并注一句其它家是多少；"
        "「差异大」的必须把各家的数都写出来，说明这个结论可信度下降，不要只挑一家的数下结论。"
        "在报告末尾的数据声明里写明本次做了几家交叉验证、哪几项差异大。"
    )
