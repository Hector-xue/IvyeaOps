"""逐词核对产品：每个候选词拿产品画像（product_profile）对一遍，判它该投、该否、还是观察。

两道关，程序的那道说了算：
1. **程序**：词里有画像里核实过「没有」的功能（wifi / cellular / 4g）→ 属性冲突；
   词里有别的产品的说法（security camera / dash cam）→ 别的产品。
   例外：词本身就说「没有」（non cellular trail camera / no wifi trail camera）—— 那正是本品，反而是好词。
2. **AI**：分批看候选词（带画像），判 fit / conflict / other_product / audience / accessory / rival_brand / unclear，
   给一句理由和主题（对应画像里的功能 / 场景 / 人群）。程序判了冲突的，AI 说 fit 也不算；
   AI 判冲突但程序没找到依据的，按 AI 的理由记下（AI 能看出程序词表外的冲突，比如「4k」对一台 2.7K 的相机）。

否定词怎么下（亚马逊的否定词组会挡掉**所有**含它的搜索）：
- 冲突功能的说法（cellular）没有出现在任何该投的词里 → 否定词组 cellular，一条挡一片；
- 出现在该投的词里（non cellular trail camera 要投）→ 不能否定词组，改成把冲突的词逐个否定精准。

纯函数在前，``review`` 是唯一碰 AI 的地方。
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.services.insight.product_profile import canon, phrase_re

VERDICTS = ("fit", "conflict", "other_product", "audience", "accessory", "rival_brand", "unclear")
VERDICT_ZH = {"fit": "匹配", "conflict": "属性冲突", "other_product": "别的产品", "audience": "人群不符",
              "accessory": "找配件", "rival_brand": "竞品品牌", "unclear": "拿不准"}
#: 这几种进否定词；accessory / unclear 进「观察」，rival_brand 进竞品品牌组
NEGATIVE_VERDICTS = {"conflict", "other_product", "audience"}
AI_BATCH = 60
AI_MAX_CANDIDATES = 300
AI_PARALLEL = 2
_NEG_IN_KW = {"no", "non", "without", "not", "free"}


def _phrase_in(kw: str, term: str) -> Optional[int]:
    """term 在 kw 里出现的位置（按词边界），没有返回 None。两边都已 canon。"""
    m = phrase_re(term).search(kw)
    return m.start() if m else None


def rule_check(keyword: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    """程序这道关：{verdict, reason, theme, term} 或 {}（程序看不出问题）。"""
    kw = canon(keyword)
    for lack in profile.get("lacks") or []:
        for term in lack["terms"]:
            pos = _phrase_in(kw, term)
            if pos is None:
                continue
            before = kw[:pos].split()[-2:]
            if any(w in _NEG_IN_KW for w in before) or _phrase_in(kw, term + " free") is not None:
                # non cellular trail camera：买家要的就是「没有」—— 正好是本品
                return {"verdict": "fit", "reason": f"搜的就是不带 {lack['feature']} 的", "theme": f"无 {lack['feature']}",
                        "term": term, "negated": True}
            basis = "Listing 明说没有" if lack["basis"] == "explicit" else "Listing 没提、同类常见"
            return {"verdict": "conflict", "reason": f"本品没有 {lack['feature']}（{basis}）", "theme": "",
                    "term": term, "feature": lack["feature"]}
    for other in profile.get("other_products") or []:
        for term in other["terms"]:
            if _phrase_in(kw, term) is not None:
                if other.get("listing_mentions"):
                    return {"verdict": "unclear", "reason": f"像是在找 {other['type']}，但 Listing 也写了这个用途", "theme": "",
                            "term": term}
                return {"verdict": "other_product", "reason": f"在找 {other['type']}", "theme": "", "term": term}
    return {}


def merge(rule: Dict[str, Any], judged: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """程序判了冲突 / 别的产品 / 否定说法匹配的，以程序为准；其余以 AI 为准；都没有 = 拿不准。"""
    if rule.get("verdict") in ("conflict", "other_product") or rule.get("negated"):
        out = dict(rule)
        if judged and judged.get("theme") and not out.get("theme"):
            out["theme"] = judged["theme"]
        out["by"] = "程序"
        return out
    if judged and judged.get("verdict") in VERDICTS:
        if rule.get("verdict") == "unclear" and judged["verdict"] in NEGATIVE_VERDICTS:
            # Listing 自己写了这个用途：AI 说是别的产品也只观察，不否（卖家也想要这个场景）
            return {**judged, "verdict": "unclear", "reason": rule["reason"], "by": "程序 + AI"}
        return {**judged, "by": "AI"}
    if rule:
        return {**rule, "by": "程序"}
    return {"verdict": "unclear", "reason": "AI 没复核到这个词", "theme": "", "by": ""}


def negatives(verdicts: Dict[str, Dict[str, Any]], keep: Iterable[str], volumes: Dict[str, Optional[float]],
              limit: int = 60) -> List[Dict[str, Any]]:
    """把判成冲突 / 别的产品 / 人群不符的词变成否定词，按「能用词组就用词组」的原则。

    keep = 要投的词（分组里的 + 否定说法匹配的）。冲突功能的说法出现在任何要投的词里，就不能否定词组。"""
    keep_c = [canon(k) for k in keep]
    out: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str]] = set()
    by_term: Dict[str, List[str]] = {}
    singles: List[Tuple[str, Dict[str, Any]]] = []
    for kw, v in verdicts.items():
        if v.get("verdict") not in NEGATIVE_VERDICTS:
            continue
        term = v.get("term") or ""
        if term and v.get("by") in ("程序",):
            by_term.setdefault(term, []).append(kw)
        else:
            singles.append((kw, v))
    for term, kws in sorted(by_term.items(), key=lambda x: -sum(volumes.get(k) or 0 for k in x[1])):
        v = verdicts[kws[0]]
        blocked = [k for k in keep_c if _phrase_in(k, term) is not None]
        examples = "、".join(sorted(kws, key=lambda k: -(volumes.get(k) or 0))[:3])
        if not blocked:
            # 用搜索词里实际出现的写法（security cameras）：亚马逊的否定词不保证自动覆盖单复数，几种写法各下一条
            forms = sorted({m.group(0) for k in kws for m in [phrase_re(term).search(canon(k))] if m})
            for form in forms or [term]:
                hit = [k for k in kws if phrase_re(form).search(canon(k)) and form in canon(k)]
                _add(out, seen, form, "否定词组", VERDICT_ZH[v["verdict"]], v["reason"],
                     f"挡掉 {len(hit) or len(kws)} 个候选词，如 {examples}")
        else:
            for k in sorted(kws, key=lambda k: -(volumes.get(k) or 0)):
                _add(out, seen, k, "否定精准", VERDICT_ZH[v["verdict"]], v["reason"],
                     f"不能否定词组「{term}」：要投的「{blocked[0]}」也含它")
    for kw, v in sorted(singles, key=lambda x: -(volumes.get(x[0]) or 0)):
        _add(out, seen, kw, "否定精准", VERDICT_ZH[v["verdict"]], v.get("reason") or "", "AI 逐词复核")
    return out[:limit]


def _add(out: List[Dict[str, Any]], seen: Set[Tuple[str, str]], term: str, match: str, kind: str, reason: str,
         evidence: str) -> None:
    key = (term, match)
    if key not in seen:
        seen.add(key)
        out.append({"keyword": term, "match": match, "reason": f"{kind}：{reason}", "evidence": evidence, "kind": kind})


# ── AI ───────────────────────────────────────────────────────────────────────

TASK = (
    "你是亚马逊广告负责人，在给下面这个产品挑广告关键词，钱是真金白银。逐个判断每个候选词：搜这个词的买家，"
    "看到本品会不会买、买了会不会退。\n"
    "verdict 只能是：fit（就是在找本品这类东西，买了能用）/ conflict（要的功能本品没有，或规格对不上）/ "
    "other_product（在找别的产品）/ audience（人群对不上，如本品是成人款、词是儿童）/ accessory（在找配件）/ "
    "rival_brand（指名要别的品牌）/ unclear（真拿不准）。\n"
    "theme：fit 的词对应画像里哪个功能、场景或人群（中文短语，如「夜视」「打猎」「看家护院」），没有就留空。\n"
    "reason：一句中文，说清为什么。只依据给你的产品画像，画像里没写的功能当作没有，不要替产品编功能。\n"
    "指名品牌 / 型号的词：先想这个品牌 / 型号的产品具备什么。如果它的主打功能正好是本品没有的（比如某个型号本身就是"
    "蜂窝相机，而本品不带蜂窝），判 conflict 并在 reason 里写明那个型号是什么；否则判 rival_brand。"
)
SCHEMA = '{"items":[{"keyword":"原样","verdict":"fit|conflict|other_product|audience|accessory|rival_brand|unclear","theme":"","reason":""}]}'


def _profile_brief(profile: Dict[str, Any]) -> Dict[str, Any]:
    return {"品类": profile.get("product_type"), "叫法": profile.get("core_terms"),
            "规格": [f"{s['name']}: {s['value']}" for s in profile.get("specs") or []][:15],
            "有的功能": [h["feature"] for h in profile.get("has") or []][:20],
            "没有的功能": [f"{x['feature']}（{'明说没有' if x['basis'] == 'explicit' else '没提'}）" for x in profile.get("lacks") or []],
            "人群": [a["who"] for a in profile.get("audiences") or []], "场景": [s["scene"] for s in profile.get("scenarios") or []],
            "容易混的别的产品": [o["type"] for o in profile.get("other_products") or []]}


async def review(candidates: Sequence[Dict[str, Any]], profile: Dict[str, Any], *, agent: str = "",
                 brand: str = "") -> Dict[str, Any]:
    """返回 {verdicts: {词: {...}}, reviewed, total, errors, provider}。AI 挂了的批次照实记进 errors，不重试换别家。"""
    from app.services.insight import ai
    pool = sorted(candidates, key=lambda r: -(r.get("volume") or 0))[:AI_MAX_CANDIDATES]
    batches = [pool[i:i + AI_BATCH] for i in range(0, len(pool), AI_BATCH)]
    brief = {**_profile_brief(profile), "本品品牌": brand}
    gate = asyncio.Semaphore(AI_PARALLEL)
    verdicts: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []
    provider = ""

    async def one(batch: List[Dict[str, Any]]) -> None:
        nonlocal provider
        async with gate:
            res = await ai.structured(TASK, SCHEMA, {"产品画像": brief,
                                                     "候选词": [r["keyword"] for r in batch]}, agent=agent, timeout=240)
        provider = provider or (res.get("provider") or "")
        items = (res.get("data") or {}).get("items") if isinstance(res.get("data"), dict) else res.get("data")
        if not isinstance(items, list):
            errors.append(res.get("error") or "AI 没回判定")
            return
        wanted = {canon(r["keyword"]): r["keyword"] for r in batch}
        for it in items:
            if not isinstance(it, dict):
                continue
            key = wanted.get(canon(str(it.get("keyword") or "")))
            verdict = str(it.get("verdict") or "").strip()
            if key and verdict in VERDICTS:
                verdicts[key] = {"verdict": verdict, "reason": str(it.get("reason") or "")[:80],
                                 "theme": str(it.get("theme") or "")[:20]}

    await asyncio.gather(*(one(b) for b in batches))
    return {"verdicts": verdicts, "reviewed": len(verdicts), "total": len(pool), "errors": errors, "provider": provider}
