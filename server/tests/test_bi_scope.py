"""经营明细商品范围和库存时点。样本使用独立的临时数据仓。"""
import asyncio
import csv
from decimal import Decimal
from io import StringIO

import pytest

from app.core.config import settings
from app.services.bi import query, sync, warehouse
from app.services.data_gateway import performance

A, B, P = "B0DEMO0001", "B0DEMO0002", "B0PARENT01"
D1, D2 = "2025-01-11", "2025-01-12"


def row(asin, amount, stock):
    return {"asin": asin, "parent_asin": P, "amount": amount, "afn_fulfillable_quantity": stock,
            "item_name": "浅绿 50%" if asin == A else "深蓝 50件"}


@pytest.fixture(autouse=True)
def daily(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    warehouse.save_stores([{"sid": 1, "name": "甲", "country": "US"}, {"sid": 2, "name": "乙", "country": "JP"}])
    warehouse.replace_day(1, D1, "USD", [row(A, 9, 72), row(B, 6, 42)])
    for _ in range(2):
        warehouse.replace_day(1, D2, "USD", [row(A, 120.25, 18), row(B, 79.75, 6)])
    warehouse.replace_day(2, D2, "USD", [row(A, 501, 91), row(B, 20, 11)])


@pytest.mark.parametrize("needle,sales,stock", [
    (A.lower(), "129.25", 18), (" 浅绿 ", "129.25", 18), ("50%", "129.25", 18),
    (B, "85.75", 6), (P, "215", 24), ("", "215", 24),
])
def test_period_and_points_use_the_same_search(needle, sales, stock):
    (result,) = query.table("parent", D1, D2, [1], q=needle)["rows"]
    assert (Decimal(str(result["amount"])), result["afn_fulfillable_quantity"]) == (Decimal(sales), stock)
    (exported,) = csv.DictReader(StringIO(query.export_csv("parent", D1, D2, [1], q=needle).lstrip("\ufeff")))
    assert Decimal(exported["销售额（USD）"]) == Decimal(sales)
    assert Decimal(exported["FBA可售"]) == stock


def test_latest_matching_day_when_sibling_only_is_newer():
    warehouse.replace_day(1, D2, "USD", [row(B, 19, 3)])
    (selected,) = query.table("parent", D1, D2, [1], q=A)["rows"]
    assert (selected["amount"], selected["afn_fulfillable_quantity"]) == (9, 72)
    assert selected["point_day"] == D1
    (all_children,) = query.table("parent", D1, D2, [1])["rows"]
    assert (all_children["amount"], all_children["afn_fulfillable_quantity"]) == (34, 3)
    assert all_children["point_day"] == D2


def test_title_no_longer_matches_on_newer_day():
    warehouse.replace_day(1, D2, "USD", [{**row(A, 100, 8), "item_name": "新标题"}])
    (r,) = query.table("asin", D1, D2, [1], q="浅绿")["rows"]
    assert (r["amount"], r["afn_fulfillable_quantity"]) == (9, 72)


def test_pages_stores_and_agent_do_not_share_points():
    from app.services import ivyea_ops_tools as ops
    pages = [query.table("parent", D2, D2, [1, 2], q=A, offset=i, limit=1) for i in (0, 1)]
    assert all(t["total"] == 2 for t in pages)
    assert [(r["sid"], r["amount"], r["afn_fulfillable_quantity"])
            for page in pages for r in page["rows"]] == [(2, 501, 91), (1, 120.25, 18)]
    args = {"source": "api", "sids": "1", "start": D2, "end": D2, "view": "parent", "q": A}
    reply = asyncio.run(ops.call_tool("bi_query", args, principal={"role": "admin", "id": "admin"}))
    assert reply["ok"], reply.get("error")
    (agent,) = reply["result"]["rows"]
    assert agent["amount_prev"] == 9
    assert (agent["sid"], agent["amount"], agent["afn_fulfillable_quantity"]) == (1, 120.25, 18)


@pytest.mark.parametrize("unknown", [None, 0])
def test_local_snapshot_unknown_is_not_zero_or_api_stock(monkeypatch, unknown):
    def snapshot(revision, currency):
        assert (revision, currency) == ("test", "USD")
        rows = [{**r, "shop": "本机", "country": "JP"} for r in (row(A, 11, unknown), row(B, 5, 1))]
        return {D2: (rows, 1768000000)}
    monkeypatch.setattr(performance, "snapshot", snapshot)
    monkeypatch.setattr(performance.shop_reports, "check_grant", lambda rev: None)
    with performance.source("web", "test", D2, D2):
        (all_children,) = query.table("parent", D2, D2, None)["rows"]
        assert all_children["afn_fulfillable_quantity"] == (None if unknown is None else 1)
        (child,) = query.table("parent", D2, D2, None, q=A)["rows"]
        assert child["amount"] == 11 and child["afn_fulfillable_quantity"] == unknown
        assert child["sid"] < 0


def test_same_name_stores_remain_distinct_in_csv():
    warehouse.save_stores([{"sid": 1, "name": "同名", "country": "US"}, {"sid": 2, "name": "同名", "country": "JP"}])
    rows = csv.DictReader(StringIO(query.export_csv("parent", D2, D2, [1, 2], q=A).lstrip("\ufeff")))
    assert {(r["店铺"], Decimal(r["FBA可售"]), r["库存日期"]) for r in rows} == {
        ("同名 · US · 1", 18, D2), ("同名 · JP · 2", 91, D2),
    }


def test_preference_identity_separates_users_and_survives_roster_change(monkeypatch):
    from app.routers import bi

    async def inspect():
        api1 = await bi.status(actor="example-admin-1")
        warehouse.save_stores([{"sid": 1, "name": "甲", "country": "US"}], snapshot=True)
        api2 = await bi.status(actor="example-admin-1")
        api3 = await bi.status(actor="example-admin-2")
        monkeypatch.setattr(performance, "status", lambda revision: {"source": "web"})
        web = await bi.status("web", "test", actor="example-admin-2")
        assert api1["scope_id"] != api2["scope_id"]
        assert api1["account_id"] == api2["account_id"]
        assert api1["actor_id"] == api2["actor_id"] != api3["actor_id"] == web["actor_id"]
        assert "example-admin" not in str(web)

    asyncio.run(inspect())


def test_agent_overview_must_not_broaden_product_filter():
    from app.services import ivyea_ops_tools as ops
    args = {"source": "api", "sids": "1", "start": D2, "end": D2, "view": "overview", "q": A}
    reply = asyncio.run(ops.call_tool("bi_query", args, principal={"role": "admin", "id": "admin"}))
    assert not reply["ok"] and reply["status_code"] == 422 and "明细" in reply["detail"]


def test_explicit_programmatic_store_filter_remains_visible():
    # 与 UI 视图不同，工具与 API 原先允许显式店铺内搜索。结果回显实际搜索范围。
    table = query.table("store", D2, D2, [1], q=f" {A} ")
    assert table.get("q") == A
    assert table["total"] == 1 and table["rows"][0]["amount"] == 120.25
    (exported,) = csv.DictReader(StringIO(query.export_csv("store", D2, D2, [1], q=A).lstrip("\ufeff")))
    assert Decimal(exported["销售额（USD）"]) == Decimal("120.25")
