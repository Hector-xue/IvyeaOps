"""两期商品经营数据必须能从同范围的合成原始值复算。"""
import asyncio
import csv
from io import StringIO

import pytest

from app.core.config import settings
from app.services import ivyea_ops_tools as ops
from app.services.bi import query, sync, warehouse


@pytest.fixture
def periods(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    warehouse.save_stores([{"sid": sid, "name": str(sid), "country": "US"} for sid in (1, 2)])
    for n in range(1, 5):
        day = f"2025-03-{n:02}"
        row = {"asin": "B00000001A", "parent_asin": "P9" if n < 4 else "P1",
                   "item_name": "Z" if n < 4 else "A", "image": "old" if n < 4 else "new",
                   "amount": 10*n, "volume": n, "order_items": 1, "sessions_total": 10,
                   "clicks": 2*n, "impressions": 100, "spend": n, "ad_order_quantity": 1,
                   "predict_gross_profit": 5-n, "return_count": int(n == 4), "return_goods_count": 0}
        for _ in range(2):
            warehouse.replace_day(1, day, "USD", [row])
    return ("asin", "2025-03-03", "2025-03-04", [1])


def test_different_parents_do_not_acquire_a_false_period_parent(periods):
    r, = query.table(*periods)["rows"]
    assert not r["parent_asin"] and r["parent_changed"]
    assert r["item_name"] == "A" and r["image"] == "new"
    r, = query.table(*periods, q="P1")["rows"]
    assert r["parent_asin"] == "P1" and not r["parent_changed"]
    store, = query.table("store", *periods[1:])["rows"]
    assert not store.get("parent_asin") and not store.get("item_name")


@pytest.mark.parametrize("dimension", ["asin", "parent"])
def test_previous_only_group_uses_one_latest_identity_but_no_previous_stock(periods, dimension):
    # 分列取最大值会把首日标题 Z 和次日图片 z 拼成不存在的商品。
    for day, title, image in (("01", "Z", "a"), ("02", "A", "z")):
        warehouse.replace_day(1, f"2025-03-{day}", "USD", [
            {"asin": "B00000002A", "parent_asin": "P2", "item_name": title, "image": image,
             "amount": 11, "volume": 1, "afn_fulfillable_quantity": 15, "avg_star": 4.5}
        ])
    rows = query.table(dimension, *periods[1:])["rows"]
    row, = [r for r in rows if r.get("previous_only")]
    assert (row["item_name"], row["image"], row["parent_asin"]) == ("A", "z", "P2")
    assert row["amount_prev"] == 22 and row["volume_prev"] == 2
    assert row["afn_fulfillable_quantity"] is None and row["avg_star"] is None
    assert not row.get("point_day")


def test_export_distinguishes_ad_click_conversion_from_sessions(periods):
    row, = csv.DictReader(StringIO(query.export_csv(*periods).lstrip("\ufeff")))
    assert float(row["转化率"]) == .1 and float(row["广告转化率"]) == 2/14
    assert float(row["广告订单"]) == 2 and float(row["点击量"]) == 14
    assert float(row["CTR"]) == 14/200 and float(row["CPC（USD）"]) == .5
    assert row["父ASIN"] == "" and row["父体归属"] == "期间不一致"
    assert float(row["上期销量"]) == 3 and float(row["上期订单毛利（USD）"]) == 7
    assert row["上期结算毛利（USD）"] == ""


def test_agent_can_distinguish_growth_from_declining_profit_without_a_second_scope(periods):
    view, start, end, _ = periods
    def ask(ids):
        result = asyncio.run(ops.call_tool("bi_query", {"source": "api", "sids": ids, "view": view,
                              "start": start, "end": end}, principal={"role": "admin", "id": "admin"}))
        assert result["ok"]
        return result["result"]
    out = ask("1")
    row, = out["rows"]
    assert (row["volume_prev"], row["volume"]) == (3, 7)
    assert (row["predict_gross_profit_prev"], row["predict_gross_profit"]) == (7, 3)
    assert row["gross_profit_prev"] is None and row["refund_rate_prev"] == 0
    assert row["refund_rate"] == 1/7 and row["ad_cvr"] == 2/14
    assert row["cvr"] == .1
    assert "ad_cvr" in out["basis"]
    missing = ask("1,2")
    assert missing["quality"] != "complete"
    assert "volume_prev" not in missing["rows"][0]
    assert "volume_up_profit_down" not in missing["rows"][0]


@pytest.mark.parametrize("clicks,orders,expected", [(0, 1, None), (None, 1, None), (1, None, None), (5, 0, 0)])
def test_ad_cvr_preserves_missing_zero_and_invalid_denominators(clicks, orders, expected):
    assert query.derive({"clicks": clicks, "ad_order_quantity": orders})["ad_cvr"] == expected


@pytest.mark.parametrize("extra", [
    {"sid": 1}, {"asin": "B00000001A"}, {"start_date": "2025-03-04"},
    {"q": []}, {"source": False}, {"end": []},
])
def test_agent_rejects_unknown_or_malformed_filters_before_widening_scope(periods, extra):
    # 未识别的选择条件不能被静默忽略。旧实现会把 sid 当成未指定店铺。
    args = {"source": "api", "view": "asin", "start": periods[1], "end": periods[2], **extra}
    reply = asyncio.run(ops.call_tool("bi_query", args, principal={"role": "admin", "id": "admin"}))
    assert not reply["ok"] and reply["status_code"] == 422 and "result" not in reply
    assert "sids" in reply["detail"] and "未" in reply["detail"]


@pytest.mark.parametrize("profit,expected", [(25, False), (20, False), (15, True), (None, None)])
def test_volume_and_profit_signal_uses_amount_not_margin(periods, profit, expected):
    # 单价上升，毛利率均下降，只有绝对毛利下降且销量上升的那一组符合。
    for n in range(1, 5):
        current = n > 2
        warehouse.replace_day(1, f"2025-03-{n:02}", "USD", [
            {"asin": "B00000001A", "volume": 2 if current else 1, "amount": 300 if current else 100,
             "predict_gross_profit": profit if current else 20}])
    principal = {"role": "admin", "id": "admin"}
    args = {"source": "api", "sids": "1", "start": periods[1], "end": periods[2]}
    response = asyncio.run(ops.call_tool("bi_query", {**args, "view": "asin"}, principal=principal))
    assert response["ok"]
    data = response["result"]
    assert data["sids"] == [1] and (data["prev_start"], data["prev_end"]) == ("2025-03-01", "2025-03-02")
    row, = data["rows"]
    assert row["volume_up_profit_down"] is expected
    assert row["volume_delta"] == 2
    assert row["predict_gross_profit_delta"] == (None if profit is None else 2 * (profit - 20))
    if profit is not None:
        analysis = asyncio.run(ops.call_tool("bi_margin_diagnosis", args, principal=principal))["result"]
        drag, = analysis["drags"]
        assert drag["margin"] < drag["margin_prev"]
        assert (drag["profit"], drag["profit_prev"]) == (2 * profit, 40)


def test_large_overview_retains_only_verified_top_contributors(periods):
    for i in range(1, 15):
        warehouse.replace_day(1, f"2025-03-{i:02}", "USD", [
            {"asin": f"B{n:09d}", "amount": n * (2 if i < 8 else 1), "volume": 10}
            for n in range(1, 13)])
    args = {"source": "api", "sids": "1", "start": "2025-03-08", "end": "2025-03-14"}
    result = asyncio.run(ops.call_tool("bi_query", args, principal={"role": "admin", "id": "admin"}))
    assert result["ok"] and result["truncated"]
    out = result["result"]
    assert out["prev"]["totals"]["amount"] == 1092 and out["totals"]["amount"] == 546
    assert out["movers"]["up"] == [] and "五项" in out["detail_note"]
    assert [r["amount_delta"] for r in out["movers"]["down"]] == [-84, -77, -70, -63, -56]
    assert "series" not in out
