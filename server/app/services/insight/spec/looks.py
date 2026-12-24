"""外观：主图走看图通道，按固定选项归类颜色 / 风格 / 形态，程序按类聚合销量和评分。

选项是固定的（不让模型自由起名），不同批次的结果才能放在一起数。看图档位不够「看懂画面」时整步跳过并说明，
不拿本地量化读数冒充（那只能量出亮度色块，说不出风格）。
"""
from __future__ import annotations

import asyncio
import statistics
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.insight import ai

COLORS = ("黑色", "白色", "银色/金属", "灰色", "透明/玻璃", "彩色", "木纹/原木", "其他")
STYLES = ("简约现代", "复古", "工业/专业", "可爱/卡通", "奢华", "户外/运动", "其他")
SHAPES_HINT = "形态用 2~6 个中文字自己概括（如 圆柱、方形、扁平、带支架）"
BATCH = 4
MAX_PRODUCTS = 40

PROMPT = (
    "这是 {n} 个亚马逊同类商品的主图，按顺序编号 1~{n}。逐张判断商品本身（不是背景）的外观，"
    "只输出 JSON：{{\"items\": [{{\"i\": 1, \"color\": \"…\", \"style\": \"…\", \"shape\": \"…\"}}, …]}}。"
    f"color 只能从 {list(COLORS)} 里选；style 只能从 {list(STYLES)} 里选；{SHAPES_HINT}。看不清写 其他。"
)


def clean_items(data: Any, n: int) -> Dict[int, Dict[str, str]]:
    """看图结果 → {序号(1 起): {color, style, shape}}；选项外的值归「其他」，越界编号丢掉。"""
    items = data.get("items") if isinstance(data, dict) else data
    out: Dict[int, Dict[str, str]] = {}
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        try:
            i = int(it.get("i"))
        except (TypeError, ValueError):
            continue
        if not 1 <= i <= n:
            continue
        color, style = str(it.get("color") or "").strip(), str(it.get("style") or "").strip()
        out[i] = {"color": color if color in COLORS else "其他", "style": style if style in STYLES else "其他",
                  "shape": str(it.get("shape") or "").strip()[:8] or "其他"}
    return out


def clusters(looks: Dict[str, Dict[str, str]], products: Sequence[Dict[str, Any]], dim: str) -> List[Dict[str, Any]]:
    """按某一维（color / style / shape）聚合：商品数、供给占比、销量占比、平均评分。按销量占比排。"""
    have = [p for p in products if p["asin"] in looks]
    total_units = sum(p.get("units") or 0 for p in have)
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for p in have:
        groups.setdefault(looks[p["asin"]][dim], []).append(p)
    out = []
    for name, ps in groups.items():
        units = sum(p.get("units") or 0 for p in ps)
        ratings = [p["rating"] for p in ps if p.get("rating") is not None]
        supply = round(len(ps) / len(have) * 100, 1) if have else None
        share = round(units / total_units * 100, 1) if total_units else None
        out.append({"name": name, "products": len(ps), "supply_share": supply, "unit_share": share,
                    "index": round(share / supply, 2) if share is not None and supply else None,
                    "avg_rating": round(statistics.mean(ratings), 2) if ratings else None})
    out.sort(key=lambda x: -(x["unit_share"] or 0))
    return out


async def see(products: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, str]], Optional[str]]:
    """返回 ({asin: {color, style, shape}}, 跳过 / 失败的原因)。"""
    from app.services.listing.ai import _collect_vision, has_semantic_vision, vision_tier_label
    from app.services.listing.common import _img_datauri_from_url
    if not has_semantic_vision():
        return {}, f"看图只到「{vision_tier_label()}」，看不懂外观风格，这一步跳过"
    picked = [p for p in products if p.get("image")][:MAX_PRODUCTS]
    if not picked:
        return {}, "没有主图可看"
    batches = [picked[i:i + BATCH] for i in range(0, len(picked), BATCH)]
    gate = asyncio.Semaphore(2)
    errors: List[str] = []

    async def one(batch: List[Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
        async with gate:
            imgs = await asyncio.gather(*(_img_datauri_from_url(p["image"]) for p in batch))
            pairs = [(p, d) for p, d in zip(batch, imgs) if d]
            if not pairs:
                errors.append("这一批主图都没下载下来")
                return {}
            try:
                text = await _collect_vision(PROMPT.format(n=len(pairs)), [d for _, d in pairs])
            except Exception as exc:  # noqa: BLE001 — 看图失败要照实说，不能当成「没东西可看」
                errors.append(str(exc)[:160])
                return {}
            got = clean_items(ai.parse_json(text), len(pairs))
            if not got:
                errors.append("看图结果读不出来：" + (text or "")[:80])
            return {pairs[i - 1][0]["asin"]: v for i, v in got.items()}
    results = await asyncio.gather(*(one(b) for b in batches))
    looks: Dict[str, Dict[str, str]] = {}
    for r in results:
        looks.update(r)
    err = None
    if errors:
        err = (f"{len(errors)}/{len(batches)} 批主图没看成（{errors[0]}）" if looks else f"主图都没看成：{errors[0]}")
    return looks, err
