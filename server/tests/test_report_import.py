"""Offline fixtures. No remote logins, prompts, or provider calls."""
from io import BytesIO
import json
import zipfile

import pytest
from openpyxl import Workbook

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.bi import sync
from app.services.data_gateway import member, performance, report_import as ingest, shop_reports, store_scope

DAY = "2025-01-01"
HEAD = "日期,店铺,ASIN,销量,订单量,销售额,币种\n"
LINE = DAY + ",示例-US,B0TEST0001,2,1,19.75,USD\n"


def login(previous="", uid="1"):
    cookies = [{"domain": "erp.lingxing.com", "name": k, "value": v}
               for k, v in (("company_id", "12"), ("uid", uid))]
    return member.connect_browser(performance.LX, json.dumps({"storage": {"cookies": cookies}}),
                                  actor="admin", cap=None, on_demand=False, previous=previous)


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    return {"revision": login(), "actor": "admin"}


def save(web, text, kind="", **kwargs):
    args = (text.encode("utf-8-sig"), "报表.csv", kind)
    preview = ingest.inspect(*args, **web, **kwargs)
    assert preview["imported"] == 0 and preview["shops"] == ["示例-US"]
    return ingest.commit(*args, **web, **kwargs, proof=preview["proof"])


def test_committed_reports_visible_to_bi_and_no_overwrite(web):
    a = save(web, HEAD + LINE)
    assert a["kind"] == "performance" and a["imported"] == 1
    assert save(web, HEAD + LINE)["duplicates"] == 1
    b = save(web, HEAD + LINE + LINE.replace("0001", "0002"))
    assert b["duplicates"] == b["imported"] == 1
    with pytest.raises(ServiceError):
        save(web, HEAD + LINE.replace("01-01", "01-02") + LINE.replace("19.75", "0"))
    saved = performance.snapshot(web["revision"], "USD")
    assert list(saved) == [DAY] and len(saved[DAY][0]) == 2
    result = store_scope.bi({"source": "web", "start": DAY, "end": DAY, "view": "asin"})
    assert len(result["rows"]) == 2 and all(r["amount"] == 19.75 for r in result["rows"])


@pytest.mark.parametrize("text", [
    HEAD + LINE + LINE, HEAD + LINE.replace("19.75", "=2+3"), HEAD + LINE.replace("19.75", "NaN"),
    HEAD + LINE.replace(DAY, "9999-01-01"),
    HEAD + LINE.replace("19.75", "€7"), HEAD + LINE.replace(DAY, "2025-02-29"),
    HEAD + LINE.replace("2,1", "-2,1"), HEAD.replace("销量", "销量,订单量") + LINE,
    HEAD.replace("币种", "company_id,币种") + LINE.replace("USD", "888,USD"),
    HEAD.replace("币种", "国家,币种") + LINE.replace("USD", "日本,USD"),
])
def test_refuse_invalid_report(web, text):
    with pytest.raises(ServiceError):
        save(web, text)
    assert not performance.snapshot(web["revision"], "USD")


def test_proof_bound_to_actor_grant_file_and_state(web):
    data = (HEAD + LINE).encode()
    preview = ingest.inspect(data, "x.csv", **web)
    for actor, body in [("someone", data), ("admin", data.replace(b"19.75", b"99.99"))]:
        with pytest.raises(ServiceError):
            ingest.commit(body, "x.csv", revision=web["revision"], actor=actor, proof=preview["proof"])
    assert login(web["revision"]) == web["revision"]
    with pytest.raises(ServiceError):
        ingest.commit(data, "x.csv", proof=preview["proof"], **web)
    save(web, HEAD + LINE)
    with pytest.raises(ServiceError):
        save(web, HEAD + LINE.replace("示例-US", "其他-CA"))
    login(web["revision"], uid="2")
    with pytest.raises(ServiceError):
        save(web, HEAD + LINE)


def book(sale):
    wb = Workbook()
    wb.active.append(["日期", "店铺", "ASIN", "销量", "订单量", "销售额"])
    wb.active.append([DAY, "示例-US", "B0TEST0001", 1, 1, sale])
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


def test_native_xlsx_explicit_currency_and_file_safety(web):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(513):
            z.writestr(f"sheet{i}.xml", b"0")
    for data, currency in ((book(5), ""), (book("=2+3"), "CNY"), (buf.getvalue(), "CNY")):
        with pytest.raises(ServiceError):
            ingest.inspect(data, "x.xlsx", currency=currency, **web)
    data = book(5)
    preview = ingest.inspect(data, "x.xlsx", currency="CNY", **web)
    assert ingest.commit(data, "x.xlsx", currency="CNY", proof=preview["proof"], **web)["imported"] == 1
    with pytest.raises(ServiceError):
        ingest.inspect(data, "x.xlsx", currency="USD", **web)


@pytest.mark.parametrize(("kind", "fields", "values"), [
    ("settlement", "ASIN,销售额,结算毛利润", "B0TEST0001,20,-4"),
    ("campaign", "广告活动,花费,广告销售额", "测试,5,12"),
    ("campaign_1d", "广告活动,活动编号,花费,广告销售额", "测试,331,5,12"),
    ("fba", "MSKU,FBA可售", "TEST-1,23"),
    ("promotion_calendar", "活动名称,开始日期,结束日期", "测试,2025-01-01,2025-01-22"),
    ("terms_1d", "广告账号ID,用户搜索词,花费,广告销售额,广告订单量,点击,曝光量", "51,示例,3,8,1,6,70"),
])
def test_other_boards(web, kind, fields, values):
    result = save(web, "日期,店铺,币种," + fields + "\n" + DAY + ",示例-US,USD," + values, kind)
    assert result["imported"] == 1
    snap = shop_reports.snapshot(web["revision"], kind)
    assert len(snap["rows"]) == 1 and snap["period"] == [DAY, DAY]


def test_excel_format_cannot_contradict_manual_code(web):
    wb = Workbook()
    wb.active.append(["日期", "店铺", "ASIN", "销量", "订单量", "销售额"])
    wb.active.append([DAY, "示例-US", "B0TEST0001", 1, 1, 4.75])
    wb.active["F2"].number_format = '"￥"#,##0.00'
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    with pytest.raises(ServiceError, match="币种"):
        ingest.inspect(stream.getvalue(), "x.xlsx", currency="USD", **web)


@pytest.mark.parametrize("mode", ["aggregate-first", "detail-first", "same-file"])
def test_settlement_granularity_cannot_double_count_asin(web, mode):
    head = "日期,店铺,币种,ASIN,MSKU,销售额,毛利,广告费\n"
    total = DAY + ",示例-US,USD,B0TEST0001,,20,5,-4\n"
    detail = total.replace(",,", ",S1,")
    if mode == "same-file":
        with pytest.raises(ServiceError, match="口径"):
            save(web, head + total + detail)
        assert not shop_reports.snapshot(web["revision"], "settlement")["rows"]
        return
    first, other = (total, detail) if mode == "aggregate-first" else (detail, total)
    save(web, head + first)
    before = shop_reports.snapshot(web["revision"], "settlement")
    with pytest.raises(ServiceError, match="口径"):
        save(web, head + other)
    assert shop_reports.snapshot(web["revision"], "settlement") == before


def test_settlement_increment_reconciles_store_history_and_ratios(web):
    from app.services.data_gateway import store_boards
    from app.services.warehouse import store

    head = "日期,店铺,币种,ASIN,MSKU,销售额,毛利,广告费\n"
    row = DAY + ",示例-US,USD,B0TEST0001,S1,20,5,-4\n"
    extra = DAY + ",示例-US,USD,B0TEST0001,S2,80,-8,-6\n"
    save(web, head + row)
    result = save(web, head + row + extra)
    assert result["duplicates"] == result["imported"] == 1
    board = store_boards.read(web["revision"], "profit")
    for item in (board["stores"][0], board["rows"][0]):
        assert (item["sales"], item["profit"], item["ads_cost"], item["signed_ads_cost"]) == (100, -3, 10, -10)
        assert (item["margin"], item["tacos"]) == (-.03, .1)
    history = store.observations(shop_reports._key(web["revision"], "settlement")[0])
    assert len(history) == 1 and len(history[0][0]["data"]["rows"]) == 2


def test_campaign_identifier_ambiguity_keeps_existing_totals(web):
    head = "日期,店铺,币种,活动编号,广告活动,花费,广告销售额\n"
    row = DAY + ",示例-US,USD,123,测试,5,12\n"
    save(web, head + row + row.replace("123", "456"))
    with pytest.raises(ServiceError, match="口径"):
        save(web, head + row.replace("123", ""))
    rows = shop_reports.snapshot(web["revision"], "campaign")["rows"]
    assert len(rows) == 2 and sum(r["ads_cost"] for r in rows) == 10


def test_ad_profile_cannot_belong_to_two_shops_in_one_upload(web):
    head = "日期,店铺,币种,广告账号ID,用户搜索词,花费,广告销售额,广告订单量,点击,曝光量\n"
    row = DAY + ",示例-US,USD,51,样本,3,8,1,6,70\n"
    other = row.replace("示例-US", "另一家-CA").replace("样本,", "样本二,")
    with pytest.raises(ServiceError, match="广告账号"):
        ingest.inspect((head + row + other).encode(), "ads.csv", **web)
    assert not shop_reports.snapshot(web["revision"], "terms_1d")["rows"]


@pytest.mark.parametrize("fault", ["earlier", "late", "unknown"])
def test_synced_settlement_cannot_replace_newer_import(web, fault):
    from time import time_ns

    started = time_ns()
    head = "日期,店铺,币种,ASIN,销售额,毛利,广告费\n"
    save(web, head + DAY + ",示例-US,USD,B0TEST0001,20,5,-4\n")
    rev = web["revision"]
    before = shop_reports.snapshot(rev, "settlement")
    day = "2024-12-31" if fault == "earlier" else DAY
    raw = {"店铺": "示例", "站点": "US", "币种": "USD", "ASIN": "B0TEST0001",
           "销售额": 2, "毛利": 1, "广告费": 0}
    with pytest.raises(ServiceError, match="日期|迟到"):
        shop_reports.save(rev, "settlement", [raw], period=None if fault == "unknown" else (day, day),
                          read_started_ns=started if fault == "late" else time_ns())
    assert shop_reports.snapshot(rev, "settlement") == before


def test_append_never_promotes_unverified_legacy_currency(web):
    from time import time

    rev = web["revision"]
    key = shop_reports._key(rev, "settlement")
    old = {"shop": "示例", "site": "US", "asin": "B0TEST0001", "currency": "USD",
           "sales": 20, "profit": 5, "ads_cost": 4}
    legacy = {"revision": 1, "data": {"kind": "settlement", "period": [DAY, DAY], "rows": [old]}}
    assert shop_reports.cache.remember(key, legacy, time())
    before = shop_reports.snapshot(rev, "settlement")
    assert before["currency_source"] == "legacy_unverified" and "currency" not in before["rows"][0]
    with pytest.raises(ServiceError, match="币种"):
        save(web, "日期,店铺,币种,ASIN,销售额,毛利,广告费\n" + DAY + ",示例-US,USD,B0TEST0002,80,-8,-6\n")
    assert shop_reports.snapshot(rev, "settlement") == before


def test_manual_schedule_never_relabels_order_codes_as_activities(web):
    rev = web["revision"]
    row = {"shop": "示例-US", "day": DAY, "code": "TEST", "asin": "B0TEST0001", "orders": 1}
    shop_reports.save(rev, "promotion_calendar", {"origin": "order-codes", "rows": [row]}, period=[DAY, DAY])
    before = shop_reports.snapshot(rev, "promotion_calendar")
    with pytest.raises(ServiceError, match="订单编码"):
        save(web, "日期,店铺,活动名称,开始日期,结束日期\n" + DAY + ",示例-US,样本," + DAY + "," + DAY,
             "promotion_calendar")
    assert shop_reports.snapshot(rev, "promotion_calendar") == before


@pytest.mark.parametrize("field", ["amount", "date", "identity"])
def test_same_file_hash_and_row_count_are_not_enough_for_a_duplicate(field):
    from copy import deepcopy

    old = {"revision": 2, "export_sha256": "a" * 64, "data": {
        "period": [DAY, DAY], "rows": [{"shop": "Demo", "site": "US", "asin": "B0TEST0001", "sales": 5}],
    }}
    item = deepcopy(old)
    if field == "amount":
        item["data"]["rows"][0]["sales"] = 6
    elif field == "identity":
        item["data"]["rows"][0]["asin"] = "B0TEST0002"
    else:
        item["data"]["period"] = ["2025-01-02", "2025-01-02"]
    with pytest.raises(ServiceError) as problem:
        ingest._merge("settlement", item, old)
    assert problem.value.status_code == 409
    assert ingest._merge("settlement", deepcopy(old), old) == 1


@pytest.mark.parametrize("fault", [
    "BEFORE INSERT ON entries BEGIN SELECT RAISE(IGNORE); END",
    "AFTER INSERT ON entries BEGIN UPDATE entries SET body=x'00' WHERE k=new.k; END",
    "BEFORE INSERT ON gateway_history BEGIN SELECT RAISE(IGNORE); END",
])
def test_warehouse_must_persist_both_snapshot_and_daily_observation(web, fault):
    from contextlib import closing
    from app.services.warehouse import store

    head = "日期,店铺,币种,ASIN,销售额,毛利,广告费\n"
    row = DAY + ",示例-US,USD,B0TEST0001,20,5,-4\n"
    extra = row.replace("0001", "0002")
    save(web, head + row)
    key = shop_reports._key(web["revision"], "settlement")[0]
    before = store.get(key), store.observations(key)
    with closing(store._connect()) as db:
        db.execute("CREATE TRIGGER interrupted " + fault)
    with pytest.raises(ServiceError) as error:
        save(web, head + row + extra)
    assert error.value.status_code == 503
    assert (store.get(key), store.observations(key)) == before


def test_reimport_of_identical_verified_web_rows_preserves_original(web):
    from copy import deepcopy

    uploaded = save(web, HEAD + LINE)
    rows = performance.snapshot(web["revision"], "USD")[DAY][0]
    prior = {"currency_evidence": "verified_export", "rows": rows, "export_sha256": uploaded["sha256"]}
    rows[0]["currency_source"] = "asinLists+download"
    original = deepcopy(prior)
    item = deepcopy(prior)
    item["rows"][0]["currency_source"] = "manual"
    assert ingest._merge("performance", item, prior) == 1
    assert prior == original
