"""An opt-in read projection. Filter before archiving, card generation and MCP serialization."""
from __future__ import annotations

from . import values
from .warehouse import SUM_METRICS


TOOLS = {
    "bi.status": "查看本机 API 日表覆盖范围、行数及报表币种。首尾日期不保证中间连续。",
    "bi_query": "本机 API 经营汇总和每日趋势，含销售、广告、退款、预计及结算毛利。比率是小数。"
                "仅全部授权店铺，无商品明细。指定原币 report_currency 或折算目标 currency，不能同时指定。",
    "bi_margin_diagnosis": "本机 API 汇总的预计订单毛利率变动，分解单品与结构影响。只对完整可比期间计算。",
}
_METRICS = (*SUM_METRICS, "matched_rows", "aov", "cvr", "ad_cvr", "ctr", "cpc", "acos", "tacos",
            "roas", "ad_order_share", "ad_sales_share", "margin", "settled_margin", "refund_rate",
            "return_rate", "buy_box")


def restricted(spec):
    name = spec["name"]
    props = {"source": {"type": "string", "enum": ["api"], "description": "只读本机 API 历史，无在线请求"}}
    if name != "bi.status":
        params = spec["parameters"]["properties"]
        props.update({k: params[k] for k in ("start", "end", "currency", "report_currency")})
    if name == "bi_query":
        props["view"] = {"type": "string", "enum": ["overview"]}
    return {**spec, "description": TOOLS[name],
            "parameters": {"type": "object", "properties": props, "required": ["source"]}}


def _pick(item, *keys):
    return {k: item[k] for k in keys if k in item and type(item[k]) in (str, float, int, bool, type(None))}


def _metrics(row):
    return {**_pick(row, *_METRICS, "day", "quality", "complete", "metric_quality"),
            "missing_fields": [k for k in row.get("missing_fields", []) if k in _METRICS or k == "buy_box_percentage"]}


def project(name, raw):
    if name == "bi.status":
        coverage = raw["coverage"]
        rows = coverage["stores"]
        return {"source": "api", **_pick(raw, "business_end", "currency"),
                "currencies": [c for c in raw["currencies"] if c in values.CURRENCIES],
                "coverage": {"rows": int(coverage["rows"]),
                             "first": min((r["first"] for r in rows), default=None),
                             "last": max((r["last"] for r in rows), default=None)}}
    if name not in TOOLS or raw.get("source") != "api" or raw.get("sids"):
        raise ValueError("查询不属于本机历史汇总")
    out = _pick(raw, "source", "start", "end", "currency", "prev_start", "prev_end", "quality",
                "metric_quality", "source_warning", "days", "complete_days", "prev_quality",
                "prev_complete_days", "comparison_note")
    if raw.get("fx"):
        out["conversion"] = _pick(raw["fx"], "source", "target", "missing")
    if name == "bi_margin_diagnosis":
        return {**out, **_pick(raw, "units", "margin", "margin_prev", "delta_pts", "rate_pts", "mix_pts",
                               "amount", "amount_prev", "profit", "profit_prev")}
    out.update(totals=_metrics(raw["totals"]), series=[_metrics(r) for r in raw["series"]])
    for k in ("missing_dates", "prev_missing_dates"):
        out[k] = list(raw[k])
    if raw.get("other_currency_coverage"):
        out["other_currencies"] = sorted({r["currency"] for r in raw["other_currency_coverage"]
                                          if r["currency"] in values.CURRENCIES})
        out["note"] = "缺日另有其他原币种记录，不能跨币相加或按零补齐。"
    if "prev" in raw:
        prev = raw["prev"]
        out["prev"] = {**_pick(prev, "start", "end"), "totals": _metrics(prev["totals"]),
                       "series": [_metrics(r) for r in prev["series"]]}
    return out
