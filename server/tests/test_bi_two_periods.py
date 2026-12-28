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


@pytest.mark.parametrize("clicks,orders,expected", [(0, 1, None), (None, 1, None), (1, None, None), (5, 0, 0)])
def test_ad_cvr_preserves_missing_zero_and_invalid_denominators(clicks, orders, expected):
    assert query.derive({"clicks": clicks, "ad_order_quantity": orders})["ad_cvr"] == expected
