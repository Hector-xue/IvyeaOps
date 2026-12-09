"""竞品拆解：把竞品的标题、五点、主图**真的读一遍、拆开**，再交给文案生成。

以前的「竞品分析」只是把 Sorftime 的销量/评分/关键词 JSON 截 3000 字塞进提示词，
竞品写了什么、怎么写的、图上讲了什么，一样都没看。现在分三层：

1. 抓原文：每个竞品 ASIN 抓一次商品页（标题、五点、主图），抓不到的写明原因；
2. 程序先算结构（不花模型钱、可复算）：标题长度是否超 75、前 60 字放了什么、五点有没有小标题、
   五点平均长度、几家共同用的词；
3. 模型拆解（一次调用，只回 JSON）：每家的标题公式、主打角度、硬参数、弱点；几家的共同打法、
   空白点、我们的标题/亮点该怎么避开同质化。主图走看图路由（全局智能体能看就它看），
   只做到「本地度量」档时语义拆解明说跳过，不编。

所有失败都记进 ``errors``，界面照实显示「哪一家、哪一步、为什么」。
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import Counter
from typing import Any, Optional

logger = logging.getLogger("ivyea.services.listing.competitor_teardown")

TITLE_MAX = 75
_STOP = {
    "the", "and", "for", "with", "from", "your", "you", "that", "this", "into", "are", "our", "use", "of",
    "to", "in", "on", "a", "an", "or", "by", "is", "it", "as", "at", "be", "can", "will", "all", "more",
}
_MAX_COMPETITORS = 5
_IMAGES_PER_COMPETITOR = 3


# ── 1. 纯函数：结构 ────────────────────────────────────────────────────────

def _tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9\-']+", (text or "").lower()) if w not in _STOP and len(w) > 2]


def structure(title: str, bullets: list[str]) -> dict:
    """一家竞品文案的结构读数（程序算，可复算）。"""
    title = (title or "").strip()
    bullets = [b.strip() for b in bullets or [] if b and b.strip()]
    headed = [b for b in bullets if re.match(r"^\s*(\[[^\]]{2,40}\]|[A-Z][A-Z0-9 &/\-]{2,34}\s*[:：\-—])", b)]
    return {
        "title_len": len(title),
        "title_over_limit": len(title) > TITLE_MAX,
        "title_front": title[:60],
        "bullet_count": len(bullets),
        "bullets_with_header": len(headed),
        "bullet_avg_len": round(sum(len(b) for b in bullets) / len(bullets)) if bullets else 0,
    }


def common_terms(pages: list[dict], *, min_share: float = 0.5, limit: int = 20) -> list[dict]:
    """几家竞品标题 + 五点里共同出现的词（按出现的家数排）。同质化的地方就在这里。"""
    n = len(pages)
    if not n:
        return []
    seen: Counter = Counter()
    for p in pages:
        seen.update(set(_tokens(" ".join([p.get("title") or "", *(p.get("bullets") or [])]))))
    need = max(2, int(n * min_share + 0.999)) if n > 1 else 1
    rows = [{"term": t, "competitors": c} for t, c in seen.most_common() if c >= need]
    return rows[:limit]


# ── 2. 抓原文 ─────────────────────────────────────────────────────────────

async def _fetch_page(asin: str, marketplace: str) -> tuple[Optional[dict], str]:
    from .scrape import _scrape_amazon_native
    try:
        page = await _scrape_amazon_native(asin, marketplace, attempts=3)
    except Exception as exc:  # noqa: BLE001
        return None, f"{asin} 商品页抓取出错：{str(exc)[:160]}"
    if not page or not (page.get("title") or page.get("bullets")):
        return None, f"{asin} 商品页没抓到（亚马逊反爬或页面结构变了），这一家的文案没拆"
    return page, ""


# ── 3. 模型拆解 ───────────────────────────────────────────────────────────

_TEARDOWN_PROMPT = """你是亚马逊 Listing 竞品拆解分析师。下面是 {n} 个竞品的**原文**和程序算好的结构读数。
只依据原文分析，不要编造原文里没有的参数。

{pages}

几家共同使用的词（出现家数）：{terms}

只输出 JSON：
{{
  "competitors": [
    {{"asin": "...", "title_formula": "标题公式，如 品牌+品类+核心参数+场景",
      "angles": ["主打角度"], "hard_specs": ["原文里的硬参数"], "weaknesses": ["写得弱/缺的地方"]}}
  ],
  "shared_playbook": ["几家都在用的打法"],
  "gaps": ["几家都没讲清楚、我们可以抢的点"],
  "title_advice": "我们的标题（≤75 字符含空格）怎么写才不同质：放什么、避开什么",
  "highlights_advice": "商品亮点（≤125 字符，短语逗号分隔，可被搜索）该放哪些标题里放不下的词",
  "image_angles": ["竞品主图/副图在讲的事（若下面有看图结果）"]
}}"""


def _page_block(p: dict) -> str:
    s = p["structure"]
    bullets = "\n".join(f"  - {b[:400]}" for b in p.get("bullets") or [])
    return (f"### {p['asin']}\n标题（{s['title_len']} 字符{'，超 75' if s['title_over_limit'] else ''}）：{p.get('title')}\n"
            f"五点（{s['bullet_count']} 条，{s['bullets_with_header']} 条有小标题）：\n{bullets or '  （没抓到）'}"
            + (f"\n主图看图结果：{p['image_notes'][:800]}" if p.get("image_notes") else ""))


async def _see_images(asin: str, urls: list[str]) -> tuple[str, str]:
    """竞品主图在讲什么。返回 (结果, 失败原因)。"""
    from .ai import has_semantic_vision, vision_tier_label
    from .common import _img_datauri_from_url
    if not urls:
        return "", ""
    if not has_semantic_vision():
        return "", f"看图只到「{vision_tier_label()}」，没法读懂竞品主图在讲什么，图片拆解跳过"
    images = [d for d in await asyncio.gather(*(_img_datauri_from_url(u) for u in urls)) if d]
    if not images:
        return "", f"{asin} 的主图下载不下来"
    from .ai import _collect_vision
    prompt = ("这是一个亚马逊竞品的前几张商品图（按顺序）。逐张说：这张在讲什么卖点、用什么版式（白底/场景/信息图/对比/尺寸）、"
              "图上写了哪些字。最后一句总结它的图片打法。只说看得到的，简洁中文。")
    try:
        return await _collect_vision(prompt, images), ""
    except Exception as exc:  # noqa: BLE001
        return "", f"{asin} 看图失败：{str(exc)[:200]}"


async def run(asins: list[str], marketplace: str, *, product_type: str = "", with_images: bool = True,
              on_progress=None) -> dict:
    """拆一组竞品。返回 {available, competitors:[...], common_terms, teardown, errors}。"""
    asins = [a for a in dict.fromkeys(a.strip().upper() for a in asins if a and a.strip())][:_MAX_COMPETITORS]
    out: dict[str, Any] = {"available": False, "competitors": [], "common_terms": [], "teardown": None, "errors": []}
    if not asins:
        return out
    if on_progress:
        on_progress(f"抓取 {len(asins)} 个竞品的商品页…")
    fetched = await asyncio.gather(*(_fetch_page(a, marketplace) for a in asins))
    pages: list[dict] = []
    for asin, (page, err) in zip(asins, fetched):
        if err:
            out["errors"].append(err)
            continue
        pages.append({"asin": asin, "title": page.get("title") or "", "bullets": page.get("bullets") or [],
                      "images": (page.get("imageUrls") or [])[:_IMAGES_PER_COMPETITOR],
                      "structure": structure(page.get("title") or "", page.get("bullets") or [])})
    if not pages:
        return out

    if with_images:
        if on_progress:
            on_progress("看竞品主图…")
        seen = await asyncio.gather(*(_see_images(p["asin"], p["images"]) for p in pages))
        for p, (notes, err) in zip(pages, seen):
            p["image_notes"] = notes
            if err and err not in out["errors"]:      # 「看图只到度量档」每家都一样，说一次
                out["errors"].append(err)

    out["competitors"] = pages
    out["common_terms"] = common_terms(pages)
    out["available"] = True

    if on_progress:
        on_progress("拆解竞品文案…")
    from .ai import _call_ai
    from .common import _strip_json
    prompt = _TEARDOWN_PROMPT.format(
        n=len(pages), pages="\n\n".join(_page_block(p) for p in pages),
        terms="、".join(f"{t['term']}({t['competitors']})" for t in out["common_terms"]) or "（无）")
    if product_type:
        prompt = f"我们的产品：{product_type}\n\n" + prompt
    try:
        parsed = _strip_json(await _call_ai(prompt, web_search=False))
        if parsed:
            out["teardown"] = parsed
        else:
            out["errors"].append("竞品拆解：模型没按格式回答，只用了程序算出的结构读数")
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"竞品拆解：AI 没回答（{str(getattr(exc, 'detail', exc))[:200]}），只用了程序算出的结构读数")
    return out


def prompt_block(result: dict) -> str:
    """给文案提示词的竞品部分：拆解结论优先，原文只留标题和结构读数（省上下文）。"""
    if not result or not result.get("available"):
        return ""
    lines = ["Competitor teardown (from their REAL live listings — do not copy their wording):"]
    for p in result.get("competitors") or []:
        s = p["structure"]
        lines.append(f"- {p['asin']}: title ({s['title_len']} chars) \"{p.get('title', '')[:200]}\"; "
                     f"{s['bullet_count']} bullets, {s['bullets_with_header']} with headers")
    terms = result.get("common_terms") or []
    if terms:
        lines.append("Terms most competitors share (homogeneous — differentiate): "
                     + ", ".join(t["term"] for t in terms[:15]))
    td = result.get("teardown") or {}
    for key, label in (("shared_playbook", "Shared playbook"), ("gaps", "Gaps nobody covers (exploit these)"),
                       ("image_angles", "Competitor image angles")):
        vals = td.get(key) or []
        if vals:
            lines.append(f"{label}: " + "; ".join(str(v) for v in vals[:8]))
    for key, label in (("title_advice", "Title advice"), ("highlights_advice", "Product Highlights advice")):
        if td.get(key):
            lines.append(f"{label}: {td[key]}")
    return "\n".join(lines)
