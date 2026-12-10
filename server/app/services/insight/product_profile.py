"""读懂产品：从 Listing 原文 + 买家评价里整理出「产品画像」，后面逐词核对关键词靠它。

为什么要有这一步：只看标题做字面匹配，没法知道一台「不带 Wi-Fi、不带蜂窝」的猎物相机不该投
``wifi trail camera`` / ``cellular trail camera`` —— 这两个词含主词、搜索量大，字面上「最相关」，投出去就是白烧钱。

产品画像（AI 抽取，程序核实）::

    product_type   英文品类名（trail camera）
    core_terms     同一个东西的几种叫法（trail camera / game camera / trail cam）
    specs          规格：[{name, value, evidence}]
    has            具备的功能：[{feature, evidence}]
    lacks          **不具备**、但同类产品常有、买家会拿来搜的功能：
                   [{feature, terms, basis: explicit|implicit, evidence}]
                   explicit = Listing 明说没有（No Wi-Fi）；implicit = 同类常见、这条 Listing 一个字没提（cellular）
    audiences      买给谁：[{who, evidence}]
    scenarios      用在哪：[{scene, evidence}]
    other_products 容易混搜的别的产品：[{type, terms}]（security camera / dash cam）

**每一条都要过程序核实**（AI 会编）：
- has / explicit lacks 的 evidence 必须真在原文里（按词覆盖率比对，容忍标点大小写）；
- implicit lacks 的每个 term 都不能在原文里被正面提到（「No Wi-Fi」这种否定说法不算正面）；
  有正面提到 = AI 判错了，整条丢掉并记下来；
- lacks / other_products 的 term 不能是品类词本身（AI 把 camera 列成「没有」会把所有词都判冲突）。

纯函数在前，``build`` 是唯一碰 AI 的地方。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

#: 原文里出现这些词，后面几个词就是「没有 / 不需要」的东西。比对前文本先过 canon()：撇号变空格，
#: 所以 doesn't 写成 doesn t
_NEGATOR = r"(?:no|without|non|not|never|zero|doesn t|does not|don t|do not|isn t|is not|free of)"
#: 判断「正面提到」时往前看几个词里有没有这些（canon 后的单词）
_NEG_WORDS = {"no", "non", "without", "not", "never", "zero", "doesn", "don", "isn", "free"}
_NEG_RE = re.compile(
    r"(?<![a-z0-9])" + _NEGATOR + r"\s+(?:(?:need(?:ed|s)?|require[sd]?|include[sd]?|support[sd]?|have|has|use|any|a|an|for|the)\s+){0,3}"
    r"((?:[a-z0-9]+\s*){1,6})")
_CLAUSE = re.compile(r"[.;:!?()\[\]{}\n,，。；！？【】]|<br\s*/?>", re.I)
#: 否定后面跟着这些，是在说别的事（no matter / no more missing / not only），不是「没有某个功能」
_NEG_NOISE = {
    "matter", "more", "longer", "worry", "worries", "problem", "problems", "hassle", "doubt", "need", "only", "just",
    "missing", "miss", "fear", "limit", "limits", "issue", "issues", "risk", "time", "one", "extra", "other",
    "the", "to", "be", "been", "so", "too", "very", "easy", "difficult", "complicated", "complex", "required",
    "included", "disturbing", "disturb", "affected", "worried", "waste", "wasted", "less", "a", "an", "any",
}
#: 两个词的说法里，第二个词是这些就只取第一个（No Wi-Fi is needed → wifi，不是 wifi is）
_TAIL_NOISE = {"is", "are", "was", "were", "needed", "required", "necessary", "at", "in", "on", "for", "with", "day",
               "night", "model", "version", "design", "or", "and", "s", "t"}
_WORD = re.compile(r"[a-z0-9]+(?:[+&][a-z0-9]+)*")
#: 比对时把这些写法认成同一个：wi-fi / wi fi → wifi，4-g → 4g
_CANON = [(re.compile(r"\bwi[\s-]?fi\b"), "wifi"), (re.compile(r"\b(\d+)[\s-]g\b"), r"\1g"),
          (re.compile(r"\bblue[\s-]tooth\b"), "bluetooth"), (re.compile(r"\be[\s-]mail\b"), "email")]


def canon(text: str) -> str:
    """小写、统一几种常见写法、标点变空格 —— 原文和关键词都过一遍再比。"""
    s = str(text or "").lower().replace("’", "'")
    for rx, to in _CANON:
        s = rx.sub(to, s)
    return " ".join(_WORD.findall(s))


def phrase_re(term: str) -> "re.Pattern[str]":
    """按词边界找 term，每个词容忍英文复数（security camera 也认 security cameras / dash cams）。term 要先 canon。"""
    words = [re.escape(w) + (r"(?:e?s)?" if w[-1:].isalpha() and len(w) >= 3 else "") for w in term.split()]
    return re.compile(r"(?<![a-z0-9])" + r"\s+".join(words) + r"(?![a-z0-9])")


# ── 原文 ─────────────────────────────────────────────────────────────────────

def listing_text(detail: Dict[str, Any], content: Dict[str, Any], extra: str = "") -> Dict[str, Any]:
    """标题 + 五点（按 <br> / 换行切）+ 描述 + 参数表，外加用户自己贴的产品信息（种子词模式的新品）。"""
    title = str(detail.get("title") or content.get("title") or "").strip()
    desc = str(content.get("description") or "").strip()
    bullets = [re.sub(r"<[^>]+>", " ", b).strip() for b in re.split(r"<br\s*/?>|\n", desc) if b.strip()]
    props: List[str] = []
    for key in ("property", "feature", "product_info"):
        val = content.get(key)
        if isinstance(val, dict):
            props += [f"{k}: {v}" for k, v in val.items() if str(v).strip()]
        elif isinstance(val, list):
            props += [str(x) for x in val if str(x).strip()]
        elif str(val or "").strip() not in ("", '""', "null", "{}"):
            props.append(str(val).strip())
    user = str(extra or "").strip()
    full = "\n".join([title, *bullets, *props, user])
    return {"title": title, "bullets": bullets[:10], "props": props[:40], "user": user, "full": full.strip()}


def customer_themes(raw: Any) -> List[Dict[str, Any]]:
    """买家评价摘要（product_customers_say）→ [{theme, mention, positive, negative, summary}]，按提及数降序。"""
    data = raw if isinstance(raw, dict) else {}
    out = []
    for d in data.get("details") or []:
        if not isinstance(d, dict) or not d.get("keyword"):
            continue
        out.append({"theme": str(d["keyword"]), "mention": _int(d.get("mention")), "positive": _int(d.get("positive")),
                    "negative": _int(d.get("negative")), "summary": str(d.get("content") or "")[:300]})
    out.sort(key=lambda x: -(x["mention"] or 0))
    return out


def _int(v: Any) -> Optional[int]:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def negations(text: str) -> List[str]:
    """原文里明说「没有 / 不需要」的东西（No Wi-Fi or app is needed → wifi、app）。

    只当线索（喂给 AI、AI 抽不出来时兜底），不直接当结论：「no matter」「not only」这类已经滤掉，
    但英文否定句千奇百怪，最后还是以核实过的 lacks 为准。按子句切开再找，免得跨句粘连。"""
    out: List[str] = []
    for clause in _CLAUSE.split(str(text or "")):
        for m in _NEG_RE.finditer(canon(clause)):
            for part in re.split(r"\s+(?:or|and|nor)\s+", m.group(1).strip()):
                words = part.split()
                if not words or words[0] in _NEG_NOISE or words[0] in _TAIL_NOISE:
                    continue
                term = words[0] if len(words) == 1 or words[1] in _NEG_NOISE | _TAIL_NOISE else " ".join(words[:2])
                if len(term) >= 2 and not term.isdigit() and term not in out:
                    out.append(term)
    return out


def positively_mentions(text: str, term: str) -> bool:
    """原文正面提到了 term（不算「No Wi-Fi」「non-cellular」这种否定说法）。"""
    t, c = canon(term), canon(text)
    if not t:
        return False
    for m in phrase_re(t).finditer(c):
        before = c[max(0, m.start() - 40):m.start()].split()[-3:]
        if not any(w in _NEG_WORDS for w in before):
            return True
    return False


def evidence_ok(evidence: str, text: str, *, min_cover: float = 0.8) -> bool:
    """evidence 真的出自原文：它的词（≥2 个字母）至少 80% 出现在原文里，且原文里能找到连着的前三个词。"""
    ev = [w for w in canon(evidence).split() if len(w) >= 2]
    if len(ev) < 2:
        return False
    body = canon(text)
    words = set(body.split())
    cover = sum(1 for w in ev if w in words) / len(ev)
    head = " ".join(ev[:3])
    return cover >= min_cover and (head in body or cover == 1.0)


# ── 核实 AI 给的画像 ──────────────────────────────────────────────────────────

def _clean_terms(terms: Iterable[Any], forbidden: Set[str]) -> List[str]:
    out: List[str] = []
    for t in terms or []:
        c = canon(str(t))
        if len(c) < 2 or c in forbidden or c in out:
            continue
        # 品类词或品类词的一个成分（camera）当「没有的东西」会把所有词都判冲突
        if set(c.split()) <= forbidden:
            continue
        out.append(c)
    return out[:12]


def verify(profile: Dict[str, Any], text: str, themes: Sequence[Dict[str, Any]], main_keyword: str) -> Tuple[Dict[str, Any], List[str]]:
    """逐条核实 AI 的画像。返回 (留下的画像, 丢掉的原因)。"""
    problems: List[str] = []
    core_terms = [canon(x) for x in (profile.get("core_terms") or []) if canon(str(x))]
    ptype = canon(str(profile.get("product_type") or ""))
    forbidden: Set[str] = set(canon(main_keyword).split()) | set(ptype.split())
    for ct in core_terms:
        forbidden |= set(ct.split())
    review_text = " ".join(f"{t['theme']} {t['summary']}" for t in themes)

    def keep_evidenced(items: Any, name_key: str, label: str, *, allow_reviews: bool = False,
                       optional: bool = False) -> List[Dict[str, Any]]:
        kept = []
        for it in items or []:
            if not isinstance(it, dict) or not str(it.get(name_key) or "").strip():
                continue
            ev = str(it.get("evidence") or "").strip()
            src = "listing" if ev and evidence_ok(ev, text) else (
                "reviews" if allow_reviews and ev and evidence_ok(ev, review_text, min_cover=0.7) else "")
            if src:
                kept.append({**it, "evidence": ev, "source": src})
            elif optional:
                kept.append({**it, "evidence": "", "source": "inferred"})
            else:
                problems.append(f"{label}「{it.get(name_key)}」的出处在原文里找不到，已丢弃")
        return kept

    specs = keep_evidenced(profile.get("specs"), "name", "规格")
    has = keep_evidenced(profile.get("has"), "feature", "功能", allow_reviews=True)
    has_terms = {canon(h["feature"]) for h in has}

    lacks: List[Dict[str, Any]] = []
    for it in profile.get("lacks") or []:
        if not isinstance(it, dict) or not str(it.get("feature") or "").strip():
            continue
        feature = str(it["feature"]).strip()
        terms = _clean_terms([feature, *(it.get("terms") or [])], forbidden)
        if not terms:
            problems.append(f"「{feature}」的搜索说法都是品类词本身，不能当成「没有的功能」，已丢弃")
            continue
        if canon(feature) in has_terms:
            problems.append(f"「{feature}」同时被列成有和没有，按有处理")
            continue
        ev = str(it.get("evidence") or "").strip()
        explicit = it.get("basis") == "explicit" and bool(ev) and evidence_ok(ev, text) and bool(negations(ev))
        # 只去掉 Listing 里正面出现过的那几个说法（参数表写着 Wireless Technology: USB，就不能拿 wireless 当「没有」），
        # 不整条丢 —— 2026-12-09 实跑：AI 的 wifi 那条带了 wireless，整条被丢，wifi 词差点漏判
        mentioned = [t for t in terms if positively_mentions(text, t)]
        if mentioned:
            problems.append(f"「{feature}」的说法「{' / '.join(mentioned)}」在 Listing 里正面出现过，不拿它判冲突")
            terms = [t for t in terms if t not in mentioned]
        if not terms:
            problems.append(f"AI 说没有「{feature}」，但它的说法 Listing 里都正面写了，已丢弃")
            continue
        if not explicit and canon(feature) in {canon(t) for t in mentioned}:
            problems.append(f"AI 说没有「{feature}」，但 Listing 里正面写了，已丢弃")
            continue
        basis = "explicit" if explicit else "implicit"
        lacks.append({"feature": feature, "terms": terms, "basis": basis,
                      "evidence": ev if basis == "explicit" else f"Listing 标题、五点、描述都没提 {' / '.join(terms[:4])}",
                      "why": str(it.get("why") or "")[:120]})

    others: List[Dict[str, Any]] = []
    for it in profile.get("other_products") or []:
        if not isinstance(it, dict) or not str(it.get("type") or "").strip():
            continue
        terms = _clean_terms([it["type"], *(it.get("terms") or [])], forbidden)
        if not terms:
            continue
        mentioned = [t for t in terms if positively_mentions(text, t)]
        others.append({"type": str(it["type"]).strip(), "terms": terms, "why": str(it.get("why") or "")[:120],
                       # Listing 自己提了（property security）= 卖家也想要这个场景：只观察，不否定
                       "listing_mentions": mentioned})

    audiences = keep_evidenced(profile.get("audiences"), "who", "人群", allow_reviews=True, optional=True)
    scenarios = keep_evidenced(profile.get("scenarios"), "scene", "场景", allow_reviews=True, optional=True)
    return ({"product_type": ptype or canon(main_keyword), "core_terms": core_terms or [canon(main_keyword)],
             "specs": specs, "has": has, "lacks": lacks, "audiences": audiences[:8], "scenarios": scenarios[:10],
             "other_products": others[:8]}, problems)


def rule_only(text: str, main_keyword: str) -> Dict[str, Any]:
    """AI 没跑成时的保底画像：只有原文里明说没有的东西（No Wi-Fi）。宁可少判，不乱判。"""
    forbidden = set(canon(main_keyword).split())
    lacks = [{"feature": t, "terms": [t], "basis": "explicit", "evidence": f"原文里有否定说法「no {t}」", "why": ""}
             for t in negations(text) if not set(t.split()) <= forbidden]
    return {"product_type": canon(main_keyword), "core_terms": [canon(main_keyword)], "specs": [], "has": [],
            "lacks": lacks[:8], "audiences": [], "scenarios": [], "other_products": []}


# ── AI ───────────────────────────────────────────────────────────────────────

TASK = (
    "你是做了十年亚马逊广告的运营，现在要给一个产品做关键词策略。第一步先把产品吃透：它是什么、有什么、**没有什么**、"
    "卖给谁、在哪用。没有什么最要紧 —— 同类产品常见、买家会拿来搜、但这个产品不具备的功能（比如一台不带蜂窝网络的"
    "猎物相机，搜 cellular trail camera 的人买回去用不了），投这些词就是白花钱。\n"
    "规则：\n"
    "1. specs / has 的 evidence 必须**原样摘抄** Listing 里的一句话（英文原文，不要翻译、不要改写）。\n"
    "2. lacks：先想清楚这个品类常见的功能变体（联网方式、供电、尺寸档、材质、适用对象……），再逐个看 Listing 有没有。"
    "Listing 明说没有的 basis=explicit，evidence 摘抄那句原文；同类常见但 Listing 一个字没提的 basis=implicit，evidence 留空。"
    "terms 写买家搜这个功能时会用的英文说法（含缩写、品牌化叫法，如 cellular / 4g / lte / sim card / verizon），"
    "不要写品类词本身。拿不准有没有的不要写进 lacks。\n"
    "3. other_products：搜索时容易和本品混在一起、但其实是别的东西的产品（terms 用英文）。\n"
    "4. audiences / scenarios 从 Listing 和买家评价里来，evidence 尽量摘原文。\n"
    "5. core_terms 写买家称呼这个产品的几种英文说法（3~6 个）。"
)
SCHEMA = (
    '{"product_type":"英文品类名","core_terms":["..."],'
    '"specs":[{"name":"","value":"","evidence":"原文"}],'
    '"has":[{"feature":"英文功能名","evidence":"原文"}],'
    '"lacks":[{"feature":"英文功能名","terms":["买家搜索说法"],"basis":"explicit|implicit","evidence":"原文或空","why":"中文：为什么买家会因此不买"}],'
    '"audiences":[{"who":"中文","evidence":"原文或空"}],'
    '"scenarios":[{"scene":"中文","evidence":"原文或空"}],'
    '"other_products":[{"type":"英文","terms":["..."],"why":"中文"}]}'
)


async def build(text: Dict[str, Any], themes: Sequence[Dict[str, Any]], main_keyword: str, category: str,
                *, agent: str = "") -> Dict[str, Any]:
    """返回 {profile, problems, provider, error, ai}：ai=False 表示 AI 没跑成、用的是保底画像。"""
    from app.services.insight import ai
    payload = {"标题": text["title"], "五点和描述": text["bullets"], "参数": text["props"][:20],
               "用户补充的产品信息": text["user"][:3000], "类目": category,
               "买家评价主题": [f"{t['theme']}（提及 {t['mention']}，好评 {t['positive']} / 差评 {t['negative']}）：{t['summary']}"
                          for t in themes[:12]],
               "原文里检测到的否定说法（线索，自己核对）": negations(text["full"])}
    res = await ai.structured(TASK, SCHEMA, payload, agent=agent, timeout=240)
    data = res.get("data")
    if not isinstance(data, dict):
        return {"profile": rule_only(text["full"], main_keyword), "problems": [], "provider": res.get("provider"),
                "error": res.get("error") or "AI 没回画像", "ai": False}
    profile, problems = verify(data, text["full"], themes, main_keyword)
    return {"profile": profile, "problems": problems, "provider": res.get("provider"), "error": None, "ai": True}
