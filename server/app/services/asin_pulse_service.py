"""Lightweight single-ASIN pulse for the home monitoring dashboard.

Uses Sorftime's ``product_detail`` (NOT ``product_report`` — that one returns
LLM orchestration instructions for every ASIN). It answers with a
``{"doc": …, "data": {…}}`` envelope whose record carries English snake_case
fields (``monthly_sales_volume``, ``star_rating``, ``top_category``:
"Kitchen & Dining (Rank: 3662)" …). The older plain-text ``字段：值`` form is
still parsed as a fallback. ``product_variations`` is fetched concurrently just
for the variant count.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

from app.services.sorftime_service import _make_client, _safe_call, record, rows

logger = logging.getLogger("ivyea.services.asin_pulse")

_NOT_FOUND = ("未查询到", "请检查")


def _parse_kv(text: str) -> Dict[str, str]:
    """Parse 'label：value' lines (full-width colon) into a dict."""
    kv: Dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if "：" in line:
            k, v = line.split("：", 1)
            k = k.strip()
            if k and k not in kv:
                kv[k] = v.strip()
    return kv


def _num(s: Any) -> Optional[float]:
    """First numeric token in a value (handles '月销量：29746', '22.48', etc.)."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"-?\d+\.?\d*", str(s).replace(",", ""))
    return float(m.group()) if m else None


def _first_cat(s: Any) -> Any:
    """Sorftime 现在给的是结构化列表，不是文本：
      · 大类 ``["Sports & Outdoors", "sporting-goods"]``（只有名称，没有排名）
      · 细分类目 ``[["Game & Trail Cameras", "3413551", 55, "20261130"], ...]``（名称、节点、排名、日期）
    取第一条；老的文本格式原样返回，交给下面按文本解析。"""
    if isinstance(s, list) and s:
        return s[0]
    return s


def _rank(s: Any) -> Optional[float]:
    """排名数字。支持结构化 ``[名称, 节点, 排名, 日期]``，以及老的文本
    'Kitchen & Dining (Rank: 3662)' / '所属大类：Sports & Outdoors（排名:23）'。"""
    s = _first_cat(s)
    if not s:
        return None
    if isinstance(s, list):
        # [名称, 节点, 排名, …]：排名在第三位；只有 [名称, slug] 的大类没有排名
        if len(s) >= 3 and isinstance(s[2], (int, float)) or (len(s) >= 3 and str(s[2]).isdigit()):
            return float(s[2])
        return None
    m = re.search(r"排名[:：]?\s*(\d+)", str(s)) or re.search(r"rank[:：]?\s*(\d+)", str(s), re.I)
    return float(m.group(1)) if m else None


def _cat_name(s: Any) -> Optional[str]:
    """类目名：结构化取第一项；文本取排名之前那段 'Sports & Outdoors（排名:23）' -> 'Sports & Outdoors'。"""
    s = _first_cat(s)
    if not s:
        return None
    if isinstance(s, list):
        return str(s[0]).strip() or None
    name = re.split(r"[（(]", str(s))[0].strip()
    return name or None


def _pick(kv: Dict[str, Any], *keys: str) -> Any:
    for k in keys:
        v = kv.get(k)
        if v not in (None, "", []):
            return v
    return None


def _normalize(detail: Any, variations: Any) -> Dict[str, Any]:
    kv: Dict[str, Any] = dict(record(detail))
    if not kv:
        if not isinstance(detail, str):
            return {"_not_found": False, "_unparsed": True}
        if any(tok in detail for tok in _NOT_FOUND) and "标题" not in detail:
            return {"_not_found": True}
        kv = dict(_parse_kv(detail))   # legacy plain-text form
        if not kv:
            return {"_not_found": False, "_unparsed": True}

    var_count: Optional[int] = None
    sub = _num(_pick(kv, "variation_count", "子体数"))
    if sub is not None:
        var_count = int(sub)
    else:
        var_rows = rows(variations)
        if var_rows:
            var_count = len(var_rows)

    # 字段名两套都认：product_detail 现在叫 category / sub_category，搜索结果叫
    # top_category / subcategory。以前只认后者，详情里的排名就一直是空的（页面 BSR 全是「—」）。
    top_cat = _pick(kv, "top_category", "category", "所属大类")
    sub_cat = _pick(kv, "subcategory", "sub_category", "所属细分类目")
    top_rank, sub_rank = _rank(top_cat), _rank(sub_cat)
    return {
        "title": _pick(kv, "title", "标题"),
        "brand": _pick(kv, "brand", "品牌"),
        "image": _pick(kv, "main_image", "image", "主图"),
        "price": _num(_pick(kv, "price", "价格")),
        # BSR 优先取大类排名；Sorftime 现在只给细分类目排名（亚马逊页面上也是这样展示：
        # 「#55 in Game & Trail Cameras」），那就用它，类目名跟着换成细分类目，不再重复显示一遍子类。
        "bsr": top_rank or sub_rank,
        "bsr_category": _cat_name(top_cat) if top_rank else _cat_name(sub_cat),
        "sub_rank": sub_rank if top_rank else None,
        "sub_category": _cat_name(sub_cat),
        "est_sales": _num(_pick(kv, "monthly_sales_volume", "月销量")),
        "rating": _num(_pick(kv, "star_rating", "星级")),
        "review_count": _num(_pick(kv, "review_count", "评论数")),
        "variations": var_count,
        "coupon": _num(_pick(kv, "coupon")),
        # Sorftime product_detail does not expose these — left N/A.
        "deal": None,
        "inventory": None,
    }


async def _image_from_search(client: Any, asin: str, marketplace: str, title: str) -> Optional[str]:
    """product_detail 不带商品图，按标题搜一次，**只认 ASIN（或父 ASIN）对得上的那一条**的主图。
    对不上就不给图 —— 宁可显示占位，也不能把别人家的图挂到这个 ASIN 上。"""
    name = re.sub(r"\s+", " ", title or "").strip()[:80]
    if not name:
        return None
    _, res, err = await _safe_call(client, "product_search_from_name", {"name": name, "amz_site": marketplace}, 3)
    if err:
        return None
    for r in rows(res):
        if asin in (str(r.get("asin") or "").upper(), str(r.get("parent_asin") or "").upper()):
            img = r.get("main_image") or r.get("image")
            return str(img) if img else None
    return None


async def _image_for(client: Any, asin: str, marketplace: str, title: str) -> Optional[str]:
    """product_detail 不带图时的补图顺序：本地记过的主图（不花点）→ product_content（1 点，按 ASIN
    直接给主图，最准）→ 按标题搜（2 点，兜底）。拿到的图记进 home_asin_image，下次就不用再查。"""
    from app.services.watchlist import store
    try:
        with store.connect() as conn:
            r = conn.execute("SELECT image FROM home_asin_image WHERE asin=? AND marketplace=?",
                             (asin.upper(), marketplace)).fetchone()
        if r and r["image"]:
            return str(r["image"])
    except Exception as exc:   # noqa: BLE001 —— 缓存读不了就去现查
        logger.debug("读商品图缓存失败 %s：%s", asin, exc)
    from app.services.category_service import _first_image
    _, res, err = await _safe_call(client, "product_content", {"asin": asin, "amz_site": marketplace}, 4)
    kv = {} if err else record(res)
    # 回的是别的 ASIN（变体合并、数据源串了）就不用 —— 宁可占位，也不挂别人家的图
    same = str(kv.get("asin") or asin).upper() == asin.upper()
    image = _first_image(kv.get("main_image")) if same else None
    if not image:
        image = await _image_from_search(client, asin, marketplace, title)
    if image:
        try:
            with store.connect() as conn:
                store.remember_images(conn, [{"asin": asin, "image": image}], marketplace)
        except Exception as exc:   # noqa: BLE001 —— 写缓存失败不影响这次返回，下次再现查
            logger.warning("写商品图缓存失败 %s：%s", asin, exc)
    return image


async def fetch_asin_pulse(asin: str, marketplace: str, known_image: Optional[str] = None) -> Dict[str, Any]:
    """Fetch + normalize one ASIN. ``error`` is set (and metric fields None)
    when product_detail failed or the ASIN isn't in Sorftime's library.

    ``known_image``：上一次快照里已经有的商品图。有就直接用，不再为了图多花一次搜索调用。"""
    async with _make_client() as client:
        detail_task = _safe_call(client, "product_detail", {"asin": asin, "amz_site": marketplace}, 1)
        var_task = _safe_call(client, "product_variations", {"asin": asin, "amz_site": marketplace}, 2)
        (_, detail, detail_err), (_, variations, _var_err) = await asyncio.gather(detail_task, var_task)
        norm_peek = None if detail_err else _normalize(detail, variations)
        image = known_image
        if not image and norm_peek and not norm_peek.get("image") and norm_peek.get("title"):
            image = await _image_for(client, asin, marketplace, str(norm_peek["title"]))

    empty = dict.fromkeys(("title", "brand", "image", "price", "bsr", "bsr_category", "sub_rank", "sub_category", "est_sales", "rating", "review_count", "variations", "coupon", "deal", "inventory"))

    if detail_err:
        return {"asin": asin, "marketplace": marketplace, "error": detail_err, **empty, "raw_report": detail}

    norm = norm_peek or _normalize(detail, variations)
    if not norm.get("image") and image:
        norm["image"] = image
    if norm.get("_not_found"):
        return {"asin": asin, "marketplace": marketplace,
                "error": "未查询到该 ASIN（可能不在 Sorftime 库中）", **empty, "raw_report": detail}
    if norm.get("_unparsed"):
        return {"asin": asin, "marketplace": marketplace,
                "error": "product_detail 返回格式异常", **empty, "raw_report": detail}

    return {
        "asin": asin, "marketplace": marketplace, "error": None,
        **{k: norm.get(k) for k in empty},
        "raw_report": detail,
    }


SNAPSHOT_METRICS: List[str] = [
    "price", "bsr", "est_sales", "rating", "review_count", "inventory",
]

# Full set persisted per snapshot so a cached card can render fully (title /
# image / category) without a fresh Sorftime call. Numeric deltas still use
# SNAPSHOT_METRICS only.
SNAPSHOT_FIELDS: List[str] = SNAPSHOT_METRICS + [
    "title", "brand", "image", "bsr_category", "sub_rank", "sub_category",
    "variations", "coupon", "deal",
]


def snapshot_payload(pulse: Dict[str, Any]) -> Dict[str, Any]:
    """Subset of a pulse result stored as a snapshot (renderable + metrics)."""
    return {k: pulse.get(k) for k in SNAPSHOT_FIELDS}
