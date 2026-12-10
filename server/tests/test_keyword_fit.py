"""关键词策略「先读懂产品再挑词」（2026-12-09）：产品画像核实、逐词核对、否定词怎么下、端到端。

真实事故：B0CB3Y1C5J 是一台不带 Wi-Fi、不带蜂窝的猎物相机（描述里写着 No Wi-Fi or app is needed），
老版本只看标题做字面匹配，把 cellular trail camera / wifi trail camera 放进了精准组，否定词 0 个。
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, Dict, List

import pytest

from app.services.insight import keyword_fit as KF
from app.services.insight import keyword_sources
from app.services.insight import keywords as K
from app.services.insight import product_profile as PP

DESC = ("【Ultra-clear Photos】36MP Still Images & 2.7K Videos with 850nm low glow LEDs.<br>"
        "【Easier Setup】This hunting camera features a built-in 2.0-inch color screen. No Wi-Fi or app is needed; "
        "the intuitive interface allows quick setup.<br>【Fast 0.1s Trigger】130° detection range for hunting, wildlife "
        "observation, farm monitoring, home backyard, property security and surveillance.<br>"
        "【IP66 Waterproof】works from -22 °F to 158 °F. (This camera does not include an SD card.)")
TITLE = "KJK Trail Camera 36MP 2.7K, Mini Game Camera with Night Vision 0.1s Trigger Time, Waterproof Trail Cam"
LISTING = PP.listing_text({"title": TITLE}, {"description": DESC})

AI_PROFILE = {
    "product_type": "trail camera", "core_terms": ["trail camera", "game camera", "trail cam", "hunting camera"],
    "specs": [{"name": "photo resolution", "value": "36MP", "evidence": "36MP Still Images & 2.7K Videos"},
              {"name": "battery", "value": "AA", "evidence": "Powered by 8 AA batteries"}],          # 原文没有：要丢
    "has": [{"feature": "night vision", "evidence": "Mini Game Camera with Night Vision"}],
    "lacks": [
        {"feature": "wifi", "terms": ["wifi", "wi-fi", "app"], "basis": "explicit", "evidence": "No Wi-Fi or app is needed"},
        {"feature": "cellular", "terms": ["cellular", "4g", "lte", "sim card", "cell"], "basis": "implicit", "evidence": ""},
        {"feature": "screen", "terms": ["screen"], "basis": "implicit", "evidence": ""},                # 原文正面写了：要丢
        {"feature": "camera", "terms": ["camera", "cam"], "basis": "implicit", "evidence": ""},          # 品类词本身：要丢
    ],
    "audiences": [{"who": "猎人", "evidence": "hunting camera"}],
    "scenarios": [{"scene": "后院看家", "evidence": "home backyard, property security"}],
    "other_products": [{"type": "security camera", "terms": ["security camera", "doorbell camera"]},
                       {"type": "dash cam", "terms": ["dash cam"]}],
}


def _profile() -> Dict[str, Any]:
    prof, problems = PP.verify(AI_PROFILE, LISTING["full"], [], "trail camera")
    return prof


# ── 产品画像 ────────────────────────────────────────────────────────────────

def test_negations_found_in_listing_text():
    got = PP.negations(DESC + " No matter day or night. Not only for hunting. Without monthly fee.")
    assert "wifi" in got and "app" in got and "sd card" in got and "monthly fee" in got
    assert not {"matter", "only"} & set(got)


def test_positive_mention_ignores_negated_phrases():
    assert not PP.positively_mentions(DESC, "wifi") and not PP.positively_mentions(DESC, "Wi-Fi")
    assert PP.positively_mentions(DESC, "screen") and PP.positively_mentions(DESC, "security")
    assert not PP.positively_mentions(DESC, "cellular")


def test_verify_keeps_only_what_the_listing_backs():
    prof, problems = PP.verify(AI_PROFILE, LISTING["full"], [], "trail camera")
    assert [s["name"] for s in prof["specs"]] == ["photo resolution"]               # 编出来的电池规格丢掉
    lacks = {x["feature"]: x for x in prof["lacks"]}
    assert set(lacks) == {"wifi", "cellular"}
    assert lacks["wifi"]["basis"] == "explicit" and lacks["cellular"]["basis"] == "implicit"
    assert "camera" not in lacks and "cam" not in lacks["cellular"]["terms"]        # 品类词不能当「没有」
    assert any("screen" in x for x in problems) and any("电池" in x or "battery" in x for x in problems)
    sec = next(o for o in prof["other_products"] if o["type"] == "security camera")
    assert sec["listing_mentions"] == []          # 原文写的是 property security，不是 security camera


def test_rule_only_profile_when_ai_fails():
    prof = PP.rule_only(LISTING["full"], "trail camera")
    assert {"wifi", "app"} <= {x["feature"] for x in prof["lacks"]}
    assert all(x["basis"] == "explicit" for x in prof["lacks"])


# ── 逐词核对 ────────────────────────────────────────────────────────────────

def test_rule_check_conflict_and_negated_match():
    prof = _profile()
    assert KF.rule_check("cellular trail camera", prof)["verdict"] == "conflict"
    assert KF.rule_check("wifi trail camera", prof)["verdict"] == "conflict"
    assert KF.rule_check("Trail Camera Wi-Fi", prof)["verdict"] == "conflict"       # 写法不同也认
    assert KF.rule_check("4G LTE game camera", prof)["verdict"] == "conflict"
    ok = KF.rule_check("non cellular trail cameras", prof)
    assert ok["verdict"] == "fit" and ok["negated"] and "cellular" in ok["theme"]
    assert KF.rule_check("trail camera no wifi", prof)["negated"]                      # 否定词在功能词前面就算
    assert KF.rule_check("security cameras wireless outdoor", prof)["verdict"] == "other_product"
    assert KF.rule_check("trail camera 36mp", prof) == {}
    assert KF.rule_check("cellphone holder", prof) == {}                              # cell 只按整词匹配


def test_merge_program_beats_ai_and_ai_fills_the_rest():
    prof = _profile()
    rule = KF.rule_check("cellular trail camera", prof)
    m = KF.merge(rule, {"verdict": "fit", "reason": "含主词", "theme": ""})
    assert m["verdict"] == "conflict" and m["by"] == "程序"
    m2 = KF.merge({}, {"verdict": "other_product", "reason": "在找行车记录仪", "theme": ""})
    assert m2["verdict"] == "other_product" and m2["by"] == "AI"
    assert KF.merge({}, None)["verdict"] == "unclear"
    listing_says = {"verdict": "unclear", "reason": "像是在找 x，但 Listing 也写了这个用途", "term": "x"}
    assert KF.merge(listing_says, {"verdict": "other_product", "reason": "", "theme": ""})["verdict"] == "unclear"


def test_negatives_phrase_unless_it_blocks_a_kept_word():
    prof = _profile()
    words = ["cellular trail camera", "trail camera cellular", "wifi trail camera", "wifi game camera"]
    verdicts = {w: KF.merge(KF.rule_check(w, prof), None) for w in words}
    vols = dict.fromkeys(words, 1000)
    # 没有要投的词含 cellular / wifi → 各一条否定词组挡一片
    negs = KF.negatives(verdicts, ["trail camera", "game camera"], vols)
    assert {(n["keyword"], n["match"]) for n in negs} == {("cellular", "否定词组"), ("wifi", "否定词组")}
    # 要投 non cellular trail cameras → 不能否定词组 cellular，改逐个否定精准；wifi 照旧词组
    negs2 = KF.negatives(verdicts, ["trail camera", "non cellular trail cameras"], vols)
    got = {(n["keyword"], n["match"]) for n in negs2}
    assert ("cellular", "否定词组") not in got
    assert {("cellular trail camera", "否定精准"), ("trail camera cellular", "否定精准"), ("wifi", "否定词组")} <= got


# ── 分组接入核对结论 ─────────────────────────────────────────────────────────

POS = {"stage": "challenger", "price": 30.0, "rating": 4.5, "brand": "KJK", "price_label": "主流价位"}


def test_build_plan_drops_conflicts_and_protects_main_keyword():
    prof = _profile()
    pool = K.Pool()
    for w, v in [("trail camera", 200000), ("cellular trail camera", 70000), ("wifi trail camera", 20000),
                 ("non cellular trail cameras", 7000), ("game camera", 90000), ("trail camera 36mp", 3000),
                 ("browning trail cameras", 15000)]:
        pool.add(w, "Sorftime 拓展词", volume=v, bid=1.0)
    fit = {k: KF.merge(KF.rule_check(k, prof), None) for k in pool.rows}
    fit["trail camera"] = {"verdict": "conflict", "reason": "AI 抽风", "theme": "", "by": "AI"}     # 主词被判冲突也不能否
    fit["browning trail cameras"] = {"verdict": "rival_brand", "reason": "指名 Browning", "theme": "", "by": "AI"}
    plan = K.build_plan(pool, "trail camera", POS, None, [], [], "", {"terms": {}, "days": 0}, {}, fit=fit, profile=prof)
    placed = {r["keyword"]: g for g, rows in plan["groups"].items() for r in rows}
    assert "cellular trail camera" not in placed and "wifi trail camera" not in placed
    assert placed.get("non cellular trail cameras") in ("exact", "phrase")
    assert placed.get("trail camera") == "exact" and placed.get("browning trail cameras") == "rival_brand"
    assert [d["keyword"] for d in plan["disputed"]] == ["trail camera"]
    negs = {(n["keyword"], n["match"]) for n in plan["negatives"]}
    assert ("wifi", "否定词组") in negs and ("cellular trail camera", "否定精准") in negs
    assert ("cellular", "否定词组") not in negs       # 会误伤 non cellular trail cameras
    assert plan["negatives"][0]["kind"] == "属性冲突"


# ── 端到端：假数据源 + 假 AI，真流程 ──────────────────────────────────────────

class _FakeSession:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    def spent(self) -> int:
        return 0

    def unreachable(self, *e):
        return None

    async def product(self, asin, site):
        return {"detail": {"title": TITLE, "brand": "KJK", "price": 27.19, "review_count": 2021, "star_rating": 4.0,
                           "sub_category": [["Game & Trail Cameras", "1", "81"]]},
                "content": {"description": DESC},
                "customers_say": {"details": [{"keyword": "ease of use", "content": "easy to set up", "mention": 246,
                                               "positive": 214, "negative": 32}]},
                "errors": {"detail": None, "content": None, "customers_say": None}}

    async def own_terms(self, asin, site):
        def row(k, v, page):
            return {"keyword": k, "kind": "", "search_volume": v, "bid": 1.2, "click_conversion": 6.0,
                    "organic": {"page": page, "rank": 3}, "ad": None}
        return {"terms": [row("trail camera", 198656, 1), row("wifi trail camera", 20683, 1),
                          row("game camera", 98599, 1)], "core": [], "error": None}

    async def keyword(self, kw, site):
        ext = [{"keyword": k, "kind": "", "search_volume": v, "bid": b, "click_conversion": 6.0}
               for k, v, b in [("cellular trail camera", 72384, 12.58), ("trail camera cellular", 27119, 4.97),
                               ("non cellular trail cameras", 7105, 1.1), ("trail camera with night vision", 9000, 1.3),
                               ("security cameras wireless outdoor", 225560, 2.0), ("trail cameras", 24014, 2.09)]]
        serp = [{"rank": 1, "asin": "B0RIVAL001", "title": "t", "brand": "Browning", "seller": "", "price": 80.0,
                 "units": 5000, "share": 10, "rating": 4.4, "reviews": 3000}]
        return {"metrics": {"search_volume": 198656, "bid": 2.09, "click_conversion": 6.0}, "extends": ext, "serp": serp,
                "errors": (None, None, None), "empty": False}

    async def rival_terms(self, asins, site):
        return {a: [] for a in asins}

    async def extends(self, seeds, site):
        return []


class _FakeSource:
    id, label, unit, host = "fake", "假数据源", "点", ""

    def ready(self):
        return True, ""

    def estimate(self, mode, rivals, seeds):
        return 0

    @asynccontextmanager
    async def open(self, on_spent=None):
        yield _FakeSession()


async def _fake_structured(task, schema, payload, **kw):
    if "候选词" in payload:     # 逐词核对：AI 把安防摄像头判成别的产品、其余都说能投（冲突的程序会改判）
        return {"data": {"items": [{"keyword": k, "verdict": "other_product" if "security" in k else "fit",
                                    "reason": "在找安防摄像头" if "security" in k else "能用", "theme": "夜视" if "night" in k else ""}
                                   for k in payload["候选词"]]}, "provider": "fake", "error": None}
    return {"data": AI_PROFILE, "provider": "fake", "error": None}


async def _fake_interpret(task, structure, facts, **kw):
    return {"text": "## 一句话策略\n测试", "provider": "fake", "error": None}


@pytest.fixture()
def fake_run(monkeypatch, tmp_path):
    from app.services.insight import ai, jobs, kinds
    kinds.load()
    monkeypatch.setitem(keyword_sources.SOURCES, "fake", _FakeSource())
    monkeypatch.setattr(K, "extra_sources", lambda req, host="": [])
    monkeypatch.setattr(ai, "structured", _fake_structured)
    monkeypatch.setattr(ai, "interpret", _fake_interpret)
    root = tmp_path / "insight"
    root.mkdir()
    monkeypatch.setattr(jobs, "root_dir", lambda: root)

    def run(params):
        async def go():
            meta = jobs.create("keyword_strategy", params)
            return await jobs.wait(meta["id"])
        return asyncio.run(go())
    return run


def test_end_to_end_no_wifi_no_cellular_camera(fake_run):
    job = fake_run({"mode": "asin", "query": "B0CB3Y1C5J", "site": "US", "price": 31.99, "target_acos": 15,
                    "source": "fake"})
    assert job["status"] == "done", job.get("error")
    steps = {s["key"]: s for s in job["steps"]}
    assert steps["product"]["status"] == "ok" and "wifi" in steps["product"]["note"]
    assert steps["fit"]["status"] == "ok"
    doc = job["result"]["doc"]
    placed = [r[0]["v"].rstrip(" ✓") for s in doc["sections"] if s["key"].startswith("g_")
              for b in s["blocks"] if b and b.get("t") == "table" for r in b["rows"]]
    assert "trail camera" in placed and "non cellular trail cameras" in placed
    assert not any(("cellular" in w and not w.startswith("non")) or "wifi" in w or "security" in w for w in placed), placed
    neg_sec = next(s for s in doc["sections"] if s["key"] == "neg")
    negs = {(r[0], r[1]) for b in neg_sec["blocks"] if b and b.get("t") == "table" for r in b["rows"]}
    assert ("wifi", "否定词组") in negs
    assert ("cellular trail camera", "否定精准") in negs and ("cellular", "否定词组") not in negs
    assert ("security cameras", "否定词组") in negs     # 用搜索词里实际的写法（复数），不是画像里的单数
    keys = [s["key"] for s in doc["sections"]]
    assert "profile" in keys and "fit" in keys
    # 出价：表里和批量表里同一个数，不再一边「—」一边给数
    exact = next(s for s in doc["sections"] if s["key"] == "g_exact")
    row = next(r for b in exact["blocks"] if b and b.get("t") == "table" for r in b["rows"] if r[0]["v"] == "trail camera")
    bulk = next(s for s in doc["sections"] if s["key"] == "bulk")
    brow = next(r for b in bulk["blocks"] if b and b.get("t") == "table" for r in b["rows"] if r[3] == "trail camera")
    assert row[4]["v"] != "—" and row[4]["v"] == brow[4]["v"]
    facts = job["result"]["facts"]
    assert facts["产品画像"]["经过 AI 核对"] and facts["按推荐出价投主词需要的目标ACoS"]


def test_keyword_mode_without_product_info_says_so(fake_run):
    job = fake_run({"mode": "keyword", "query": "trail camera", "site": "US", "source": "fake"})
    assert job["status"] == "done", job.get("error")
    steps = {s["key"]: s for s in job["steps"]}
    assert steps["product"]["status"] == "skipped" and steps["fit"]["status"] == "skipped"
    prof = next(s for s in job["result"]["doc"]["sections"] if s["key"] == "profile")
    assert "没有按产品属性筛过词" in str(prof)


def test_keyword_mode_uses_pasted_product_info(fake_run):
    job = fake_run({"mode": "keyword", "query": "trail camera", "site": "US", "source": "fake",
                    "product_text": TITLE + "\n" + DESC})
    assert job["status"] == "done", job.get("error")
    assert {s["key"]: s for s in job["steps"]}["fit"]["status"] == "ok"


def test_validate_rejects_unknown_source_and_agent():
    with pytest.raises(ValueError, match="不支持数据源"):
        K._validate({"query": "trail camera", "source": "nope"})
    with pytest.raises(ValueError, match="不认识的智能体"):
        K._validate({"query": "trail camera", "agent": "nope"})
    p = K._validate({"query": "trail camera", "agent": "claude"})
    assert p["agent"] == "claude" and p["source"] == "sorftime"


def test_one_mentioned_term_does_not_drop_the_whole_lack():
    """2026-12-09 实跑：参数表写着 Wireless Technology: USB，AI 的 wifi 那条带了 wireless —— 以前整条被丢，
    wifi 词差点漏判。现在只去掉 wireless 这一个说法，Listing 明说的「没有 Wi-Fi」照样成立。"""
    text = PP.listing_text({"title": TITLE}, {"description": DESC, "property": {"Wireless Technology": "USB"}})["full"]
    prof = {**AI_PROFILE, "lacks": [{"feature": "wifi", "terms": ["wifi", "wi-fi", "wireless", "app", "bluetooth"],
                                     "basis": "explicit", "evidence": "No Wi-Fi or app is needed"}]}
    got, problems = PP.verify(prof, text, [], "trail camera")
    lack = got["lacks"][0]
    assert lack["basis"] == "explicit" and "wireless" not in lack["terms"] and {"wifi", "app", "bluetooth"} <= set(lack["terms"])
    assert any("wireless" in x for x in problems)


def test_zero_bid_from_source_means_missing():
    pool = K.Pool()
    pool.add("trail camera non cellular", "Sorftime 本品流量词", volume=1778, bid=0.0)
    assert pool.rows["trail camera non cellular"]["bid"] is None
