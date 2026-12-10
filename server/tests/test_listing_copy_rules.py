"""文案长度硬规则 + 竞品拆解的纯函数部分。"""
from __future__ import annotations

import asyncio

from app.services.listing import competitor_teardown as CT
from app.services.listing import copy_rules as R


def test_violations_find_only_overlong_items():
    res = {"titles": ["a" * 75, "b" * 76], "highlights": "c" * 126,
           "search_terms": ["d" * 248, "é" * 125]}            # é 两字节 → 250 字节
    got = {(v["field"], v["index"]) for v in R.violations(res)}
    assert got == {("titles", 1), ("highlights", -1), ("search_terms", 1)}
    assert R.violations({"titles": ["ok"], "highlights": "ok"}) == []


def test_fixes_are_accepted_only_when_they_fit():
    res = {"titles": ["x" * 80, "keep"], "highlights": "h" * 130}
    fixed = R.apply_fixes(res, [
        {"field": "titles", "index": 0, "text": "short title"},
        {"field": "highlights", "index": -1, "text": "still " * 30},   # 还超长 → 不收
        {"field": "titles", "index": 9, "text": "bad index"},
        {"field": "nope", "index": 0, "text": "x"},
        "garbage",
    ])
    assert fixed["titles"] == ["short title", "keep"]
    assert fixed["highlights"] == "h" * 130
    noted = R.note_remaining(fixed)
    assert any("商品亮点" in n and "130" in n for n in noted["compliance_notes"])
    # 不截断：原文保持
    assert noted["highlights"] == "h" * 130
    # 再跑一次不叠加重复的提示
    assert len(R.note_remaining(noted)["compliance_notes"]) == len(noted["compliance_notes"])


def test_structure_and_common_terms():
    s = CT.structure("Wireless Trail Camera 4K " + "x" * 60, ["[NIGHT VISION]: sees far", "WATERPROOF: IP66", "plain one"])
    assert s["title_over_limit"] and s["bullet_count"] == 3 and s["bullets_with_header"] == 2
    pages = [{"title": "Trail Camera 4K Night Vision", "bullets": ["waterproof"]},
             {"title": "Hunting Trail Camera", "bullets": ["night vision 100ft"]},
             {"title": "Game Camera", "bullets": ["solar"]}]
    terms = {t["term"]: t["competitors"] for t in CT.common_terms(pages)}
    assert terms["camera"] == 3 and terms["trail"] == 2 and "solar" not in terms


def test_teardown_reports_every_failure(monkeypatch):
    """抓不到的那家、看不了图、模型没回答——都要写进 errors，结构读数照样给。"""
    async def fetch(asin, marketplace):
        if asin == "B000000002":
            return None, f"{asin} 商品页没抓到"
        return {"title": "Trail Camera 4K", "bullets": ["[A]: b"], "imageUrls": ["u1"]}, ""

    async def broken_ai(prompt, web_search=True):
        raise RuntimeError("主脑挂了")

    from app.services.listing import ai
    monkeypatch.setattr(CT, "_fetch_page", fetch)
    monkeypatch.setattr(ai, "has_semantic_vision", lambda: False)
    monkeypatch.setattr(ai, "vision_tier_label", lambda: "本地度量")
    monkeypatch.setattr(ai, "_call_ai", broken_ai)
    out = asyncio.run(CT.run(["b000000001", "B000000002", "B000000001"], "US"))
    assert out["available"] and [c["asin"] for c in out["competitors"]] == ["B000000001"]
    joined = " | ".join(out["errors"])
    assert "B000000002 商品页没抓到" in joined and "本地度量" in joined and "主脑挂了" in joined
    block = CT.prompt_block(out)
    assert "B000000001" in block and "Trail Camera 4K" in block
    assert CT.prompt_block({}) == ""
