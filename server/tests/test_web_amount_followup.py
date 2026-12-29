"""Synthetic checks for browser evidence, cancelled readers and CSV metadata."""
import asyncio
import threading
import csv
import io
import time

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services.bi import warehouse, query, sync
from app.services.data_gateway import member, routing, performance_grid as grid

DAY = "2025-03-10"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")


def test_csv_absent_empty_and_filtered():
    warehouse.save_stores([{"sid": 1, "name": "A", "country": "DE"}])

    def csv_state(q=""):
        raw = query.export_csv("asin", DAY, DAY, [1], q=q, compare=False)
        row, = csv.DictReader(io.StringIO(raw.lstrip("\ufeff")))
        assert row["ASIN"] == row["销售额（USD）"] == ""
        assert row["报表币种"] == "USD" and row["开始日期"] == row["结束日期"] == DAY
        return row["记录类型"], row["日期完整性"], row["未完整日期"]

    assert csv_state() == ("数据未齐", "missing", DAY)
    warehouse.replace_day(1, DAY, "USD", [])
    assert csv_state() == ("已核实空表", "complete", "")
    warehouse.replace_day(1, "2025-03-09", "USD", [{"asin": "B0DEMO0001", "amount": 2}])
    prior = query.export_csv("asin", DAY, DAY, [1])
    assert [r["记录类型"] for r in csv.DictReader(io.StringIO(prior))] == ["已核实空表", "仅上期"]
    warehouse.replace_day(1, DAY, "USD", [{"asin": "B0DEMO0001", "amount": 0}])
    assert csv_state("none") == ("筛选无匹配", "complete", "")


def test_read_time_excludes_failed_and_prior_authorization():
    lx = routing.LX
    def grant(previous=""):
        member.connect_browser(lx, "test", actor="admin", cap=None, on_demand=False, previous=previous)
        return member.permission(lx)

    cfg = grant()
    assert member.shop_status()["last_read_at"] == 0
    claim = member._reserve(lx, cfg, time.time())
    member._end(lx, cfg, claim, "")
    assert member.shop_status()["last_read_at"] > 0
    cfg = grant(cfg["rev"])
    assert member.shop_status()["last_read_at"] == 0
    with member._db(True) as c:
        c.execute("UPDATE permissions SET next=0")
    claim = member._reserve(lx, cfg, time.time())
    member._end(lx, cfg, claim, "failed", revoke=False)
    assert member.shop_status()["last_read_at"] == 0


def test_cancel_waits_for_browser_cleanup():
    lx = routing.LX
    member.connect_browser(lx, "fixture", actor="admin", cap=None, on_demand=False, previous="")
    cfg = member.permission(lx)
    claim = member._reserve(lx, cfg, time.time())
    started, closed = threading.Event(), threading.Event()

    def reader(session, check):
        started.set()
        try:
            while True:
                time.sleep(.025)
                check()
        finally:
            closed.set()

    async def scenario():
        job = asyncio.create_task(member._browser(lx, cfg, claim, reader, timeout=3))
        assert await asyncio.to_thread(started.wait, 1)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert closed.is_set()

    asyncio.run(scenario())
    assert member.shop_status()["last_read_at"] == 0


def example(override=None):
    from app.services.data_gateway import web_evidence as e

    probe = e.Performance(None, DAY, DAY, "CNY")
    req = {"start_date": DAY, "end_date": DAY, "currency_code": "CNY",
           "date_type": "purchase", "summary_field": "asin", "stat_scope": "HAS_ACTIVITY", "date_view_type": "day", "total": 1}
    data = {"total": 1, "total_sum": {"currency_code": "CNY", "amount": 30, "volume": 3,
             "order_items": 2, "spend": 2, "ad_sales_amount": 10, "predict_gross_profit": -3, "gross_profit": 0},
            "list": [{"currency_code": "CNY"}]}
    probe.accept(e.GRID, req, data)
    probe.accept(e.EXPORT, {**req, **(override or {})}, None)
    return probe


@pytest.mark.parametrize("override", [{"currency_code": "USD"}, {"end_date": "2025-03-09"},
                                      {"date_view_type": "week"}, {"total": 2}])
def test_no_cross_period_or_currency_substitution(override):
    with pytest.raises(ServiceError):
        example(override).verify(1)


def test_export_must_match_response_and_visible_totals(monkeypatch):
    cols = ["日期", *grid.FIELDS]
    sample = {"ASIN": "B0DEMO0001", "日期": DAY, "店铺": "A-US", "销售额": 30, "订单量": 2, "销量": 3,
              "广告花费": 2, "广告销售额": 10, "订单毛利润": -3, "结算毛利润": 0}
    monkeypatch.setattr(grid.report_file, "_rows", lambda *_: [cols, [sample.get(k) for k in cols]])
    args = (b"synthetic", DAY, DAY, 1, {"销量": "3", "订单量": "2", "销售额": "￥30"})
    with pytest.raises(ServiceError):
        grid.parse(*args, currency="CNY")
    row, = grid.parse(*args, currency="CNY", evidence=example())
    assert row["currency"] == "CNY" and row["gross_profit"] == 0 and row["predict_gross_profit"] == -3
    for v in ("$30", 31):
        sample["销售额"] = v
        with pytest.raises(ServiceError):
            grid.parse(*args, currency="CNY", evidence=example())
    sample.update(销售额=30, 广告花费=None)
    partial, = grid.parse(*args, currency="CNY", evidence=example())
    assert partial.get("spend") is None and partial["amount"] == 30
    sample.update(销售额=30, 广告花费=0)
    with pytest.raises(ServiceError):
        grid.parse(*args, currency="CNY", evidence=example())


def test_settlement_original_currency_keys_and_conflicts():
    from app.services.data_gateway.web_evidence import Settlement, SETTLEMENT
    from app.services.data_gateway import store_fields

    row = {"MSKU": "example", "店铺": "A-US", "ASIN": "B0DEMO0001", "销售额": "$30",
           "广告费": "-$5", "结算毛利润": "0", "销量": "1"}
    orig = {"msku": "example", "storeName": "A-US", "asin": "B0DEMO0001", "currencyCode": "CAD",
            "totalSalesAmount": 30, "totalAdsCost": -5, "grossProfit": 0, "totalSalesQuantity": 1}

    def checked(**changes):
        proof = Settlement(None)
        proof.accept(SETTLEMENT, {"startDate": DAY, "endDate": DAY},
                     {"total": 1, "size": 20, "current": 1, "records": [{**orig, **changes}]})
        visible = dict(row)
        proof.bind([visible], (DAY, DAY), 1, 1, 20)
        return store_fields.normalize("settlement", visible)

    assert checked()["currency"] == "CAD"
    assert "currency" not in checked(currencyCode=None)
    for change in ({"msku": "other"}, {"storeName": "B-US"}, {"totalSalesAmount": 29},
                   {"grossProfit": -1}, {"currencyCode": "CNY"}, {"totalSalesAmount": "¥30"},
                   {"totalSalesQuantity": "$1"}):
        with pytest.raises(ServiceError):
            checked(**change)

@pytest.mark.parametrize("label, code, fmt", [
    ("CURRENCY CODE", "USD", "General"), ("", "", "$#,##0.00"),
    ("", "", r"\$#,##0.00"), ("", "", '"USD "#,##0.00'), ("", "", "[$USD-409]#,##0"),
    ("Currency Code", "USD", "General"), ("币种代码", "USD", "General"), ("", "", '"$"#,##0.00'),
])
def test_other_currency_headers_and_excel_units_cannot_override_response(label, code, fmt):
    from openpyxl import Workbook

    book = Workbook()
    columns = ["日期", *grid.FIELDS, label]
    values = {"日期": DAY, "ASIN": "B0DEMO0001", "店铺": "A-US", "销量": 3, "销售额": 30,
              "广告花费": 2, "订单量": 2, "订单毛利润": -3, "广告销售额": 10, "结算毛利润": 0, label: code}
    book.active.append(columns)
    book.active.append([values.get(k) for k in columns])
    book.active.cell(2, columns.index("销售额")+1).number_format = fmt
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    with pytest.raises(ServiceError, match="币种"):
        grid.parse(stream.getvalue(), DAY, DAY, 1, {"销量": "3", "订单量": "2", "销售额": "￥30"},
                   currency="CNY", evidence=example())

def test_unallocated_profit_requires_verified_totals(monkeypatch):
    cols = ["日期", *grid.FIELDS]
    product = {"ASIN": "B0DEMO0001", "日期": DAY, "店铺": "A-US", "销售额": 30, "订单量": 2, "销量": 3,
               "广告花费": 2, "广告销售额": 10, "订单毛利润": 0, "结算毛利润": 0}
    item = {"ASIN": "-", "日期": DAY, "店铺": "A-US", "销售额": 0, "订单量": 0, "销量": 0,
            "广告花费": 0, "广告销售额": 0, "订单毛利润": -3, "结算毛利润": 0}
    monkeypatch.setattr(grid.report_file, "_rows", lambda *_: [cols, *[[r.get(k) for k in cols] for r in [product, item]]])
    probe = example()
    probe.summary = (probe.summary[0], 2, *probe.summary[2:])
    probe.export = (probe.export[0], 2)
    args = (b"synthetic", DAY, DAY, 2, {"销量": "3", "订单量": "2", "销售额": "￥30"})
    rows = grid.parse(*args, currency="CNY", evidence=probe)
    assert rows[1]["asin"] == "-" and rows[1]["unallocated"] and rows[1]["predict_gross_profit"] == -3
    assert not rows[1]["parent_asin"] and "未分配" in rows[1]["item_name"]
    with pytest.raises(ServiceError):
        grid.normalize(item, DAY, DAY, currency="CNY")
    for key, value in [("ASIN", ""), ("ASIN", "???"), ("父ASIN", "B0DEMO0001"), ("订单毛利润", -4),
                       ("退款量", 1), ("订单毛利润", None), ("销量", 3), ("销售额", 12), ("点击", 2)]:
        before = item.copy()
        item[key] = value
        with pytest.raises(ServiceError):
            grid.parse(*args, currency="CNY", evidence=probe)
        item.clear()
        item.update(before)
