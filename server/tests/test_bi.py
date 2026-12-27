"""经营分析（BI）：数据源解析、同步计划、聚合口径、导出。

夹具的形状照抄 apidoc.lingxing.com《查询产品表现》的「返回成功示例」（2026-11-29）：
金额是字符串（"0.00"）、计数是整数、buy_box_percentage 可以是 null、ASIN 在 asins 列表里、
sid 是字符串。字段名错一个，这里就会红。
"""
from __future__ import annotations

import asyncio
import time
from datetime import date

import pytest

from app.core.config import settings
from app.services import lingxing_service as lx
from app.services.bi import query as q
from app.services.bi import source, sync, warehouse


def _doc_row(asin="B085M7NH7K", sid="109", **over):
    """官方示例那一行（只留 BI 用到的字段），值可覆盖。"""
    row = {
        "asins": [{"amazon_url": f"https://www.amazon.com/dp/{asin}", "asin": asin, "sid": sid}],
        "parent_asins": [{"amazon_url": "https://www.amazon.com/dp/B0PARENT01", "parent_asin": "B0PARENT01", "sid": sid}],
        "item_name": "8P-SPEED Custom Car Floor Mats", "small_image_url": "https://m.media-amazon.com/x.jpg",
        "currency_code": "CNY",
        "volume": 0, "order_items": 0, "amount": "0.00", "net_amount": "0.00",
        "sessions_total": 0, "page_views_total": 0, "buy_box_percentage": None,
        "impressions": 0, "clicks": 0, "spend": "0.00", "ad_sales_amount": "0.00", "ad_order_quantity": 0,
        "gross_profit": "0.00", "predict_gross_profit": "0.00", "return_count": 0,
        "avg_star": "0.0", "reviews_count": 0, "cate_rank": 0, "afn_fulfillable_quantity": 0,
        "available_days": 0, "ads_sp_cost": "0.00", "shared_ads_sb_cost": "0.00", "ads_sd_cost": "0.00",
    }
    row.update(over)
    return row


@pytest.fixture(autouse=True)
def bi_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    warehouse._inited.clear()
    yield tmp_path


# ── 数据源解析 ──────────────────────────────────────────────────────────────

def test_normalize_doc_example():
    r = source.normalize_row(_doc_row())
    assert r["asin"] == "B085M7NH7K" and r["parent_asin"] == "B0PARENT01"
    assert r["amount"] == 0.0 and r["buy_box_percentage"] is None
    assert r["cate_rank"] is None          # 0 = 没有排名
    assert r["image"].startswith("https://")


def test_numbers_as_strings_and_buybox_percent():
    r = source.normalize_row(_doc_row(amount="1234.56", spend="100.5", buy_box_percentage="97.5",
                                      sessions_total=200, cate_rank=1520))
    assert r["amount"] == 1234.56 and r["spend"] == 100.5
    assert r["buy_box_percentage"] == pytest.approx(0.975)   # 百分数统一成小数
    assert r["cate_rank"] == 1520
    assert source.normalize_row(_doc_row(buy_box_percentage=0.9))["buy_box_percentage"] == 0.9


def test_row_without_asin_dropped():
    assert source.normalize_row({"asins": [], "volume": 3}) is None


def test_fetch_store_day_params_and_paging(monkeypatch):
    calls = []

    async def fake(route, params, method="POST", caller=""):
        calls.append(params)
        n = source.PAGE if params["offset"] == 0 else 3
        return {"code": 0, "data": {"total": source.PAGE + 3,
                                    "list": [_doc_row(asin=f"B0{params['offset']:04d}{i:04d}", volume=1) for i in range(n)]}}

    monkeypatch.setattr(lx, "call_openapi_read", fake)
    rows = asyncio.run(source.fetch_store_day(109, "2026-11-20", "CNY"))
    assert len(rows) == source.PAGE + 3
    first = calls[0]
    assert first["sid"] == "109"                         # 单店必须是字符串
    assert first["start_date"] == first["end_date"] == "2026-11-20"
    assert first["summary_field"] == "asin" and first["currency_code"] == "CNY"
    assert first["is_recently_enum"] is False
    assert [c["offset"] for c in calls] == [0, source.PAGE]


# ── 同步计划 ────────────────────────────────────────────────────────────────

def test_plan_newest_first_and_refresh_rules():
    today = date(2026, 11, 29)
    now = time.time()
    # 什么都没拉过：全要，且最新的天在最前
    todo = sync.plan([1, 2], today=today, now=now, days=5, cur="CNY")
    assert todo[0] == (1, "2026-11-29") and len(todo) == 10
    # 拉过了：老的天不再拉；最近 3 天超过 6 小时要重拉；今天超过 1 小时要重拉
    for d in ("2026-11-29", "2026-11-28", "2026-11-27", "2026-11-26", "2026-11-25"):
        warehouse.replace_day(1, d, "CNY", [])
    with warehouse.connect() as c:
        c.execute("UPDATE bi_sync_days SET synced_at=? WHERE sid=1", (now - 2 * 3600,))
        c.commit()
    todo1 = list(sync.plan([1], today=today, now=now, days=5, cur="CNY"))
    assert todo1 == [(1, "2026-11-29")]   # 只有今天（>1h），最近 3 天还没到 6 小时
    # 换了折算币种：全部重拉
    assert len(sync.plan([1], today=today, now=now, days=5, cur="USD")) == 5


def test_failed_day_retried_after_cooldown_and_ok_day_not_downgraded():
    today = date(2026, 11, 29)
    warehouse.mark_error(1, "2026-11-20", "CNY", "boom")
    now = time.time()
    assert (1, "2026-11-20") not in sync.plan([1], today=today, now=now, days=10, cur="CNY")
    assert (1, "2026-11-20") in sync.plan([1], today=today, now=now + 3600, days=10, cur="CNY")
    warehouse.replace_day(1, "2026-11-21", "CNY", [])
    warehouse.mark_error(1, "2026-11-21", "CNY", "later failure")
    st = warehouse.sync_states([1], ["2026-11-21"])[(1, "2026-11-21")]
    assert st["status"] == "ok" and st["error"] == "later failure"


def test_sync_stops_when_connection_broken(monkeypatch):
    from app.services import lingxing_openapi as lo
    # 故障注入不可污染同一进程里的下一次凭证重连。
    monkeypatch.setattr(lo, "_state_tags", {}, raising=False)
    monkeypatch.setattr(lo, "_conn_state", dict(lo._conn_state))
    monkeypatch.setattr(lo, "_conn_states", {**lo._conn_states, "main": lo._conn_state})
    monkeypatch.setattr(sync, "_progress", dict(sync._progress))
    monkeypatch.setattr(lo, "is_configured", lambda: True)
    monkeypatch.setattr(lx, "is_master_enabled", lambda: True)
    monkeypatch.setattr(sync, "_CALL_GAP_S", 0)

    async def stores():
        return [{"sid": 1, "name": "UK", "currency": "GBP"}, {"sid": 2, "name": "DE", "currency": "EUR"}]

    attempts = []

    async def fail(sid, day, cur):
        attempts.append((sid, day))
        lo._conn_state.update(ok=False, error="2001013", checked_at=time.time())
        raise lx.LingXingError("令牌接口错误 2001013")

    monkeypatch.setattr(sync, "_store_list", stores)
    monkeypatch.setattr(source, "fetch_store_day", fail)
    asyncio.run(sync.sync_once(trigger="test"))
    assert len(attempts) == 1     # 第一次就发现整个账号连不上，不再挨个撞
    assert "2001013" in sync._progress["last_error"]


# ── 聚合口径 ────────────────────────────────────────────────────────────────

def _seed():
    warehouse.save_stores([{"sid": 1, "name": "欧洲-UK", "country": "UK"}, {"sid": 2, "name": "欧洲-DE", "country": "DE"}])
    # 上一期（11-01~11-02）与本期（11-03~11-04）
    for day, a, b in (("2026-11-01", 100, 50), ("2026-11-02", 100, 50), ("2026-11-03", 300, 20), ("2026-11-04", 100, 20)):
        warehouse.replace_day(1, day, "CNY", [source.normalize_row(_doc_row(
            asin="B0AAAAAAAA", volume=a // 10, order_items=a // 10, amount=str(a), sessions_total=a,
            spend="10", ad_sales_amount="40", predict_gross_profit=str(a * 0.2), return_count=1,
            buy_box_percentage="100", avg_star="4.5"))])
        warehouse.replace_day(2, day, "CNY", [source.normalize_row(_doc_row(
            asin="B0BBBBBBBB", sid="2", volume=b // 10, order_items=b // 10, amount=str(b), sessions_total=b,
            spend="5", ad_sales_amount="0", predict_gross_profit=str(-b * 0.1), buy_box_percentage="50"))])


def test_ratios_are_sum_over_sum_not_average():
    _seed()
    t = q.totals("2026-11-03", "2026-11-04", None)
    assert t["amount"] == 440 and t["spend"] == 30
    assert t["tacos"] == pytest.approx(30 / 440, rel=1e-4)            # 不是每天 TACoS 的平均
    assert t["acos"] == pytest.approx(30 / 80, rel=1e-4)
    assert t["cvr"] == pytest.approx(t["order_items"] / t["sessions_total"], rel=1e-4)
    # Buybox 按 Sessions 加权：(1.0*400 + 0.5*40) / 440
    assert t["buy_box"] == pytest.approx((400 + 20) / 440, rel=1e-4)


def test_overview_compare_series_and_movers():
    _seed()
    ov = q.overview("2026-11-03", "2026-11-04", None)
    assert ov["prev"]["start"] == "2026-11-01" and ov["prev"]["totals"]["amount"] == 300
    assert [d["day"] for d in ov["series"]] == ["2026-11-03", "2026-11-04"]
    assert all(d["complete"] for d in ov["series"])
    up = ov["movers"]["up"][0]
    down = ov["movers"]["down"][0]
    assert up["asin"] == "B0AAAAAAAA" and up["amount_delta"] == 200
    assert down["asin"] == "B0BBBBBBBB" and down["amount_delta"] == -60
    stores = {s["store"]: s for s in ov["stores"]}
    assert stores["欧洲-UK"]["amount"] == 400 and stores["欧洲-DE"]["margin"] == pytest.approx(-0.1)


def test_incomplete_day_flagged():
    _seed()
    s = q.series("2026-11-04", "2026-11-05", None)
    assert s[0]["complete"] is True
    assert s[1]["complete"] is False and s[1]["amount"] is None   # 没同步到，不是真的 0


def test_table_sort_filters_and_points():
    _seed()
    t = q.table("asin", "2026-11-03", "2026-11-04", None, sort="acos", desc=True)
    assert t["rows"][0]["asin"] == "B0AAAAAAAA"            # DE 没有广告销售 → ACOS None 排最后
    assert t["rows"][-1]["acos"] is None
    assert t["rows"][0]["avg_star"] == 4.5                 # 时点指标取最后一天
    only_de = q.table("asin", "2026-11-03", "2026-11-04", [2])
    assert [r["asin"] for r in only_de["rows"]] == ["B0BBBBBBBB"]
    assert q.table("asin", "2026-11-03", "2026-11-04", None, q="AAAA")["total"] == 1
    assert q.table("asin", "2026-11-03", "2026-11-04", None, sort="1;drop table")["rows"]   # 非法排序列回落


def test_export_csv_has_bom_and_currency():
    _seed()
    text = q.export_csv("asin", "2026-11-03", "2026-11-04", None)
    assert text.startswith("﻿")
    header = text.splitlines()[0]
    assert "销售额（CNY）" in header and "ASIN" in header


def test_parse_range_defaults_and_swaps():
    s, e = q.parse_range("", "")
    assert s < e
    assert q.parse_range("2026-11-10", "2026-11-01") == ("2026-11-01", "2026-11-10")


def test_switching_currency_never_mixes_rows(monkeypatch):
    """换了折算币种、旧币种的天还没重拉完：只统计当前币种，没重拉的天标成未同步。"""
    _seed()
    before = q.totals("2026-11-04", "2026-11-04", [1])
    with pytest.raises(ValueError, match="币种"):
        warehouse.replace_day(1, "2026-11-04", "USD", [source.normalize_row(_doc_row(
            asin="B0AAAAAAAA", amount="14", order_items=1, sessions_total=10))])
    assert q.totals("2026-11-04", "2026-11-04", [1]) == before
    # 11-04 已按新币种 USD 重拉，11-03 还是 CNY
    warehouse.replace_day(1, "2026-11-04", "USD", [source.normalize_row(_doc_row(
        asin="B0AAAAAAAA", currency_code="USD", amount="14", order_items=1, sessions_total=10))])
    warehouse.replace_day(2, "2026-11-04", "USD", [])
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    t = q.totals("2026-11-03", "2026-11-04", None)
    assert t["amount"] == 14                                  # 不是 14 + 一堆人民币
    s = {d["day"]: d for d in q.series("2026-11-03", "2026-11-04", None)}
    assert s["2026-11-03"]["complete"] is False and s["2026-11-04"]["complete"] is True
    assert q.table("asin", "2026-11-03", "2026-11-04", None)["currency"] == "USD"


def test_movers_and_export_see_rows_beyond_page_cap(monkeypatch):
    """涨跌榜和导出用全量：超过 5000 行时，跌得最多的那批和尾部的行都不能丢。"""
    warehouse.save_stores([{"sid": 1, "name": "UK", "country": "UK"}])
    n = 5003
    cur = [source.normalize_row(_doc_row(asin=f"B0{i:08d}", amount=str(100 + i))) for i in range(n)]
    prev = [source.normalize_row(_doc_row(asin=f"B0{i:08d}", amount="100")) for i in range(n)]
    cur.append(source.normalize_row(_doc_row(asin="B0DROPDROP", amount="0")))
    prev.append(source.normalize_row(_doc_row(asin="B0DROPDROP", amount="900")))
    warehouse.replace_day(1, "2026-11-01", "CNY", prev)
    warehouse.replace_day(1, "2026-11-02", "CNY", cur)
    mv = q.movers("2026-11-02", "2026-11-02", None)
    assert mv["down"] and mv["down"][0]["asin"] == "B0DROPDROP"
    lines = q.export_csv("asin", "2026-11-02", "2026-11-02", None).splitlines()
    assert len(lines) == 1 + n + 1                             # 表头 + 全部行


# ── 毛利率变化拆解（bi/diagnose，Agent 工具 bi_margin_diagnosis）────────────

def test_margin_diagnosis_effects_add_up_and_match_hand_math(monkeypatch):
    from app.services.bi import diagnose
    monkeypatch.setattr(sync, "currency", lambda: "CNY")
    _seed()
    r = diagnose.margin_diagnosis("2026-11-03", "2026-11-04")
    # 手算：上期 A: 销售 200、毛利 40；B: 销售 100、毛利 -10 → 30/300 = 10%
    #       本期 A: 销售 400、毛利 80；B: 销售 40、毛利 -4  → 76/440 = 17.27%
    assert r["margin_prev"] == pytest.approx(10.0)
    assert r["margin"] == pytest.approx(76 / 440 * 100, abs=0.01)
    assert r["delta_pts"] == pytest.approx(76 / 440 * 100 - 10, abs=0.01)
    # 两个品自己的毛利率都没变（A 20%、B −10%）：单品效应为 0，全部是结构效应（卖得多的换成了高毛利的 A）
    assert r["rate_pts"] == pytest.approx(0, abs=0.001)
    assert r["rate_pts"] + r["mix_pts"] == pytest.approx(r["delta_pts"], abs=0.01)
    assert r["lifts"][0]["asin"] == "B0AAAAAAAA" and "占比" in r["lifts"][0]["why"]
    assert any(c["metric"].startswith("TACoS") for c in r["co_movements"])

def test_actual_union_and_missing_before(monkeypatch):
    from app.core.errors import ServiceError
    import io
    import csv
    monkeypatch.setattr(sync, "currency", lambda: "CNY")
    warehouse.save_stores([{"sid": 1, "country": "US"}])
    warehouse.replace_day(1, "2026-01-01", "CNY", [{"asin": "B01", "parent_asin": "P01", "amount": 959.73}])
    args = ("2026-01-02", "2026-01-02", [1])
    assert q.overview(*args)["totals"]["amount"] is None
    assert not q.overview(*args).get("movers")
    warehouse.replace_day(1, "2026-01-02", "CNY", [{"asin": "B02", "amount": 2000}])
    ov = q.overview(*args)
    assert ov["movers"]["down"][0]["amount_delta"] == -959.73
    for dim in ("asin", "store", "parent"):
        rows = q.table(dim, *args)["rows"]
        assert sum(r["amount_prev"] for r in rows) == ov["prev"]["totals"]["amount"]
        assert round(sum(r["amount_delta"] for r in rows), 2) == 1040.27
        exported = list(csv.DictReader(io.StringIO(q.export_csv(dim, *args))))
        assert sum(float(r["上期销售额（CNY）"]) for r in exported) == 959.73
    assert q.table("asin", *args, q="B01")["rows"][0]["previous_only"]
    for bad in ("2026-11-31", "2026-02-29", "bad"):
        with pytest.raises(ServiceError) as err:
            q.parse_range(bad, "2026-12-01")
        assert err.value.status_code == 422


def test_business_date_recheck_even_within_24_hours():
    from datetime import datetime
    from app.services.bi import business_time as b
    us = [{"country": "US"}]
    yesterday = datetime.fromisoformat("2026-12-24T18:32:00-08:00").timestamp()
    morning = datetime.fromisoformat("2026-12-25T08:00:00-08:00").timestamp()
    assert b.needs_refresh("2026-12-24", yesterday, us, morning)
    assert not b.needs_refresh("2026-12-24", morning, us, morning)
    assert b.quality("2026-12-24", yesterday, us, yesterday) == "provisional"


def test_more_than_20_pages_and_inconsistent_rows(monkeypatch):
    monkeypatch.setattr(source, "PAGE", 2)
    async def fake(route, params, **kwargs):
        off = params["offset"]
        return {"data": {"total": 41, "list": [_doc_row(sid="1", asin=f"B0{i:08d}")
                                                for i in range(off, min(off + 2, 41))]}}
    monkeypatch.setattr(lx, "call_openapi_read", fake)
    assert len(asyncio.run(source.fetch_store_day(1, "2026-01-01", "CNY"))) == 41
    for sample in ({}, {"list": [{"asin": "B1"}]}, {"list": [_doc_row(), _doc_row()]},
                   {"list": [_doc_row(sid="1"), _doc_row(sid="1")]}):
        async def bad(*args, **kwargs):
            return {"data": sample}
        monkeypatch.setattr(lx, "call_openapi_read", bad)
        with pytest.raises(ValueError):
            asyncio.run(source.fetch_store_day(1, "2026-01-01", "CNY"))


def test_store_roster_snapshot_preserves_inactive_history_and_filters_currency():
    warehouse.save_stores([{"sid": 11}, {"sid": 12}], snapshot=True)
    day = "2026-11-21"
    for sid in (11, 12):
        warehouse.replace_day(sid, day, "CNY", [{"asin": "TEST", "amount": sid}])
    warehouse.save_stores([{"sid":11}], snapshot=True)
    assert q.totals(day,day,None)["amount"] == 11
    assert warehouse.coverage("CNY")["rows"] == 1 and not warehouse.coverage("USD")["rows"]
    warehouse.save_stores([{"sid":11},{"sid":12}], snapshot=True)
    assert q.totals(day,day,None)["amount"] == 23
    warehouse.mark_error(12, day, "CNY", "delayed")
    assert q.overview(day,day,None)["quality"] == "stale"
    assert (12,day) in sync.plan([12],today=date(2026,11,29),days=14,now=time.time()+3600,cur="CNY")


def test_verified_empty_sellers_do_not_expose_removed_stores(monkeypatch):
    warehouse.save_stores([{"sid": 3, "name": "Fixture", "country": "US"}])
    day = "2026-10-01"
    warehouse.replace_day(3, day, "CNY", [{"asin": "B0DEMO0001", "amount": 15.3}])
    result = {"rows": [], "total": 0, "errors": ["offline"]}

    async def fetch(*args, **kwargs):
        return result

    monkeypatch.setattr(sync._data, "fetch_dataset", fetch)
    asyncio.run(sync._store_list())
    assert 3 in warehouse.stores()
    result.pop("errors")
    asyncio.run(sync._store_list())
    assert not warehouse.stores()
    assert not q.table("asin", day, day, None)["rows"]
    assert q.overview(day, day, None)["totals"]["amount"] is None
    warehouse.save_stores([{"sid": 3, "country": "US"}])
    assert q.totals(day, day, None)["amount"] == 15.3
