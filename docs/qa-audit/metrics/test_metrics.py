"""业务输入均为手工构造。复算只用原始输入及业务定义，禁止用被测派生函数生成期望。"""

import asyncio
import csv
from datetime import datetime, date
from decimal import Decimal
from io import BytesIO, StringIO
import sqlite3

import pytest
from openpyxl import Workbook

from app.core.errors import ServiceError
from app.core.security import ADMIN_ID
from app.services import lingxing_service, ivyea_ops_tools
from app.services.bi import source, warehouse, sync
from app.services.data_gateway import performance, performance_grid, shop_reports

D = "2025-01-12"
PREV = "2025-01-11"
A = "B0DEMO0001"
B = "B0DEMO0002"
P = "B0PARENT01"
PERIOD = {"start": D, "end": D}
# 工具会复核账号。HTTP 夹具和工具必须指向同一位内置管理员。
ADMIN = {"role": "admin", "id": ADMIN_ID}


def api_row(asin=A, sid=1, **kw):
    return {
        "asins": [{"asin": asin, "sid": str(sid)}],
        "parent_asins": [{"parent_asin": P, "sid": str(sid)}],
        "currency_code": "USD",
        "item_name": "示例" + asin,
        "volume": 5,
        "order_items": 4,
        "amount": "120.25",
        "sessions_total": 80,
        "page_views_total": 180,
        "impressions": 1500,
        "clicks": 30,
        "spend": "13.75",
        "ad_sales_amount": "50.25",
        "ad_order_quantity": 2,
        "gross_profit": "11.75",
        "predict_gross_profit": "21.25",
        "return_count": 1,
        "return_goods_count": 0,
        "buy_box_percentage": "80",
        "afn_fulfillable_quantity": 18,
        **kw,
    }


SECOND = api_row(
    B,
    volume=2,
    order_items=1,
    amount="79.75",
    sessions_total=20,
    page_views_total=30,
    impressions=500,
    clicks=10,
    spend="6.25",
    ad_sales_amount="29.75",
    ad_order_quantity=1,
    gross_profit="-3.75",
    predict_gross_profit="-1.25",
    return_count=0,
    return_goods_count=2,
    buy_box_percentage="95",
    afn_fulfillable_quantity=6,
)


def fetch(monkeypatch, raw, sid=1):
    async def gateway(route, params, **kwargs):
        assert route.endswith("productPerformance/openApi/asinList")
        assert params["start_date"] == params["end_date"] == D
        assert (params["sid"], params["currency_code"], params["summary_field"]) == (str(sid), "USD", "asin")
        return {"code": 0, "data": {"total": len(raw), "list": list(raw)}}

    monkeypatch.setattr(lingxing_service, "call_openapi_read", gateway)
    return asyncio.run(source.fetch_store_day(sid, D, "USD"))


def seed(mp, *raw):
    warehouse.save_stores([{"sid": 1, "name": "模拟甲", "country": "US"}])
    warehouse.replace_day(1, D, "USD", fetch(mp, raw or [api_row(), SECOND]))


def bi(http, route="overview", **kw):
    res = http.get("/api/bi/" + route, params={**PERIOD, **kw})
    assert res.status_code == 200, res.text[:240]
    assert "no-store" in res.headers["cache-control"]
    if route == "export":
        return list(csv.DictReader(StringIO(res.content.decode("utf-8-sig"))))
    return res.json()


def local(http, rev, kind, **params):
    res = http.get("/api/data-sources/lingxing-boards/" + kind, params={"revision": rev, **params})
    assert res.status_code == 200, res.text[:240]
    return res.json()


def tool(name, **params):
    return asyncio.run(ivyea_ops_tools.call_tool(name, params, principal=ADMIN))


def test_business_math(http, monkeypatch, observe):
    """001 API 解析至原库、总览、按天图表、明细、导出和 bi_query 的业务指标一致"""
    seed(monkeypatch)
    expected = {
        "amount": 200,
        "volume": 7,
        "order_items": 5,
        "aov": 40,
        "sessions_total": 100,
        "page_views_total": 210,
        "gross_profit": 8,
        "predict_gross_profit": 20,
        "margin": 0.1,
        "settled_margin": 0.04,
        "spend": 20,
        "ad_sales_amount": 80,
        "acos": 20 / 80,
        "tacos": 20 / 200,
        "roas": 80 / 20,
        "ctr": 40 / 2000,
        "cvr": 5 / 100,
        "cpc": 20 / 40,
        "ad_order_share": 3 / 5,
        "buy_box": (0.8 * 80 + 0.95 * 20) / 100,
        "return_count": 1,
        "return_goods_count": 2,
        "refund_rate": 1 / 7,
    }
    with warehouse.connect() as db:
        assert tuple(
            db.execute("SELECT COUNT(*), SUM(amount), SUM(spend), SUM(gross_profit) FROM bi_asin_daily").fetchone()
        ) == (2, 200, 20, 8)
    response = bi(http)
    observe({k: response["totals"][k] for k in expected})
    assert response["quality"] == "complete"
    report = tool("bi_query", **PERIOD, source="api")
    assert report["ok"], report.get("error")
    assert report["result"]["currency"] == "USD"
    for out in (
        response["totals"],
        response["series"][0],
        response["stores"][0],
        bi(http, "table", dim="parent")["rows"][0],
        report["result"]["totals"],
    ):
        for key, value in expected.items():
            assert out[key] == pytest.approx(value, abs=0.00000051), key
    exported = bi(http, "export")
    assert {r["ASIN"] for r in exported} == {A, B}
    for label, value in [("销售额", 200), ("广告花费", 20), ("结算毛利", 8), ("订单毛利", 20)]:
        assert sum(Decimal(r[label + "（USD）"]) for r in exported) == value


def test_zero_denominators(http, monkeypatch, observe):
    """002 零分母返回空比率，负数毛利保留，零销售日与未同步日区分"""
    seed(
        monkeypatch,
        api_row(
            amount=0,
            spend=0,
            ad_sales_amount=0,
            sessions_total=0,
            volume=0,
            order_items=0,
            impressions=0,
            clicks=0,
            predict_gross_profit=-25,
        ),
    )
    day, zero = bi(http, start=PREV)["series"]
    keys = ("cpc", "cvr", "roas", "acos", "tacos", "ctr", "margin", "refund_rate", "buy_box")
    observe({k: zero[k] for k in keys})
    assert all(zero[k] is None for k in keys)
    assert zero["amount"] == 0 and zero["predict_gross_profit"] == -25
    assert day["amount"] is None and not day["complete"] and zero["complete"]


def test_same_asin_multi_store(http, monkeypatch, observe):
    """003 相同 ASIN 跨店隔离，切换折算币种时只纳入同币种且暴露缺日"""
    seed(monkeypatch, api_row())
    warehouse.save_stores([{"sid": 2, "country": "DE", "name": "模拟乙"}])
    warehouse.replace_day(2, D, "USD", fetch(monkeypatch, [api_row(sid=2, amount=88)], 2))
    assert bi(http)["totals"]["amount"] == 208.25
    assert bi(http, sids="2,2")["totals"]["amount"] == 88
    warehouse.replace_day(2, D, "CNY", [{"asin": A, "amount": 528}])
    result = bi(http)
    observe([result["quality"], result["totals"]["amount"]])
    assert result["quality"] == "partial" and result["totals"]["amount"] == 120.25
    assert not result.get("prev")
    assert http.get("/api/bi/table", params={**PERIOD, "sids": "-1"}).status_code == 422


def test_atomic_retry(http, monkeypatch, observe):
    """004 重复换日不重复累加，唯一键失败回滚，刷新失败不覆盖历史，成功后清除过期标记"""
    for _ in range(2):
        seed(monkeypatch)
    with pytest.raises(sqlite3.IntegrityError):
        warehouse.replace_day(1, D, "USD", [{"asin": A, "amount": 99}] * 2)
    assert bi(http)["totals"]["amount"] == 200
    warehouse.mark_error(1, D, "USD", "temporary")
    stale = bi(http)
    assert stale["quality"] == "stale" and stale["totals"]["amount"] == 200
    warehouse.replace_day(1, D, "USD", [{"asin": A, "amount": 99}])
    fresh = bi(http)
    observe([stale["quality"], fresh["quality"], fresh["totals"]["amount"]])
    assert fresh["quality"] == "complete" and fresh["totals"]["amount"] == 99


@pytest.mark.parametrize("fault", ["duplicate", "short", "changed", "foreign_currency", "missing_amount", "unassigned"])
def test_bad_pages(monkeypatch, fault, observe):
    """005 重复、缺页、总量变化、错币种、缺额与未归属业务行须拒收且保留原表"""
    seed(monkeypatch)
    monkeypatch.setattr(source, "PAGE", 1)
    calls = []

    async def gateway(route, params, **kwargs):
        i = params["offset"]
        calls.append(i)
        row = dict(SECOND)
        if fault == "foreign_currency":
            row.update(currency_code="EUR")
        if fault == "missing_amount":
            row.pop("amount")
        if fault == "unassigned":
            row["asins"] = []
        rows = [api_row()] if not i or fault == "duplicate" else [] if fault == "short" else [row]
        return {"data": {"list": rows, "total": 3 if i and fault == "changed" else 2}}

    async def stores():
        return [{"sid": 1}]

    monkeypatch.setattr(sync, "_store_list", stores)
    monkeypatch.setattr(sync._openapi, "is_configured", lambda: True)
    monkeypatch.setattr(sync._gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(sync, "_CALL_GAP_S", 0)
    monkeypatch.setattr(sync, "plan", lambda ids: [(1, D)])
    monkeypatch.setattr(lingxing_service, "call_openapi_read", gateway)
    asyncio.run(sync.sync_once(trigger="audit"))
    state = warehouse.sync_states([1], [D])[1, D]
    observe([calls, state["error"]])
    assert calls == [0, 1] and state["error"]
    with warehouse.connect() as db:
        assert db.execute("SELECT SUM(amount) FROM bi_asin_daily").fetchone()[0] == 200


@pytest.mark.parametrize("fault", ["sid", "currency", "spend", "orders"])
def test_invalid_source_never_complete(http, monkeypatch, fault, observe):
    """006 错店、币种不明、无效广告费、非法订单量均须拒收或显式标为不完整"""
    invalid = {
        "sid": {"sid": 2},
        "currency": {"currency_code": ""},
        "spend": {"spend": "NaN"},
        "orders": {"order_items": -2.5},
    }
    try:
        seed(monkeypatch, api_row(**invalid[fault]))
    except ValueError as exc:
        assert "缺少列表" not in str(exc)
        observe(str(exc))
        return
    result = bi(http)
    totals = result["totals"]
    observe(
        [
            result.get("quality"),
            result["currency"],
            result["stores"][0]["sid"],
            totals["amount"],
            totals["order_items"],
            totals["spend"],
            totals["acos"],
        ]
    )
    assert result.get("quality") not in ("complete", None)


def test_timezone_and_dst(observe):
    """007 美日两站使用均已结束的业务日，美西夏令时边界按本地日历"""
    from app.services.bi import business_time

    stores = [{"country": "US"}, {"country": "JP"}]
    before = datetime.fromisoformat("2025-03-10T06:59:59+00:00").timestamp()
    dates = [business_time.today(stores, d).isoformat() for d in (before, before + 1)]
    observe(dates)
    assert dates == ["2025-03-09", "2025-03-10"]
    assert business_time.quality("2025-03-09", before, stores, before + 1) == "unconfirmed"
    assert business_time.needs_refresh("2025-03-09", before, stores, before + 1)


def test_compare_and_csv(http, monkeypatch, observe):
    """008 本期有新增、上期有消失时两期并集、分店环比、库存和 CSV 一致"""
    seed(monkeypatch)
    warehouse.replace_day(
        1,
        PREV,
        "USD",
        [{"asin": A, "amount": 100}, {"asin": "B0GONE0001", "amount": 99.75, "afn_fulfillable_quantity": 88}],
    )
    data = bi(http, "export")
    gone = next(r for r in data if r["ASIN"] == "B0GONE0001")
    assert gone["FBA可售"] == "" and Decimal(gone["销售额（USD）"]) == 0
    diffs = [Decimal(r["销售额增量（USD）"]) for r in data]
    observe([str(d) for d in diffs])
    assert sum(diffs) == Decimal(".25")
    assert bi(http)["stores"][0]["amount_delta"] == 0.25
    assert bi(http, "table", dim="parent")["rows"][0]["afn_fulfillable_quantity"] == 24


def test_buybox_sort(http, monkeypatch, observe):
    """009 点击 Buybox 降序按赢得率 95%、80% 排列"""
    seed(monkeypatch)
    data = bi(http, "table", sort="buy_box", desc=True)["rows"]
    observe([r["buy_box"] for r in data])
    assert [r["asin"] for r in data] == [B, A]


def test_csv_ascending(http, monkeypatch, observe):
    """010 销售额升序导出的 ASIN 列表与页面表格顺序一致"""
    seed(monkeypatch)
    opts = {"sort": "amount", "desc": False}
    rows = [r["asin"] for r in bi(http, "table", **opts)["rows"]]
    output = [r["ASIN"] for r in bi(http, "export", **opts)]
    observe([rows, output])
    assert rows == [B, A] and output == rows


def test_parent_search(http, monkeypatch, observe):
    """011 父 ASIN 按子体筛选后，销售额和 FBA 可售均限于所选子体"""
    seed(monkeypatch)
    (row,) = bi(http, "table", dim="parent", q=A)["rows"]
    observe([row["amount"], row["afn_fulfillable_quantity"]])
    assert (row["amount"], row["afn_fulfillable_quantity"]) == (120.25, 18)


def test_diagnosis_rounding(monkeypatch, observe):
    """012 3000 个同结构商品毛利率各提高 1.2 个点，归因加和误差至多 0.01 点"""
    seed(monkeypatch)
    for day, profit in [(PREV, 10), (D, 11.2)]:
        warehouse.replace_day(
            1, day, "USD", [{"asin": f"B0{i:08}", "amount": 100, "predict_gross_profit": profit} for i in range(3000)]
        )
    raw = tool("bi_margin_diagnosis", source="api", **PERIOD)
    assert raw["ok"], raw.get("error")
    r = raw["result"]
    observe(r["summary"])
    assert r["delta_pts"] == 1.2 and abs(r["rate_pts"] + r["mix_pts"] - r["delta_pts"]) <= 0.01
    assert r["rate_pts"] == pytest.approx(1.2, abs=0.01) and not r["mix_pts"]


def sheet_row(**kw):
    return {
        "日期": D,
        "ASIN": A,
        "父ASIN": P,
        "店铺": "模拟甲-US",
        "国家": "美国",
        "销量": 9,
        "订单量": 5,
        "销售额": "$1,210.50",
        "Buybox赢得率": "75%",
        "Sessions-Total": 100,
        "订单毛利润": "($25.50)",
        "FBA可售": 11,
        "广告花费": 22,
        "广告销售额": 220,
        **kw,
    }


def sheet(raw, start=D, end=D, amount=1210.50):
    cols = ["日期", *performance_grid.FIELDS]
    book = Workbook()
    book.active.append(cols)
    for row in raw:
        book.active.append([row.get(k) for k in cols])
    content = BytesIO()
    book.save(content)
    book.close()
    return performance_grid.parse(
        content.getvalue(), start, end, len(raw), {"销售额": amount, "销量": 9 * len(raw), "订单量": 5 * len(raw)}
    )


def test_web_xlsx_to_export(rev, http, monkeypatch, observe):
    """013 XLSX 转换、写仓、双来源及币种分离，申明的商品金额与 CSV、工具一致"""
    seed(monkeypatch, api_row())
    data = sheet([sheet_row()])
    performance.save(rev, "USD", D, D, data, verified_export=True)
    performance.save(rev, "CNY", D, D, [{**data[0], "amount": 7777}])
    opts = {"source": "web", "revision": rev}
    ov = bi(http, **opts)
    (exported,) = bi(http, "export", **opts)
    assert exported["销售额（USD）"] == "1210.5" and Decimal(exported["订单毛利（USD）"]) == Decimal("-25.50")
    t = ov["totals"]
    observe([t["amount"], t["predict_gross_profit"], t["buy_box"], t["acos"], t["cvr"]])
    assert (t["amount"], t["predict_gross_profit"], t["buy_box"], t["acos"], t["cvr"]) == (
        1210.5,
        -25.5,
        0.75,
        0.1,
        0.05,
    )
    assert ov["stores"][0]["sid"] < 0
    assert bi(http)["totals"]["amount"] == 120.25
    assert http.get("/api/bi/table", params={**PERIOD, **opts, "sids": "1"}).status_code == 422
    assert tool("bi_query", source="web", **PERIOD)["result"]["totals"] == t
    assert not tool("bi_query", source="web", sids="1", **PERIOD)["ok"]


@pytest.mark.parametrize("fault", ["duplicate", "checksum", "out_of_range", "invalid_day", "count"])
def test_reject_bad_xlsx(fault, observe):
    """014 拒收 XLSX 重复、合计不符、跨期、错误日期和非法数量"""
    test = {
        "duplicate": [sheet_row()] * 2,
        "checksum": [sheet_row(销售额=1211)],
        "out_of_range": [sheet_row(日期=PREV)],
        "invalid_day": [sheet_row(日期="2025-02-29")],
        "count": [sheet_row(销量=-5)],
    }
    with pytest.raises(ServiceError) as result:
        sheet(test[fault])
    observe(result.value.detail)


def test_web_partial_margin(rev, http, observe):
    """015 一条有毛利、一条缺毛利时禁止以两条销售额作分母给出无提示的完整毛利率"""
    rows = [sheet_row(销售额=100, 订单毛利润=20), sheet_row(ASIN=B, 销售额=300, 订单毛利润="--")]
    performance.save(rev, "USD", D, D, sheet(rows, amount=400), verified_export=True)
    result = bi(http, source="web", revision=rev)
    t = result["totals"]
    observe([t["amount"], t["predict_gross_profit"], t["margin"], result.get("quality")])
    assert result.get("quality") not in ("complete", None) or t["margin"] is None


def test_web_blank_margin_tool(rev, http, observe):
    """016 两期网页订单毛利均未知，毛利率归因工具应暂停或保留空值"""
    rows = [sheet_row(日期=d, 订单毛利润="--") for d in (PREV, D)]
    performance.save(rev, "USD", PREV, D, sheet(rows, PREV, D, 2421), verified_export=True)
    overview = bi(http, source="web", revision=rev)
    assert overview["totals"]["margin"] is None
    report = tool("bi_margin_diagnosis", source="web", **PERIOD)
    if not report["ok"]:
        assert report.get("status_code") in (409, 422)
        observe(report.get("detail"))
        return
    dec = report["result"]
    observe([overview["totals"]["margin"], dec["profit"], dec["summary"]])
    assert dec["profit"] is None and dec["margin"] is None and dec["delta_pts"] is None


def test_overview_truncation(monkeypatch, observe):
    """017 长报表进入工具后仍保留总金额、两期、币种、质量和截断提示"""
    seed(monkeypatch)
    for sid in range(2, 49):
        warehouse.save_stores([{"sid": sid, "name": "模拟" + str(sid), "country": "US"}])
        warehouse.replace_day(sid, D, "USD", [{"asin": A, "amount": 10}])
    for sid in range(1, 49):
        warehouse.replace_day(sid, PREV, "USD", [{"asin": A, "amount": 12}])
    report = tool("bi_query", source="api", **PERIOD)
    assert report["ok"]
    result = report["result"]
    actual = [
        result["totals"]["amount"],
        result["prev"]["totals"]["amount"],
        result["currency"],
        result["quality"],
        result["start"],
        result["end"],
        bool(report.get("truncated")),
    ]
    observe(actual)
    assert actual == [670, 576, "USD", "complete", D, D, True] and result["detail_note"]


def test_settlement(rev, http, observe):
    """018 结算含缺 ASIN 费用、多币种与同 ASIN 多 MSKU，各店合计准确且商品排行不吸收费行"""
    base = {
        "店铺": "模拟甲",
        "站点": "US",
        "币种": "USD",
        "ASIN": A,
        "MSKU": "货号1",
        "销售额": 150,
        "毛利": 35,
        "广告费": -11.25,
        "广告销售额": 45,
    }
    fee = {**base, "ASIN": "-", "MSKU": "调整", "毛利": -15.87, "广告费": 0, "销售额": 0, "广告销售额": 0}
    raw = [base, {**base, "MSKU": "货号2"}, fee, {**fee, "站点": "JP", "币种": "JPY", "毛利": -500}]
    shop_reports.save(rev, "settlement", raw, period=("2025-01-06", D))
    result = local(http, rev, "profit")
    cards = {r["currency"]: r for r in result["stores"]}
    usa, jp = cards["USD"], cards["JPY"]
    observe([usa["profit"], usa["margin"], jp["profit"], result["summary"]])
    assert (usa["sales"], usa["ads_cost"], usa["profit"], usa["margin"], usa["tacos"]) == (
        300,
        22.5,
        54.13,
        0.1804,
        0.075,
    )
    assert (jp["sales"], jp["profit"], jp["margin"], jp["asins"]) == (0, -500, None, 0)
    assert result["without_asin"] == 2 and result["rows"][0]["profit"] == 70 and result["summary"]["asins"] == 1
    ads = local(http, rev, "ads")
    assert ads["mixed_currency"] and ads["totals"]["spend"] is None and ads["by_currency"]["USD"]["acos"] == 0.25
    report = tool("store_profit", source="web", days=7)
    assert report["ok"] and report["result"]["quality"] == "partial"


def test_undetermined_currency(rev, http, observe):
    """019 没有站点和币种，含不同货币符号的导入须拒收或提示，禁止标记为完整"""
    data = [
        {"店铺": "模拟甲", "ASIN": A, "销售额": "$50", "毛利": "$10"},
        {"店铺": "模拟甲", "ASIN": B, "销售额": "€100", "毛利": "€30"},
    ]
    try:
        shop_reports.save(rev, "settlement", data, period=("2025-01-06", D))
    except ServiceError as exc:
        observe(exc.detail)
        return
    result = local(http, rev, "profit")
    observe([[r["currency"], r["sales"], r["profit"], result.get("quality")] for r in result["stores"]])
    assert result.get("quality") not in ("complete", None) or {r["currency"] for r in result["stores"]} == {
        "USD",
        "EUR",
    }


def test_campaigns(rev, http, observe):
    """020 单币种广告订单按点击计算 CVR，ACOS、ROAS、CTR、CPC 采用总和之比"""
    data = [
        {"广告活动": "甲", "花费": 8.25, "销售额": 25.10, "展示量": 800, "点击量": 13, "订单": 1},
        {"广告活动": "乙", "花费": 11.75, "销售额": 74.90, "展示量": 200, "点击量": 12, "订单": 4},
    ]
    # 站点不足以确定记账币种。保留原始缺币种样本，独立检查计数和不可汇总的金额。
    shop_reports.save(rev, "campaign", [{"店铺": "模拟甲", "站点": "US", **r} for r in data])
    unknown = local(http, rev, "ads")
    u = unknown["totals"]
    assert unknown["campaign_count"] == 2 and unknown["quality"] == "partial"
    assert unknown["missing_fields"]["currency"] == 2 and not unknown["by_currency"]
    assert all(u[k] is None for k in ("spend", "sales", "acos", "roas", "cpc"))
    assert (u["orders"], u["clicks"], u["impressions"], u["ctr"], u["cvr"]) == (5, 25, 1000, 0.025, 0.2)

    shop_reports.save(rev, "campaign", [{"店铺": "模拟甲", "站点": "US", "币种": "USD", **r} for r in data])
    board = local(http, rev, "ads")
    t = board["totals"]
    observe({"missing_currency": u, "USD": t})
    assert board["quality"] == "complete" and board["by_currency"] == {"USD": t}
    cost, sales, orders, clicks, views = (
        sum(Decimal(str(row[k])) for row in data) for k in ("花费", "销售额", "订单", "点击量", "展示量")
    )
    assert tuple(Decimal(str(t[k])) for k in ("acos", "roas", "cpc", "ctr", "cvr")) == (
        cost / sales, sales / cost, cost / clicks, clicks / views, orders / clicks
    )
    assert board["campaign_count"] == 2
    assert (t["spend"], t["sales"], t["orders"], t["clicks"], t["impressions"]) == (20, 100, 5, 25, 1000)
    assert (t["acos"], t["roas"], t["cpc"], t["ctr"], t["cvr"]) == (0.2, 5, 0.8, 0.025, 0.2)


def test_inventory(rev, http, observe):
    """021 库存补货公式、在途、库龄、休眠与缺在途字段一致，工具过滤休眠 SKU"""
    rows = [
        {
            "仓库": "示例仓",
            "MSKU": "一",
            "FBA可售": 25,
            "在途": 10,
            "可售天数": 10,
            "271-330天库龄": 2,
            "331-365天库龄": 1,
        },
        {"仓库": "示例仓", "MSKU": "二", "FBA可售": 0, "在途": 0, "可售天数": 0},
        {"仓库": "示例仓", "MSKU": "三", "FBA可售": 35, "可售天数": 40},
    ]
    shop_reports.save(rev, "fba", rows)
    inv = local(http, rev, "inventory", target_days=60, warn_days=21)
    a, b, c = [{r["msku"]: r for r in inv["rows"]}[i] for i in ("一", "二", "三")]
    observe([a["daily_sales"], a["cover_days"], a["restock"], inv["summary"]])
    assert (a["daily_sales"], a["cover_days"], a["restock"], a["status"], a["age_181_365"]) == (2.5, 14, 115, "low", 3)
    assert b["dormant"] and not b["restock"]
    assert c["restock"] is None and c["inbound"] is None
    report = tool("store_inventory", source="web")
    assert {r["msku"] for r in report["result"]["rows"]} == {"一", "三"}


def test_promo_attribution(rev, http, monkeypatch, observe):
    """022 活动卡单个活动的促销销量、金额和预算进度与产品表现全部促销分开"""
    from app.services.bi import business_time

    monkeypatch.setattr(business_time, "today", lambda *a, **kw: date(2025, 1, 13))
    row = performance_grid.normalize(sheet_row(促销销量=4, 促销订单量=3, 促销销售额=180, 促销折扣=-26), D, D)
    performance.save(rev, "USD", D, D, [row])
    shop_reports.save(
        rev,
        "promotion",
        [
            {
                "活动名称": "虚构促销",
                "店铺": "模拟甲",
                "站点": "US",
                "活动预算": 250,
                "已花费": 75,
                "促销销量": 2,
                "促销销售额": 100,
                "结束日期": D,
                "状态": "已结束",
            }
        ],
        origin="import",
    )
    assert not local(http, rev, "promo")["items"]
    report = local(http, rev, "promo", include_ended=True)
    (p,) = report["performance"]["rows"]
    (a,) = report["items"]
    observe([p["promotion_amount"], p["promotion_volume"], a["budget_used_pct"], a["sales_volume"]])
    assert report["performance"]["dates"][-1] == D
    assert (p["promotion_amount"], p["promotion_volume"], p["promotion_orders"]) == (180, 4, 3)
    assert (a["budget_used_pct"], a["sales_volume"], a["sales_amount"]) == (30, 2, 100)


def upload_campaign(http, rev, data, name="ads.csv"):
    return http.post(
        "/api/data-sources/lingxing-reports/campaign/import", params={"revision": rev}, files={"upload": (name, data)}
    )


def test_unknown_campaign_currency(rev, http, observe):
    """025 广告 CSV 未给币种且花费同时出现美元欧元符号，应拒收或禁止无提示混加"""
    payload = "广告活动,花费,销售额\n模拟甲,$20,$60\n模拟乙,€10,€90\n".encode()
    response = upload_campaign(http, rev, payload)
    if response.status_code in (409, 422):
        observe(response.json().get("detail"))
        return
    assert response.status_code == 200
    ads = local(http, rev, "ads", report="import")
    t = ads["totals"]
    observe([response.status_code, ads["mixed_currency"], t["spend"], t["sales"], t["acos"], ads["errors"]])
    assert ads["mixed_currency"] or t["spend"] is None or ads["errors"]


@pytest.mark.parametrize("invalid", ["bad_xlsx", "too_large", "ambiguous", "zero_bytes"])
def test_upload_preserves_previous(http, rev, invalid, observe):
    """026 上传损坏、过大、歧义列或空文件，拒收并恢复原广告记录"""
    good = "广告活动,花费,销售额,币种\n虚构,8.87,88.7,USD".encode("gb18030")
    assert upload_campaign(http, rev, good).json()["imported"] == 1
    if invalid == "too_large":
        data, name, status = b"x" * (8 * 1024 * 1024 + 1), "big.csv", 413
    elif invalid == "ambiguous":
        data, name, status = b"Campaign,Spend,Spend\nexample,10,20", "mixed.csv", 422
    elif invalid == "zero_bytes":
        data, name, status = b"", "empty.csv", 422
    else:
        data, name, status = b"not an XLSX", "bad.xlsx", 422
    response = upload_campaign(http, rev, data, name)
    after = local(http, rev, "ads", report="import")
    observe([response.status_code, after["totals"]["spend"], after["totals"]["acos"]])
    assert response.status_code == status
    assert after["campaign_count"] == 1 and after["totals"]["spend"] == 8.87 and after["totals"]["acos"] == 0.1


def test_revision_and_preference(rev, http, monkeypatch, observe):
    """027 账号切换后拒读旧版，每人偏好独立，显式来源不改偏好且空结果不回退"""
    from app.services.data_gateway import member, routing, store_scope

    seed(monkeypatch)
    performance.save(rev, "USD", D, D, sheet([sheet_row()]))
    store_scope.select(ADMIN, "web")
    second = {"role": "admin", "id": "qa-two"}
    store_scope.select(second, "api")
    assert tool("bi_query", **PERIOD)["result"]["totals"]["amount"] == 1210.5
    assert tool("bi_query", source="api", **PERIOD)["result"]["totals"]["amount"] == 200
    assert store_scope.preferred(ADMIN) == "web" and store_scope.preferred(second) == "api"
    new = member.connect_browser(routing.LX, "other-fixture", actor="qa", cap=None, on_demand=False, previous=rev)
    assert rev != new
    response = http.get("/api/bi/overview", params={**PERIOD, "revision": rev, "source": "web"})
    latest = tool("bi_query", **PERIOD)["result"]
    observe([response.status_code, latest["source"], latest["quality"], latest["totals"]["amount"]])
    assert response.status_code == 409 and latest["source"] == "web" and latest["totals"]["amount"] is None
    assert latest["quality"] == "missing" and latest["note"]


def test_health_and_pending(monkeypatch, observe):
    """028 对账两期完成后标一致，刷新错误后转为待补齐且停止归因"""
    # Python 3.9 首次导入 cockpit_sync 会创建 asyncio.Lock，须在事件循环内加载。
    async def load_health():
        from app.services import data_health

        return data_health

    data_health = asyncio.run(load_health())
    seed(monkeypatch)
    warehouse.replace_day(1, PREV, "USD", [{"asin": A, "amount": 50}])
    first = data_health.reconcile("api", "", D, D)
    warehouse.mark_error(1, D, "USD", "interrupted")
    stale = data_health.reconcile("api", "", D, D)
    diagnosis = tool("bi_margin_diagnosis", source="api", **PERIOD)
    observe([first, stale, diagnosis.get("status_code")])
    assert first["check"] == "一致" and first["compared"]
    assert stale["check"] == "待补齐" and stale["missing"] == [D] and not stale["compared"]
    assert not diagnosis["ok"] and diagnosis["status_code"] == 409
