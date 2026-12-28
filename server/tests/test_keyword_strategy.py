"""关键词策略（services/insight/keywords）：分组、否定词、配额、出价规则的纯函数部分。"""
from __future__ import annotations

import pytest

from app.services.insight import keywords as K
from app.services.insight import keyword_text as KT


def _pool(rows):
    pool = K.Pool()
    for r in rows:
        pool.add(r[0], r[1] if len(r) > 1 else "Sorftime 拓展词", volume=r[2] if len(r) > 2 else 1000,
                 bid=r[3] if len(r) > 3 else 1.0, competitor=r[4] if len(r) > 4 else "",
                 organic_p1=bool(len(r) > 4))
    return pool


POS = {"stage": "challenger", "price": 30.0, "rating": 4.5, "brand": "Zenfit", "price_label": "主流价位"}
SERP = [
    {"asin": "B000000001", "brand": "Gaiam", "price": 40.0, "rating": 4.3, "units": 9000, "title": "t", "reviews": 100},
    {"asin": "B000000002", "brand": "Manduka", "price": 25.0, "rating": 4.8, "units": 5000, "title": "t", "reviews": 100},
    {"asin": "B000000003", "brand": "Zenfit", "price": 30.0, "rating": 4.5, "units": 3000, "title": "t", "reviews": 100},
]


def _plan(rows, st=None, pos=None, p=None):
    return K.build_plan(_pool(rows), "yoga mat", pos or POS, None, SERP, ["B000000001"], "B000000003",
                        st or {"terms": {}, "days": 0}, p or {})


def test_tokens_stem_plurals_and_drop_stopwords():
    assert K.tokens("Yoga Mats for Women") == ["yoga", "mat", "women"]
    assert K.relevance("yoga mats", {"yoga", "mat"}, set())[1] == 1.0


def test_groups_and_negatives():
    plan = _plan([
        ("yoga mat", "Sorftime 主词", 300000, 1.5),
        ("yoga mats", "Sorftime 拓展词", 50000, 1.4),
        ("thick yoga mat", "Sorftime 拓展词", 20000, 1.2),
        ("extra thick yoga mat for women", "Sorftime 拓展词", 4000, 0.9),
        ("gaiam yoga mat", "Sorftime 拓展词", 8000, 1.1),
        ("zenfit yoga mat", "Sorftime 拓展词", 500, 0.5),
        ("free yoga mat", "Sorftime 拓展词", 900, 0.3),
        ("dumbbell set", "Sorftime 拓展词", 90000, 1.0),
    ])
    G = plan["groups"]
    exact = [r["keyword"] for r in G["exact"]]
    assert "yoga mat" in exact and "yoga mats" in exact
    assert [r["keyword"] for r in G["brand"]][:1] == ["zenfit"] or "zenfit yoga mat" in [r["keyword"] for r in G["brand"]]
    assert "gaiam yoga mat" in [r["keyword"] for r in G["rival_brand"]]
    assert "extra thick yoga mat for women" in [r["keyword"] for r in G["broad"] + G["phrase"]]
    negs = {(n["keyword"], n["match"]) for n in plan["negatives"]}
    assert ("free", "否定词组") in negs
    assert ("dumbbell set", "否定精准") in negs
    assert plan["total"] <= K.MAX_KEYWORDS


def test_quota_limits_exact_for_challenger():
    rows = [("yoga mat", "Sorftime 主词", 300000)] + [(f"yoga mat {c}", "Sorftime 拓展词", 1000 + i)
                                                     for i, c in enumerate("abcdefghijklmnopqrstuvwxyz")]
    plan = _plan(rows)
    assert len(plan["groups"]["exact"]) == K.QUOTA["challenger"]["exact"]


def test_total_never_exceeds_150():
    rows = [("yoga mat", "Sorftime 主词", 300000)] + [(f"yoga mat style {i} extra", "Sorftime 拓展词", 100 + i)
                                                     for i in range(400)]
    assert _plan(rows)["total"] == K.MAX_KEYWORDS


def test_real_search_terms_give_negatives_and_verified_exact():
    st = {"days": 7, "terms": {"cork yoga mat": {"clicks": 20, "orders": 0, "cost": 18.0, "sales": 0},
                               "yoga mat thick non slip": {"clicks": 40, "orders": 5, "cost": 30.0, "sales": 150}}}
    pool = _pool([("yoga mat", "Sorftime 主词", 300000)])
    pool.add("yoga mat thick non slip", "领星搜索词报表", orders=5)
    plan = K.build_plan(pool, "yoga mat", POS, None, SERP, [], "", st, {})
    assert ("cork yoga mat", "否定精准") in {(n["keyword"], n["match"]) for n in plan["negatives"]}
    verified = [r for r in plan["groups"]["exact"] if r["verified"]]
    assert verified and verified[0]["keyword"] == "yoga mat thick non slip"


def test_broad_bid_is_discounted_and_cap_applies_with_target_acos():
    plan = _plan([("yoga mat", "Sorftime 主词", 300000, 2.0),
                  ("extra thick yoga mat for women", "Sorftime 拓展词", 4000, 1.0)])
    broad = plan["groups"]["broad"] + plan["groups"]["phrase"]
    row = next(r for r in broad if r["keyword"] == "extra thick yoga mat for women")
    if row in plan["groups"]["broad"]:
        assert row["suggest"] == pytest.approx(0.8)
    capped = _plan([("yoga mat", "Sorftime 主词", 300000, 5.0)], p={"price": 30.0, "target_acos": 20})
    main = capped["groups"]["exact"][0]
    # 没转化率：bids() 标「缺转化率」，不给建议出价
    assert main["suggest"] is None and "转化率" in main["bid_rule"]


def test_asin_targets_prefer_weaker_rivals_and_skip_self():
    plan = _plan([("yoga mat", "Sorftime 主词", 300000)])
    asins = [t["asin"] for t in plan["asin_targets"]]
    assert "B000000003" not in asins
    assert asins[0] == "B000000001"       # 贵 33%、评分低 0.2 → 能抢


def test_validate():
    p = K._validate({"mode": "asin", "query": "b0abcdefgh", "competitors": "B0AAAAAAAA, B0BBBBBBBB", "site": "us"})
    assert p["query"] == "B0ABCDEFGH" and p["competitors"] == ["B0AAAAAAAA", "B0BBBBBBBB"] and p["site"] == "US"
    with pytest.raises(ValueError):
        K._validate({"mode": "asin", "query": "x"})
    with pytest.raises(ValueError, match="最多"):
        K._validate({"query": "yoga mat", "competitors": ["B0AAAAAAA1", "B0AAAAAAA2", "B0AAAAAAA3", "B0AAAAAAA4"]})


# ── 端到端：录制的真实 Sorftime 返回（yoga mat / B07H9PZGSP，见 test_insight 的夹具）────────

from test_insight import FakeSession, offline  # noqa: E402,F401  —— 复用离线夹具


def _run(params):
    import asyncio
    from app.services.insight import jobs, kinds
    kinds.load()

    async def go():
        meta = jobs.create("keyword_strategy", params)
        return await jobs.wait(meta["id"])
    return asyncio.run(go())


@pytest.mark.usefixtures("offline")
def test_end_to_end_asin_mode_on_recorded_data(monkeypatch):
    monkeypatch.setattr(K, "extra_sources", lambda req, host="": [])     # 不碰本机配置的卖家精灵 / 自定义源
    job = _run({"mode": "asin", "query": "B07H9PZGSP", "site": "US"})
    assert job["status"] == "done", job.get("error")
    res = job["result"]
    facts = res["facts"]
    assert facts["主关键词"] and facts["入选词数"] <= K.MAX_KEYWORDS
    assert sum(facts["分组词数"].values()) == facts["入选词数"]
    keys = [s["key"] for s in res["doc"]["sections"]]
    assert "verdict" in keys and "bulk" in keys and "decl" in keys and "ai" in keys
    # 批量表行数 = 关键词 + ASIN 定投 + 否定词
    bulk = next(s for s in res["doc"]["sections"] if s["key"] == "bulk")
    table = next(b for b in bulk["blocks"] if b and b.get("t") == "table")
    neg = next((s for s in res["doc"]["sections"] if s["key"] == "neg"), None)
    n_neg = len(next(b for b in neg["blocks"] if b and b.get("t") == "table")["rows"]) if neg else 0
    n_asin = len(next((s for s in res["doc"]["sections"] if s["key"] == "asins"), {"blocks": [{"t": "table", "rows": []}]})
                 ["blocks"][0]["rows"])
    assert len(table["rows"]) == facts["入选词数"] + n_asin + n_neg
    tools = [c["tool"] for c in FakeSession.log]
    assert tools.count("product_traffic_terms") >= 2 and "competitor_product_keywords" in tools
    # 预计扣点与实际调用一致（会话里的成功调用全按单价算）
    assert job["spent"] <= K._estimate({"mode": "asin"})


@pytest.mark.usefixtures("offline")
def test_end_to_end_keyword_mode_with_price_caps_bids(monkeypatch):
    monkeypatch.setattr(K, "extra_sources", lambda req, host="": [])
    job = _run({"mode": "keyword", "query": "yoga mat", "site": "US", "price": 29.99, "target_acos": 25})
    assert job["status"] == "done", job.get("error")
    assert "压线" in job["result"]["facts"]["出价规则"]


def test_misspellings_glued_and_foreign_words_are_not_negated():
    core = {"yoga", "mat"}
    assert K.relevance("yogamat", core, set())[1] == 1.0
    assert K.relevance("yoga matt", core, set())[1] == 1.0
    assert K.relevance("yogo mat", core, set())[1] == 1.0
    assert K.relevance("yoga map", core, set())[1] == 0.5          # 3 个字母不做一字之差
    assert K.relevance("mattress", core, set())[1] == 0.0
    assert KT.alien_script("瑜伽垫", core) and not KT.alien_script("yoga mat", core)


def test_traffic_evidence_turns_irrelevant_into_adjacent():
    pool = _pool([("yoga mat", "Sorftime 主词", 300000)])
    pool.add("pilates", "Sorftime 本品流量词", volume=50000)
    pool.add("hiking boots", "Sorftime 拓展词", volume=8000)
    pool.add("瑜伽垫", "Sorftime 拓展词", volume=500)
    pool.add("yogamat", "Sorftime 拓展词", volume=3000)
    plan = K.build_plan(pool, "yoga mat", POS, None, SERP, [], "", {"terms": {}, "days": 0}, {})
    neg = {n["keyword"] for n in plan["negatives"]}
    assert "hiking boots" in neg
    assert not neg & {"pilates", "瑜伽垫", "yogamat"}
    assert [a["keyword"] for a in plan["adjacent"]] == ["pilates"]
    assert plan["skipped_alien"] == 1
    placed = [r["keyword"] for g in plan["groups"].values() for r in g]
    assert "yogamat" in placed


def test_accessory_words_stay_out_of_exact():
    pool = _pool([("yoga mat", "Sorftime 主词", 300000), ("yoga mat towel", "Sorftime 拓展词", 90000),
                  ("thick yoga mat", "Sorftime 拓展词", 20000)])
    pool.add("yoga mat strap", "Sorftime 本品流量词", volume=80000)
    plan = K.build_plan(pool, "yoga mat", POS, None, SERP, [], "", {"terms": {}, "days": 0}, {})
    G = plan["groups"]
    exact = [r["keyword"] for r in G["exact"]]
    assert "thick yoga mat" in exact and "yoga mat towel" not in exact and "yoga mat strap" not in exact
    assert "yoga mat towel" in [a["keyword"] for a in plan["adjacent"]]       # 本品没这个流量：不投
    assert "yoga mat strap" in [r["keyword"] for r in G["phrase"]]             # 本品有流量：只进词组
    assert not {n["keyword"] for n in plan["negatives"]} & {"yoga mat towel", "yoga mat strap"}


@pytest.mark.usefixtures("offline")
def test_agent_tool_detects_asin_and_returns_facts(monkeypatch):
    import asyncio
    from app.services import ivyea_ops_tools as T
    monkeypatch.setattr(K, "extra_sources", lambda req, host="": [])
    out = asyncio.run(T._keyword_strategy({"query": "b07h9pzgsp", "marketplace": "us"}))
    assert out["status"] == "done", out
    assert out["facts"]["主关键词"] and out["page"] == "/keywords" and out["report"]
    # 带 job_id 续查：不再启动新任务
    again = asyncio.run(T._keyword_strategy({"job_id": out["job_id"]}))
    assert again["job_id"] == out["job_id"] and again["status"] == "done"


@pytest.mark.usefixtures("offline")
def test_launch_check_tool_finds_category_and_skips_paid_patents(monkeypatch):
    import asyncio
    from app.services import ivyea_ops_tools as T
    from app.services.selection import engine
    seen = {}

    def create(**kw):
        seen.update(kw)
        return {"id": "sel1", "status": "queued"}
    monkeypatch.setattr(engine, "create", create)
    monkeypatch.setattr(engine, "get", lambda jid: {"id": jid, "status": "failed", "error": "测试里不真跑"})
    out = asyncio.run(T._launch_check({"keyword": "yoga mat", "marketplace": "US", "price": "29.99"}))
    assert out["job_id"] == "sel1" and out["status"] == "failed"
    assert seen["node_id"] and seen["site"] == "US" and seen["keyword"] == "yoga mat"
    assert seen["profile"]["patents"] is False and seen["profile"]["price"] == 29.99


def test_words_without_head_noun_are_other_products():
    assert K.head_noun("yoga mat") == "mat" and K.head_noun("phone case for iphone 15") == "case"
    assert K.head_noun("LED desk lamps") == "lamp"
    # 「exercise」在产品语境里（≥3 个词带它）；「mouse」不在 —— 同样以 mat 结尾，mouse mat 是别的产品
    pool = _pool([("yoga mat", "Sorftime 主词", 300000), ("yoga blocks", "Sorftime 拓展词", 200000),
                  ("exercise mat", "Sorftime 拓展词", 110000), ("exercise yoga mat", "Sorftime 拓展词", 9000),
                  ("yoga mat exercise", "Sorftime 拓展词", 8000), ("mouse mat", "Sorftime 拓展词", 50000),
                  ("2", "Sorftime 拓展词", 900)])
    plan = K.build_plan(pool, "yoga mat", POS, None, SERP, [], "", {"terms": {}, "days": 0}, {})
    placed = [r["keyword"] for g in plan["groups"].values() for r in g]
    assert "yoga blocks" not in placed and "yoga blocks" in [a["keyword"] for a in plan["adjacent"]]
    assert "exercise mat" in placed and "mouse mat" not in placed
    assert "2" not in placed and "2" not in [a["keyword"] for a in plan["adjacent"]]


def test_over_cap_words_get_the_affordable_line_in_bulk_sheet():
    plan = _plan([("yoga mat", "Sorftime 主词", 300000, 3.0)], p={"price": 30.0, "target_acos": 20})
    row = plan["groups"]["exact"][0]
    # 主词没给转化率：缺转化率 → 不算超线
    assert not row.get("over_cap")
    pool2 = K.Pool()
    pool2.add("yoga mat", "Sorftime 主词", volume=300000, bid=3.0, conversion=10.0)
    plan2 = K.build_plan(pool2, "yoga mat", POS, None, SERP, [], "", {"terms": {}, "days": 0},
                         {"price": 30.0, "target_acos": 20})
    r = plan2["groups"]["exact"][0]
    # 可承受 = 30 × 10% × 20% = 0.6；推荐 3.0 > 0.9 → 超线
    assert r["over_cap"] and r["cap"] == 0.6 and r["suggest"] is None and "可承受 0.60" in r["bid_rule"]
    from app.services.insight.keywords_report import render
    facts, doc = render({"mode": "keyword", "query": "yoga mat", "price": 30.0, "target_acos": 20}, "yoga mat", "US", "USD",
                          {**POS, "stage_why": "x", "price_label": "主流价位（30）"}, plan2, [], {"days": 0}, [])
    bulk = next(s for s in doc["sections"] if s["key"] == "bulk")
    row0 = next(b for b in bulk["blocks"] if b.get("t") == "table")["rows"][0]
    assert "0.60" in str(row0[4]) and "可承受线" in str(row0[5])
    assert facts["推荐出价超过可承受线的词数"] == 1


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize("target", [None, 25])
def test_warehouse_keyword_report_imports_its_actual_bulk_sheet(monkeypatch, target):
    from app.services.data_gateway import member, operation_orders, sprite_terms
    from app.services.insight.keyword_source_warehouse import WarehouseSource

    async def local_terms(grant, query, site, **kwargs):
        assert grant["rev"] == "local" and site == "US"
        rows = [sprite_terms.normalize({"term": term, "volume": "10,000", "PPC竞价精准": "$0.64"})
                for term in dict.fromkeys([query, "yoga mat", "pink yoga mat", "yoga mat for gym"])]
        return {"rows": rows, "complete": True, "total": len(rows), "cached": True, "fetched": 1234}

    monkeypatch.setattr(WarehouseSource, "ready", lambda self: (True, ""))
    grant = {"rev": "local", "node": member.BUILTIN, "enabled": True, "changed": 1.0}
    monkeypatch.setattr(member, "permission", lambda _: dict(grant))
    monkeypatch.setattr(sprite_terms, "get", local_terms)
    job = _run({"source": member.SPRITE, "mode": "keyword", "query": "yoga mat",
                "site": "US", "price": 29.99, "target_acos": target})
    assert job["status"] == "done", job.get("error")
    plan = operation_orders.strategy(job["id"])
    assert not FakeSession.log and not job["spent"]
    assert plan["site"] == "US" and plan["campaigns"] and not plan["asin"]
    targets = [t for p in plan["campaigns"] for t in p["targets"]]
    assert len(targets) == job["result"]["facts"]["入选词数"]
    main = next(t for t in targets if t["word"] == "yoga mat")
    if target:
        assert main["bid"] is None
        bulk = next(s for s in job["result"]["doc"]["sections"] if s["key"] == "bulk")
        assert "参考 PPC" in str(bulk) and "0.64" in str(bulk)
    else:
        assert main["bid"] == 0.64
