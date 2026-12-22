"""参数抽取：模型定口径、填值；程序清洗、校验、优先用属性表换算出的数。

两步：
1. ``define`` —— 给模型看属性键的出现频率 + 十几个商品的标题 / 五点，让它定这个品类真正影响买不买的参数
   （数值型带标准单位、类别型带选项）和功能点清单。
2. ``fill`` —— 分批给每个商品的标题、五点、属性表，按口径填值。

模型的输出一律过 ``clean_schema`` / ``clean_row``：不认识的参数、不在选项里的类别、离谱的数都丢掉；
数值参数优先从属性表换算，再用模型给的数。两者都缺时可按标题明确单位补容量和功率。报告会标来源。
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.insight import ai
from app.services.insight.spec import attrs as A

MAX_PARAMS = 8
MAX_FEATURES = 16
MAX_OPTIONS = 8
FILL_BATCH = 10
OTHER = "其他"
_TITLE_KEYS = {"L": {"capacity", "volume"}, "W": {"power", "wattage"}}

SCHEMA_HINT = (
    '{"params": [{"key": "英文小写下划线，如 capacity", "name": "中文名，如 容量", "type": "number 或 category",'
    ' "unit": "数值型的标准单位，只能用 L / W / V / kg / cm / h / mAh / 个 之一，没有合适的写空串",'
    ' "options": ["类别型的选项，中文，3~8 个，最后一个固定写 其他"],'
    ' "from": ["对应的属性键原文，可多个"]}],'
    ' "features": ["功能点，中文 2~8 个字，如 自动断电、防干烧，最多 16 个"]}\n'
    "参数 4~8 个：只要真正影响买家选择、各家之间有差别的（容量、功率、材质、尺寸、件数、颜色这类）；"
    "品牌、型号、条码、产地不要。功能点是「有 / 没有」的那种卖点。"
)

FILL_HINT = (
    '{"rows": {"ASIN": {"参数key": 数值或选项, …, "features": ["功能点", …]}, …}}\n'
    "数值型参数填换算成规定单位后的数字（不带单位）；类别型只能从给定选项里选，对不上写 其他；"
    "原文里没提到的参数不要写（不要猜）。features 只能从给定清单里选，原文明确说了才算有。"
)


# ── 清洗（纯函数）──────────────────────────────────────────────────────────

def _key(raw: Any) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(raw or "").strip().lower()).strip("_")[:32]


def clean_schema(data: Any) -> Dict[str, Any]:
    """模型给的口径 → {params: [...], features: [...]}；不合格的项丢掉。"""
    out: Dict[str, Any] = {"params": [], "features": []}
    if not isinstance(data, dict):
        return out
    seen = set()
    for p in data.get("params") or []:
        if not isinstance(p, dict):
            continue
        key, name = _key(p.get("key")), str(p.get("name") or "").strip()[:12]
        typ = p.get("type") if p.get("type") in ("number", "category") else None
        if not key or not name or not typ or key in seen or key == "features":
            continue
        item: Dict[str, Any] = {"key": key, "name": name, "type": typ,
                                "from": [str(x).strip()[:60] for x in (p.get("from") or []) if str(x).strip()][:4]}
        if typ == "number":
            unit = str(p.get("unit") or "").strip()
            item["unit"] = unit if unit in A.UNIT_FAMILIES else ""
        else:
            opts: List[str] = []
            for o in p.get("options") or []:
                o = str(o).strip()[:16]
                if o and o != OTHER and o not in opts:
                    opts.append(o)
            if len(opts) < 2:
                continue
            item["options"] = opts[:MAX_OPTIONS - 1] + [OTHER]
        seen.add(key)
        out["params"].append(item)
        if len(out["params"]) >= MAX_PARAMS:
            break
    feats: List[str] = []
    for f in data.get("features") or []:
        f = str(f).strip()[:12]
        if f and f not in feats:
            feats.append(f)
    out["features"] = feats[:MAX_FEATURES]
    return out


def _sane(n: float) -> bool:
    return 0 < n < 1e6


def clean_row(raw: Any, schema: Dict[str, Any], record: Dict[str, Any]) -> Dict[str, Any]:
    """一个商品的参数值：数值先从属性表换算，换不出用模型给的数；类别只收选项里的。

    返回 {"values": {key: 值}, "src": {key: "属性表" | "模型" | "标题"}, "features": [...]}。"""
    raw = raw if isinstance(raw, dict) else {}
    values: Dict[str, Any] = {}
    src: Dict[str, str] = {}
    for p in schema["params"]:
        key = p["key"]
        if p["type"] == "number":
            unit = p.get("unit") or ""
            got = _from_attrs(p, record, unit) if unit else None
            if got is not None and _sane(got):
                values[key], src[key] = got, "属性表"
                continue
            n = A.first_number(raw.get(key))
            if n is not None and _sane(n):
                values[key], src[key] = round(n, 4), "模型"
            elif raw.get(key) in (None, ""):
                n = _from_title(p, record, schema["params"], unit)
                if n is not None and _sane(n):
                    values[key], src[key] = n, "标题"
        else:
            v = str(raw.get(key) or "").strip()
            if v in p["options"]:
                values[key], src[key] = v, "模型"
    feats = [f for f in (raw.get("features") or []) if isinstance(f, str) and f in schema["features"]]
    return {"values": values, "src": src, "features": list(dict.fromkeys(feats))}


def _from_title(p: Dict[str, Any], record: Dict[str, Any], params: Sequence[Dict[str, Any]],
                unit: str) -> Optional[float]:
    if p["key"] not in _TITLE_KEYS.get(unit, ()) or sum(q.get("unit") == unit for q in params) != 1:
        return None
    value = A.title_quantity(record.get("title") or "", unit)
    # 原表没写单位（例如功率只填了 1100）时，只接受与标题明确标注的数值相符的情况。
    original = A.pick_attr(record.get("attrs") or {}, p.get("from") or [])
    if original and not (re.fullmatch(r"\d+(?:[.,]\d+)?", str(original)) and A.first_number(original) == value):
        return None
    return value


def _from_attrs(p: Dict[str, Any], record: Dict[str, Any], unit: str) -> Optional[float]:
    """属性表 → 数。多维尺寸（L x W x H）只在认得出是哪一维时取那一维；认不出不取（交给模型）。"""
    item = A.pick_attr_item(record.get("attrs") or {}, p.get("from") or [])
    if not item:
        return None
    attr_key, value = item
    if A.is_multi(value):
        axis = A.axis_of(p.get("key") or "", p.get("name") or "") if A.unit_family(unit) == "length" else None
        return A.parse_dimension(value, attr_key, axis, unit) if axis else None
    return A.parse_quantity(value, unit)


# ── 调模型 ─────────────────────────────────────────────────────────────────

def _brief(r: Dict[str, Any], bullets: int = 5, chars: int = 220) -> Dict[str, Any]:
    return {"asin": r["asin"], "title": (r.get("title") or "")[:200],
            "bullets": [b[:chars] for b in (r.get("bullets") or [])[:bullets]],
            "attrs": dict(list((r.get("attrs") or {}).items())[:24])}


async def define(records: Sequence[Dict[str, Any]], category: str) -> Tuple[Dict[str, Any], Optional[str]]:
    """定口径。返回 (schema, 错误)。"""
    sample = sorted(records, key=lambda r: -(r.get("units") or 0))[:14]
    payload = {"category": category,
               "attribute_keys": A.key_frequency(records)[:40],
               "products": [_brief(r, bullets=3, chars=160) for r in sample]}
    res = await ai.structured(
        "你是亚马逊选品分析师。下面是一个类目里销量靠前的商品：属性键在多少个商品里出现、以及部分商品的标题、五点、属性表。"
        "定出这个品类做选品时要比较的关键参数和功能点。", SCHEMA_HINT, payload)
    schema = clean_schema(res.get("data"))
    if not schema["params"]:
        return schema, res.get("error") or "模型没定出可用的参数"
    return schema, None


async def fill(records: Sequence[Dict[str, Any]], schema: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """逐批填值。返回 ({asin: clean_row}, 错误列表)。没有模型结果时只保留能从原文直接换算的数。"""
    spec = {"params": [{k: p[k] for k in ("key", "name", "type", "unit", "options") if k in p} for p in schema["params"]],
            "features": schema["features"]}
    batches = [list(records[i:i + FILL_BATCH]) for i in range(0, len(records), FILL_BATCH)]
    gate = asyncio.Semaphore(3)

    async def one(batch: List[Dict[str, Any]]) -> Dict[str, Any]:
        async with gate:
            return await ai.structured("你是亚马逊商品参数整理员。按给定口径，从每个商品的原文里读出参数值和功能点。",
                                       FILL_HINT, {"schema": spec, "products": [_brief(r) for r in batch]})
    got = await asyncio.gather(*(one(b) for b in batches))
    raw_rows: Dict[str, Any] = {}
    errors: List[str] = []
    for i, res in enumerate(got):
        data = res.get("data")
        rows = data.get("rows") if isinstance(data, dict) else None
        if isinstance(rows, dict):
            raw_rows.update({str(k).strip().upper(): v for k, v in rows.items()})
        else:
            errors.append(f"第 {i + 1} 批没填上：{(res.get('error') or '没回数据')[:100]}")
    out = {r["asin"]: clean_row(raw_rows.get(r["asin"]), schema, r) for r in records}
    return out, errors
