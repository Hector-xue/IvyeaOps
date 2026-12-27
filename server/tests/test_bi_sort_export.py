"""经营表格与下载共享业务字段、顺序和范围。预期由合成输入独立给出。"""
import asyncio
import csv
from contextlib import closing
from decimal import Decimal
from io import StringIO

from fastapi.testclient import TestClient
import pytest

from app.core import users
from app.core.config import settings
from app.core.security import issue_session
from app.services.bi import query, source, sync, warehouse
from app.services.data_gateway import store_scope

DAY, BEFORE = "2025-01-12", "2025-01-11"


@pytest.fixture(autouse=True)
def daily(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    warehouse.save_stores([{"sid": 2, "name": "乙", "country": "JP"},
                           {"sid": 1, "name": "甲", "country": "US"}])


def product(key, amount, box=None, sessions=10):
    return source.normalize_row({"asin": key, "parent_asin": "P" + key, "currency_code": "USD",
                                 "amount": amount, "buy_box_percentage": box, "sessions_total": sessions})


def download(*args, **kwargs):
    return list(csv.DictReader(StringIO(query.export_csv(*args, **kwargs).lstrip("\ufeff"))))


@pytest.mark.parametrize("dim", ["asin", "parent"])
@pytest.mark.parametrize("desc", [True, False])
def test_numeric_order_before_paging_and_same_csv(dim, desc):
    warehouse.replace_day(1, DAY, "USD", [
        product("F", 90, "—"), product("E", 8, "0"), product("D", 71, "9"),
        product("C", 80, "95"), product("B", 10, "80"), product("A", 3, "95"),
        product("G", 60, "100", sessions=0), product("H", 50, "100"),
    ])
    warehouse.replace_day(2, DAY, "USD", [product("A", 81, "95")])
    args = (dim, DAY, DAY, [2, 1])
    opts = {"sort": "buy_box", "desc": desc, "compare": False}
    # 相同值固定按店、商品正序，缺值留在两种方向末尾。
    ties = [(1, "A"), (1, "C"), (2, "A")]
    low = [(1, "E"), (1, "D"), (1, "B")]
    high = [(1, "H")]
    expected = (high + ties + low[::-1] if desc else low + ties + high) + [(1, "F"), (1, "G")]
    pages = [query.table(*args, **opts, limit=2, offset=i) for i in range(0, 9, 2)]
    rows = [r for page in pages for r in page["rows"]]
    assert all(page["total"] == 9 for page in pages)
    tag, field, header = ("P", "parent_asin", "父ASIN") if dim == "parent" else ("", "asin", "ASIN")
    assert [(r["sid"], r[field]) for r in rows] == [(sid, tag + k) for sid, k in expected]
    assert [r["buy_box"] for r in rows[-2:]] == [None, None]
    saved = download(*args, **opts)
    assert [(r["店铺"], r[header]) for r in saved] == [("甲" if sid == 1 else "乙", tag + k) for sid, k in expected]
    for r, item in zip(rows, saved):
        assert item["Buybox"] == ("" if r["buy_box"] is None else str(r["buy_box"]))
        assert Decimal(item["销售额（USD）"]) == Decimal(str(r["amount"]))
        assert item["库存日期"] == DAY and item["日期完整性"] == "complete"
    assert "buy_box_percentage" in saved[-2]["缺失字段"]
    assert next(r["Buybox"] for r in saved if r[header] == tag + "E") == "0.0"


@pytest.mark.parametrize("value", ["95%", "n/a", 101, -1, "Infinity"])
def test_invalid_percentage_cannot_enter_numeric_ranking(value):
    with pytest.raises(ValueError):
        product("A", 1, value)


@pytest.mark.parametrize("desc", [True, False])
def test_weighted_store_order_and_filtered_tool(desc):
    warehouse.replace_day(1, DAY, "USD", [product("A", 10, "95", 1), product("B", 1, 0, 99)])
    warehouse.replace_day(2, DAY, "USD", [product("A", 9, "10")])
    args = ("store", DAY, DAY, [1, 2])
    opts = {"sort": "buy_box", "desc": desc}
    first = ["乙", "甲"] if desc else ["甲", "乙"]
    assert [r["store"] for r in query.table(*args, **opts)["rows"]] == first
    assert [r["店铺"] for r in download(*args, **opts)] == first
    assert [r["店铺"] for r in download(*args, q="A", **opts)] == first[::-1]
    response = store_scope.bi({"source": "api", "view": "store", "start": DAY, "end": DAY,
                               "sort": "buy_box", "order": "desc" if desc else "asc", "q": "A"})
    assert [r["store"] for r in response["rows"]] == first[::-1]


def test_percent_change_and_absolute_delta_have_different_orders():
    warehouse.replace_day(1, BEFORE, "USD", [product("A", 100), product("B", 1)])
    warehouse.replace_day(1, DAY, "USD", [product("A", 120), product("B", 2), product("C", 9)])
    args = ("asin", DAY, DAY, [1])
    assert [r["asin"] for r in query.table(*args, sort="amount_delta")["rows"]] == ["A", "C", "B"]
    assert [r["asin"] for r in query.table(*args, sort="amount_change")["rows"]] == ["B", "A", "C"]
    assert [r["销售额环比"] for r in download(*args, sort="amount_change")] == ["1.0", "0.2", ""]
    assert [r["销售额环比"] for r in download(*args, sort="amount_change", desc=False)] == ["0.2", "1.0", ""]


def test_export_direction_scope_permissions_and_legacy_default(monkeypatch):
    from app.main import app
    from app.services import ivyea_ops_tools

    warehouse.replace_day(1, DAY, "USD", [product("A", 0, "95"), product("B", 20, "80")])
    warehouse.replace_day(2, DAY, "USD", [product("NOT-SHARED", 350, "100")])
    params = {"start": DAY, "end": DAY, "sids": "1", "scope_id": warehouse.scope_id()}
    with closing(TestClient(app)) as client:
        for route in ("table", "export"):
            url = "/api/bi/" + route
            assert client.get(url, params=params).status_code == 401
            monkeypatch.setattr(users, "get_by_id", lambda uid: {"id": uid, "email": "tester@example.invalid",
                                                                 "role": "user", "status": "active", "permissions": []})
            client.cookies.set(settings.session_cookie_name, issue_session(37, "user"))
            assert client.get(url, params=params).status_code == 403
            client.cookies.clear()
        client.cookies.set(settings.session_cookie_name, issue_session("admin", "admin"))
        url = "/api/bi/export"
        for options, expected in [({}, ["B", "A"]), ({"sort": "unknown"}, ["B", "A"]),
                                  ({"desc": False}, ["A", "B"]), ({"sort": "buy_box"}, ["A", "B"]),
                                  ({"sort": "buy_box", "desc": False}, ["B", "A"])]:
            result = client.get(url, params={**params, **options})
            assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
            assert "NOT-SHARED" not in result.text
            assert [r["ASIN"] for r in csv.DictReader(StringIO(result.content.decode("utf-8-sig")))] == expected
        assert client.get(url, params={**params, "desc": "invalid"}).status_code == 422
        # 能力层首次执行后给出站内下载地址，二次打开仍须保持方向并复核授权。
        with closing(asyncio.new_event_loop()) as loop:
            reply = loop.run_until_complete(ivyea_ops_tools.call_tool(
                "bi.export", {**params, "sort": "buy_box", "desc": False},
                principal={"role": "admin", "id": "admin", "email": "admin", "permissions": []},
            ))
        assert reply["ok"]
        link = reply["result"]["download"]
        assert "desc=false" in link and "sort=buy_box" in link
        file = client.get(link)
        assert file.status_code == 200
        assert [r["ASIN"] for r in csv.DictReader(StringIO(file.content.decode("utf-8-sig")))] == ["B", "A"]
        warehouse.save_stores([{"sid": 2, "name": "乙", "country": "JP"}], snapshot=True)
        assert client.get(link).status_code == 409
        assert client.get(url, params=params).status_code == 409


def test_equal_rates_with_unequal_weights_are_ties():
    warehouse.replace_day(1, DAY, "USD", [
        product("A", 1, "95", 3), product("B", 1, "95", 1),
        product("C", 1, "94.9999999999", 3), product("D", 1, "95.0000000001", 1),
    ])
    args = ("asin", DAY, DAY, [1])
    for desc, expected in [(True, ["D", "A", "B", "C"]), (False, ["C", "A", "B", "D"])]:
        paged = [query.table(*args, sort="buy_box", desc=desc, limit=2, offset=i)["rows"] for i in (0, 2)]
        assert [r["asin"] for page in paged for r in page] == expected
        assert [r["ASIN"] for r in download(*args, sort="buy_box", desc=desc)] == expected
