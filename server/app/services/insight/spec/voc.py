"""差评按参数归因：哪个参数段的差评里，哪个问题被提得最多。

步骤：头部 K 个商品各取一页差评（Sorftime ``product_reviews`` Negative，每个 5 点）→ 复用评论聚类的
``reviews.tag`` 打主题（主题名统一、编号程序校验）→ 模型把每个主题对到一个参数（对不上写 null）→
程序算「每个参数段里，提到这个问题的差评占这一段差评的比例」。

报告里的话术照这个口径：「在 ≤1.0 L 这一段，32% 的差评在说 容量小」—— 不是「改了容量能少 32% 差评」，
那是推断，交给定义书去写，并且要说明是推断。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.insight import ai
from app.services.insight import metrics as M

MIN_PRODUCTS = 2        # 一段里至少这么多个商品，这一段的差评率才谈得上「参数规律」

MAP_HINT = ('{"map": {"差评主题原文": "参数 key，或 null"}}\n'
            "每个主题对到一个最直接相关的参数（买家抱怨的是这个参数造成的）；不是参数造成的（物流、客服、做工偶发）写 null。")


def clean_map(data: Any, topics: Sequence[str], keys: Sequence[str]) -> Dict[str, Optional[str]]:
    """模型的对应关系 → {主题: 参数 key 或 None}；编的主题、不存在的 key 一律当 None。"""
    raw = data.get("map") if isinstance(data, dict) and isinstance(data.get("map"), dict) else {}
    out: Dict[str, Optional[str]] = {}
    for t in topics:
        k = raw.get(t)
        out[t] = k if isinstance(k, str) and k in keys else None
    return out


def by_segment(hits: Dict[str, List[int]], owners: Sequence[str], topic_param: Dict[str, Optional[str]],
               labels: Dict[str, Tuple[Dict[str, str], List[str]]]) -> List[Dict[str, Any]]:
    """每个对上参数的主题：各段差评里提到它的比例。

    hits：{主题: [差评下标]}；owners[i]：第 i 条差评属于哪个 ASIN；labels：{参数 key: ({asin: 段}, 段顺序)}。"""
    total = len(owners)
    out = []
    for topic, idx in hits.items():
        key = topic_param.get(topic)
        if not idx or not key or key not in labels:
            continue
        label_of, order = labels[key]
        rows = []
        for seg in order:
            in_seg = [i for i, o in enumerate(owners) if label_of.get(o) == seg]
            if not in_seg:
                continue
            n_topic = sum(1 for i in idx if label_of.get(owners[i]) == seg)
            rows.append({"segment": seg, "reviews": len(in_seg), "products": len({owners[i] for i in in_seg}),
                         "topic": n_topic, "rate": M.pct(n_topic, len(in_seg))})
        if not rows:
            continue
        # 拿来比的段至少各有 MIN_PRODUCTS 个商品，且至少两段：否则「这一段差评多」其实是「这个商品差评多」
        solid = [r for r in rows if r["products"] >= MIN_PRODUCTS]
        reliable = len(solid) >= 2
        pool = solid if reliable else rows
        worst = max(pool, key=lambda r: r["rate"] or 0)
        best = min(pool, key=lambda r: r["rate"] if r["rate"] is not None else 101)
        out.append({"topic": topic, "param": key, "count": len(idx), "share": M.pct(len(idx), total),
                    "segments": rows, "worst": worst["segment"], "best": best["segment"] if len(pool) > 1 else None,
                    "reliable": reliable})
    out.sort(key=lambda x: (not x["reliable"], -x["count"]))
    return out


async def map_topics(topics: Sequence[str], schema: Dict[str, Any]) -> Tuple[Dict[str, Optional[str]], Optional[str]]:
    keys = [p["key"] for p in schema["params"]]
    if not topics:
        return {}, None
    res = await ai.structured("你是亚马逊产品经理。下面是一个品类的差评主题和这个品类的关键参数，把每个主题对到最相关的参数。",
                              MAP_HINT, {"topics": list(topics),
                                         "params": [{"key": p["key"], "name": p["name"]} for p in schema["params"]]})
    return clean_map(res.get("data"), topics, keys), res.get("error")
