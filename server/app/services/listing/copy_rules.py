"""亚马逊文案长度硬规则（2026-07-27 起）：纯函数，可单测，前后端同一套数字。

- 标题 ≤ 75 字符（含空格），所有品类一条线；
- 商品亮点 Item Highlights ≤ 125 字符（含空格），短语逗号分隔；
- 后台 Search Terms 每条 < 249 字节。

模型经常超几个字。生成后先用 ``violations`` 找出超长的，交模型只改那几条（一次），
还超的不偷偷截断——截断会把词切一半——而是写进 compliance_notes 让人看见。
"""
from __future__ import annotations

TITLE_MAX = 75
HIGHLIGHTS_MAX = 125
SEARCH_TERMS_MAX_BYTES = 249


def violations(result: dict) -> list[dict]:
    """超长项：[{field, index, length, limit, text}]，index 对字符串字段为 -1。"""
    out: list[dict] = []
    for i, t in enumerate(result.get("titles") or []):
        if isinstance(t, str) and len(t) > TITLE_MAX:
            out.append({"field": "titles", "index": i, "length": len(t), "limit": TITLE_MAX, "text": t})
    hl = result.get("highlights")
    if isinstance(hl, str) and len(hl) > HIGHLIGHTS_MAX:
        out.append({"field": "highlights", "index": -1, "length": len(hl), "limit": HIGHLIGHTS_MAX, "text": hl})
    for i, st in enumerate(result.get("search_terms") or []):
        if isinstance(st, str) and len(st.encode("utf-8")) >= SEARCH_TERMS_MAX_BYTES:
            out.append({"field": "search_terms", "index": i, "length": len(st.encode("utf-8")),
                        "limit": SEARCH_TERMS_MAX_BYTES - 1, "text": st, "unit": "bytes"})
    return out


def repair_prompt(items: list[dict]) -> str:
    """只让模型改超长的那几条。回 JSON：{"fixes": [{"field","index","text"}]}。"""
    lines = [
        "下面几条亚马逊文案超长了。逐条改短到上限以内（含空格），保留最重要的关键词和意思，"
        "不要加新卖点、不要缩写成看不懂的词。只输出 JSON：",
        '{"fixes": [{"field": "titles", "index": 0, "text": "改好的文字"}]}',
        "",
    ]
    for v in items:
        unit = "字节" if v.get("unit") == "bytes" else "字符"
        lines.append(f'- field={v["field"]} index={v["index"]}（现在 {v["length"]} {unit}，上限 {v["limit"]}）：{v["text"]}')
    return "\n".join(lines)


def apply_fixes(result: dict, fixes: list) -> dict:
    """把模型的改写放回去——只接受真的不超长的改写，别的保持原样。"""
    out = dict(result)
    for f in fixes or []:
        if not isinstance(f, dict) or not isinstance(f.get("text"), str):
            continue
        field, text = f.get("field"), f["text"].strip()
        if not text:
            continue
        if field == "highlights":
            if len(text) <= HIGHLIGHTS_MAX:
                out["highlights"] = text
            continue
        if field not in ("titles", "search_terms"):
            continue
        try:
            idx = int(f.get("index"))
        except (TypeError, ValueError):
            continue
        seq = list(out.get(field) or [])
        if not 0 <= idx < len(seq):
            continue
        ok = (len(text) <= TITLE_MAX if field == "titles"
              else len(text.encode("utf-8")) < SEARCH_TERMS_MAX_BYTES)
        if ok:
            seq[idx] = text
            out[field] = seq
    return out


def note_remaining(result: dict) -> dict:
    """还超长的写进 compliance_notes（不截断）。"""
    left = violations(result)
    if not left:
        return result
    out = dict(result)
    notes = [n for n in (out.get("compliance_notes") or []) if not str(n).startswith("超长：")]
    names = {"titles": "标题", "highlights": "商品亮点", "search_terms": "Search Terms"}
    for v in left:
        pos = f" {v['index'] + 1}" if v["index"] >= 0 else ""
        unit = "字节" if v.get("unit") == "bytes" else "字符"
        notes.append(f"超长：{names[v['field']]}{pos} 有 {v['length']} {unit}（上限 {v['limit']}），上架前要手动改短")
    out["compliance_notes"] = notes
    return out


_DRAFT_ARRAYS = {"titles": 5, "bullets_a": 5, "bullets_b": 5, "search_terms": 2}


def validate_draft(result: dict) -> dict:
    """Validate new generations only. An invalid reply must not replace a saved draft."""
    invalid = []
    for field, count in _DRAFT_ARRAYS.items():
        items = result.get(field)
        if (not isinstance(items, list) or len(items) != count
                or not all(isinstance(x, str) and x.strip() for x in items)):
            invalid.append(field)
    for field in ("highlights", "rationale"):
        value = result.get(field)
        if not isinstance(value, str) or not value.strip():
            invalid.append(field)
    notes = result.get("compliance_notes")
    if not isinstance(notes, list) or not all(isinstance(x, str) for x in notes):
        invalid.append("compliance_notes")
    if invalid:
        raise RuntimeError("文案字段缺失或格式错误，请重试或换模型。" + "、".join(invalid))
    return {k: result[k] for k in (*_DRAFT_ARRAYS, "highlights", "rationale", "compliance_notes", "evidence")
            if k in result}


def review_evidence(result: dict, product_type: str, product_notes: str) -> dict:
    """Check literal provenance only. Matching words do not imply a supported claim."""
    raw = result.get("evidence")
    raw = raw if isinstance(raw, dict) else {}
    notes = ["人工核对每项卖点与产品资料。原文匹配不代表卖点已证实。"]
    refs = {}
    for field in (*_DRAFT_ARRAYS, "highlights"):
        quotes = raw.get(field)
        matched = []
        if isinstance(quotes, list):
            for quote in quotes[:12]:
                if (isinstance(quote, str) and 2 <= len(quote.strip()) <= 160
                        and (quote.strip() in product_type or quote.strip() in product_notes)):
                    matched.append(quote.strip())
        refs[field] = matched
        if not matched or len(matched) != len(quotes):
            notes.append(f"{field} 待核，部分或全部引用未能与商品资料原文匹配。")
    return {**result, "evidence": refs, "compliance_notes": notes + result["compliance_notes"]}
