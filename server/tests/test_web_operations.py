"""网站操作的隔离回归。无线上凭据，不访问第三方或真实投放。"""

from datetime import date, timedelta
import asyncio
import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.commerce import ledger
from app.services.data_gateway import ad_advice, ad_catalog, ad_detail_grid, ad_followup, cache, member
from app.services.data_gateway import (
    operation_orders as orders,
    operation_window,
    products,
    routing,
    shop_reports,
    site_browser,
    sprite_terms,
)
from app.services.insight import doc, jobs, keyword_source_warehouse, keywords

SKU = {"shop": "样本-US", "site": "US", "asin": "B0ABC01234", "msku": "SKU-001"}
AD = {
    "shop": "样本",
    "site": "US",
    "currency": "USD",
    "campaign": "测试",
    "campaign_id": "1",
    "group": "甲",
    "group_id": "2",
    "id": "3",
    "profile_id": "4",
    "ad_type": "SP",
}
TERM = {
    **AD,
    "state": "已启用",
    "bid": 1,
    "attribution_days": 7,
    "attribution_settled": True,
    "match": "精准",
    "word": "table light",
    "clicks": 38,
    "ads_sales": 170,
    "acos": 16 / 170,
    "ads_cost": 16,
    "ads_orders": 4,
}
CAMPAIGN = {
    "name": "测试新活动",
    "group": "新组",
    "budget": "20",
    "targets": [{"match": "Exact", "word": "table light", "bid": 1.1}],
}
PERIOD = ["2026-10-01", "2026-10-07"]


@pytest.fixture
def rev(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(products, "snapshot", lambda: {"rows": [{**SKU, "fba_available": 0}]})
    revision = member.connect_browser(routing.LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    monkeypatch.setattr(
        shop_reports,
        "snapshot",
        lambda rev, kind: {"rows": [AD] if kind == "campaign_7d" else [], "fetched": 1234, "period": PERIOD},
    )
    return revision


def test_keyword_table_and_negatives_are_not_truncated(monkeypatch):
    bulk = [
        ["SP", "新组", "Phrase", "table light", doc.cell("$1.2", 1.2), ""],
        ["SP2", "定向", "商品定投", 'asin="B0ABC01234"', "", ""],
    ] + [["全部", "全部", "否定精准", "免费" + str(i), "", ""] for i in range(60)]
    table = doc.table(["活动", "组", "匹配", "词", "出价", "说明"], bulk, sheet="广告批量表")
    job = {
        "status": "done",
        "kind": "keyword_strategy",
        "params": {"site": "US", "mode": "keyword", "query": "lamp"},
        "result": {"doc": {"sections": [doc.section("广告批量表", [table])]}},
    }
    monkeypatch.setattr(jobs, "get", lambda _: job)
    p = orders.strategy("example")
    assert len(p["campaigns"]) == 2 and len(p["negatives"]) == 60 and not p["asin"]
    assert p["campaigns"][0]["targets"][0]["bid"] == 1.2
    assert p["campaigns"][1]["targets"][0]["word"] == "B0ABC01234"
    job["kind"] = "other"
    with pytest.raises(ServiceError):
        orders.strategy("example")


def test_frozen_target_and_duplicate_open(rev):
    def create(**kw):
        return orders.preview(orders.Proposal(revision=rev, campaign=CAMPAIGN, **{**SKU, **kw}), "admin")

    with pytest.raises(ServiceError):
        create(msku="wrong")
    a, b = create(), create()
    assert b["payload"]["stock"] == 0
    assert ledger.get(a["id"], orders.KIND, rev)["status"] == "superseded"
    slot = (b["id"], orders.KIND, rev)
    confirm = b["payload"]["confirm_text"]
    for person, text in (("other", confirm), ("admin", "")):
        with pytest.raises(ServiceError):
            ledger.claim(*slot, person, text)
    actual = ledger.claim(*slot, "admin", confirm)
    ledger.finish(actual, "uncertain", {})
    with pytest.raises(ServiceError):
        create()
    with pytest.raises(ServiceError):
        orders.reconcile(rev, b["id"], "other", True, "ok")
    assert orders.reconcile(rev, b["id"], "admin", False, "没有提交")["status"] == "cancelled"


@pytest.mark.parametrize(
    "bad",
    [
        {"match": "否定词组", "word": "light"},
        {"match": "否定精准", "word": "TABLE LIGHT"},
        {"match": "商品定投", "word": "B0ABC01234", "bid": "2"},
        {"match": "Broad", "word": "another"},
        {"match": "Exact", "word": "TABLE LIGHT", "bid": "1"},
        {"match": "Exact", "word": "lamp", "bid": 30},
    ],
)
def test_reject_bad_inputs(rev, bad):
    data = {**CAMPAIGN, "targets": [*CAMPAIGN["targets"], bad]}
    with pytest.raises(ServiceError):
        orders.preview(orders.Proposal(revision=rev, campaign=data, **SKU), "admin")


def test_listing_only_selected_fields_and_revision(rev, monkeypatch):
    project = {"id": "p", "marketplace": "US", "updated_at": "1"}
    monkeypatch.setattr(orders.publishing.projects, "get_project", lambda p: project)
    d = {
        "sku": SKU["msku"],
        "intent": "edit",
        "product_type": "LAMP",
        "name": "new title",
        "change": ["item_name"],
        "price": "10",
        "reviewed": True,
    }
    r = orders.preview(orders.Proposal(revision=rev, project="p", listing=d, **SKU), "admin")
    assert r["payload"]["fields"] == {"item_name": "new title"}
    before = ledger.get(r["id"], orders.KIND, rev)["payload"]
    project["updated_at"] = "2"
    with pytest.raises(ServiceError):
        orders.verify(before)


def test_link_multiple_skus_and_block_increase(rev, monkeypatch):
    items = [{**AD, "asin": SKU["asin"], "msku": SKU["msku"]}]
    monkeypatch.setattr(
        shop_reports,
        "snapshot",
        lambda rev, kind: {"rows": items if kind == "products_7d" else [], "fetched": 1, "period": PERIOD},
    )
    cat = ad_catalog.Catalog(rev, "7d", PERIOD)
    enriched = cat.enrich(TERM)
    assert enriched["fba_available"] == 0
    assert ad_advice.suggest("keywords_7d", enriched, 30, {})["action"] == "先核查库存和毛利"
    items.append({**items[0], "msku": "other"})
    cat = ad_catalog.Catalog(rev, "7d", PERIOD)
    assert cat.enrich(TERM)["sku_count"] == 2 and "asin" not in cat.enrich(TERM)
    assert "asin" not in cat.enrich({**TERM, "profile_id": "88"})
    assert "asin" not in cat.enrich({**TERM, "site": "UK"})


def test_missing_daily_rows_are_not_zero():
    first = date(2026, 10, 3)
    hist = {first + timedelta(days=i): {ad_followup.key(TERM): TERM} for i in (1, 2, 3, 5, 6, 7)}
    a, b, c = ad_followup.summarize(first, hist, TERM)
    assert a["metrics"]["ads_cost"] == 48 and a["metrics"]["acos"] == pytest.approx(16 / 170)
    assert b["coverage"] == 6 and not b["metrics"] and not c["metrics"]


def test_website_is_explicit_no_extra_sources_or_relogin(rev, monkeypatch):
    assert operation_window.permitted("https://ads.lingxing.com" + site_browser.SP_CREATE, True)
    assert not operation_window.permitted("https://ads.lingxing.com.other.test" + site_browser.SP_CREATE, True)
    assert not operation_window.permitted("https://erp.lingxing.com/erp/account", False)
    assert not site_browser.ads_path("https://ads.lingxing.com" + site_browser.SP_CREATE)
    assert not operation_window.permitted("https://ads.lingxing.com" + site_browser.SP_CREATE, False)
    with pytest.raises(ValueError):
        keywords._validate(
            {"source": member.SPRITE, "query": "table light", "site": "US", "cross_sources": ["sorftime"]}
        )
    from app.services.insight import deep  # noqa: F401

    with pytest.raises(ValueError):
        jobs.clean_params(jobs.KINDS["deep_reviews"], {"source": member.SPRITE, "asin": SKU["asin"], "site": "US"})
    revision = member.connect_browser(member.SPRITE, "fake", actor="admin", cap=None, on_demand=True, previous="")
    entry = sprite_terms.normalize(
        {
            "term": "table light",
            "volume": "12,345\n2%",
            "自然排名": "第1页, 3 / 35",
            "PPC竞价精准": "$0.64\n$0.51\n$0.70",
        }
    )
    assert entry["organic"]["pos"] == 3 and entry["search_volume"] == 12345 and entry["bid"] == 0.64
    import time

    addr = cache.address(member.SPRITE, revision, "web_mining", "table light", "US")
    cache.remember(addr, {"data": {"rows": [entry], "total": 1, "complete": True}}, time.time())
    session = keyword_source_warehouse.WarehouseSession(member.permission(member.SPRITE), None)
    result = asyncio.run(session.keyword("table light", "US"))
    assert session.spent() == 0 and session.calls[0]["ok"] and result["metrics"]["bid"] == 0.64


def test_normalized_queries_are_distinct_from_aggregate():
    raw = {
        "id": "9",
        "profile": "4",
        "word": "table lamp",
        "活动编号": "1",
        "广告活动": "A",
        "group_id": "2",
        "group": "B",
        "target": "lamp",
        "类型": "SP",
    }
    r = ad_detail_grid.normalize(raw, ("4", "sample-US", "sample"), "queries")
    assert r["word"] == "table lamp" and r["target"] == "lamp" and r["id"] == "9"
    assert "id" not in ad_detail_grid.normalize(raw, ("4", "sample-US", "sample"), True)
    with pytest.raises(ServiceError):
        ad_detail_grid.normalize(raw, ("5", "sample-US", "sample"), "queries")


def test_pending_receipt_prevents_double_handling(rev, monkeypatch):
    from app.services.data_gateway import ad_tasks

    monkeypatch.setattr(
        shop_reports,
        "snapshot",
        lambda _, kind: {"rows": [TERM] if kind == "keywords_7d" else [], "period": PERIOD, "fetched": 1791547200},
    )
    advice = ad_advice.build(rev, "keywords_7d", 30)
    ad_tasks.create(rev, "keywords_7d", 30, advice["fingerprint"], [advice["items"][0]["id"]], False, "admin")
    tid = ad_tasks.tasks(rev)["items"][0]["id"]
    order = orders.from_task(rev, tid, "admin")
    assert order["payload"]["row"]["word"] == "table light"
    actual = ledger.claim(
        order["id"], orders.KIND, rev, "admin", order["payload"]["confirm_text"], guard=orders.check_name
    )
    ledger.finish(actual, "uncertain", {})
    assert orders.history(rev)["items"][0]["status"] == "uncertain"
    with pytest.raises(ServiceError):
        asyncio.run(ad_tasks.change(rev, tid, "done", "another", "admin"))
    orders.reconcile(rev, order["id"], "admin", False, "no change")
    changed = asyncio.run(ad_tasks.change(rev, tid, "cancelled", "cancel", "admin"))
    assert changed["id"] == tid


def test_website_authorizes_exact_origin_actor_and_frame(rev):
    o = orders.preview(orders.Proposal(revision=rev, campaign=CAMPAIGN, **SKU), "admin")
    payload = {"action": "open", "revision": rev, "confirmation": o["payload"]["confirm_text"], "authorize": True}
    for origin, actor, patch in [
        ("http://workspace.test", "admin", {}),
        ("https://workspace.test", "other", {}),
        ("https://workspace.test", "admin", {"authorize": False}),
        ("https://workspace.test", "admin", {"confirmation": "wrong"}),
    ]:
        with pytest.raises(ServiceError):
            operation_window.command(o["id"], actor, origin, {**payload, **patch})
    assert ledger.get(o["id"], orders.KIND, rev)["status"] == "preview"
    w = operation_window.Window(o, "https://workspace.test", {"rev": rev}, "fake")
    with pytest.raises(ServiceError):
        w.request({"seq": 3})
    assert w.inbox.empty()


def test_negative_search_asin_and_pause_review():
    zero = {**TERM, "ads_orders": 0, "ads_sales": 0, "acos": None}
    assert ad_advice.suggest("queries_7d", zero, 30, {})["action"] == "核查否词"
    assert ad_advice.suggest("queries_7d", {**zero, "word": SKU["asin"]}, 30, {})["action"] == "核查商品定向"
    paused = ad_advice.suggest("targets_14d", zero, 30, {})
    assert paused["action"] == "评估暂停投放" and paused["plan"] == {}
    assert (
        ad_advice.suggest("keywords_7d", {**TERM, "state": "已暂停", "fba_available": 0, "profit": 3}, 30, {})
        is None
    )


def test_website_daily_observations_outlive_expired_cards(rev):
    from app.services.warehouse import store
    import time

    stamp = time.time() - 120 * 86400
    for name in ("web:lingxing#gateway", "web:sellersprite#gateway", "example#gateway"):
        store.put(name, name, "demo", "{}", {"sample": 1}, 3600, archive_day="2025-01-01", fetched_at=stamp)
    store.prune_expired()
    assert not store.observations("example#gateway", 130)
    for name in ("web:lingxing#gateway", "web:sellersprite#gateway"):
        assert store.observations(name, 130) == [({"sample": 1}, stamp)]
