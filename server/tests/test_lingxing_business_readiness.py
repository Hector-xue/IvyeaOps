"""领星资金和样本证据，均使用临时合成数据。"""
import asyncio
import csv
import io

import pytest

from app.core.config import settings
from app.services import ivyea_ops_tools as ops
from app.services.bi import query, sync, warehouse
from app.services.bots import patrol, roster, runner
from app.services.data_gateway import store_boards, store_fields


@pytest.fixture
def daily(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    warehouse.save_stores([{"sid": 1, "name": "甲", "country": "US"}, {"sid": 2, "name": "乙", "country": "JP"}])
    for sid in (1, 2):
        for n in (1, 2):
            warehouse.replace_day(sid, f"2025-01-0{n}", "USD", [
                {"asin": f"B00000000{i}", "amount": 10 * i, "volume": n + i, "gross_profit": sid,
                 "predict_gross_profit": -sid, "return_count": sid, "return_goods_count": n - 1}
                for i in (1, 2)
            ])
    return {"start": "2025-01-01", "end": "2025-01-02", "source": "api"}


def invoke(**args):
    return asyncio.run(ops.call_tool("bi_query", args, principal={"role": "admin", "id": "admin"}))


def test_return_refund_profit_csv_and_agent(daily):
    result = invoke(**daily)["result"]
    assert result["origin"] == "bi_asin_daily" and result["source"] == "api"
    totals = result["totals"]
    assert totals["volume"] == 24
    assert totals["refund_rate"] == 12 / 24 and totals["return_rate"] == 4 / 24
    assert totals["margin"] == -12 / 120 and totals["settled_margin"] == 12 / 120
    text = query.export_csv("store", daily["start"], daily["end"], None)
    rows = list(csv.DictReader(io.StringIO(text.lstrip("\ufeff"))))
    assert {r["站点"] for r in rows} == {"US", "JP"}
    assert {r["数据来源"] for r in rows} == {"api"}
    assert {float(r["退货量"]) for r in rows} == {2}
    assert {float(r["退货率"]) for r in rows} == {2 / 12}
    assert {float(r["结算毛利率"]) for r in rows} == {4 / 60, 8 / 60}
    assert {float(r["退款率"]) for r in rows} == {4 / 12, 8 / 12}
    assert query.derive({"return_goods_count": 1, "volume": 0})["return_rate"] is None
    assert query.derive({"return_goods_count": 0, "volume": 1})["return_rate"] == 0
    assert query.derive({"volume": 1})["return_rate"] is None


def test_tool_paging_and_invalid_scope(daily):
    first = invoke(**daily, view="store", limit=1)["result"]
    second = invoke(**daily, view="store", offset=1, limit=1)["result"]
    assert first["total"] == 2 and first["next_offset"] == 1 and second["next_offset"] is None
    assert first["detail_note"] and second["detail_note"]
    assert {first["rows"][0]["sid"], second["rows"][0]["sid"]} == {1, 2}
    for changes in ({"view": "wrong"}, {"view": "store", "sort": "unknown"}, {"view": "store", "offset": -1},
                    {"start": daily["end"], "end": daily["start"]}, {"start": "2021-01-01"}):
        rejected = invoke(**{**daily, **changes})
        assert not rejected["ok"] and rejected["status_code"] == 422


def test_result_size_limit_cannot_jump_over_store_query_rows(daily):
    day = daily["end"]
    warehouse.replace_day(1, day, "USD", [
        {"asin": f"B{i:09d}", "item_name": "例" * 100, "amount": 101 - i} for i in range(64)
    ])
    seen = []
    offset = 0
    while offset is not None:
        reply = invoke(start=day, end=day, sids="1", source="api", view="asin", limit=50, offset=offset)
        page = reply["result"]
        if offset == 0:
            assert reply["truncated"]["path"] == "rows" and len(page["rows"]) < 50
        seen.extend(r["asin"] for r in page["rows"])
        offset = page["next_offset"]
        assert offset is None or offset == len(seen)
    assert seen == [f"B{i:09d}" for i in range(64)]


def test_settlement_unassigned_expenses_and_missing_values():
    rows = [store_fields.normalize("settlement", {"店铺": "示例", "站点": "US", "币种": "USD",
             "MSKU": f"S{ix}", "广告费": -2, **r}) for ix, r in enumerate([
        {"ASIN": "B000000001", "销售额": 100, "毛利": 21, "退款量": 2, "退货量": 1, "收入退款额": -8},
        {"销售额": 0, "毛利": -10, "退款量": 0, "退货量": 0},
    ])]
    out = store_boards._profit({"rows": rows, "fetched": 1, "period": ["2025-01-01", "2025-01-02"]})
    store, = out["stores"]
    product, = out["rows"]
    assert store["profit"] == 11 and store["signed_ads_cost"] == -4
    assert store["unassigned"]["profit"] == -10 and store["unassigned"]["ads_cost"] == 2
    assert store["refunds"] == 2 and store["returns"] == 1 and store["refund"] is None
    assert product["profit"] == 21 and product["refund"] == -8
    assert product["ads_cost"] == 2 and product["signed_ads_cost"] == -2


@pytest.mark.parametrize("body", ['{}', '{"summary": "ok"}', '{"summary": "ok", "suggestions":"可操作"}',
                                    '{"summary": "", "suggestions":[]}', '{"summary":"ok","suggestions":[{}]}'])
def test_patrol_incomplete_output_is_not_a_clean_bill_of_health(body):
    assert patrol.parse(body) is None


@pytest.mark.parametrize("truncated", [True, False, None])
@pytest.mark.asyncio
async def test_clipped_store_result_is_not_a_patrol_input(tmp_path, monkeypatch, truncated):
    from app.core.security import ADMIN_ID
    from app.services import schedules
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    schedules.init_db()
    owner = {"id": ADMIN_ID, "role": "admin", "email": "ops@example.invalid"}
    monkeypatch.setattr(roster, "build", lambda: [{"kind": "agent", "id": "local", "primary": True, "ready": True}])
    monkeypatch.setattr(runner, "program_tools", lambda _: [{"name": "store_profit"}])

    async def report(*args, **kwargs):
        return {"ok": True, "result": {"source": "web", "quality": "complete",
                "detail_note": "仅返回本页" if truncated is None else "",
                "rows": [{"id": "incomplete"}] * (400 if truncated is False else 1)}, "truncated": truncated}

    monkeypatch.setattr(runner, "run_program", report)
    monkeypatch.setattr(runner, "generate", lambda *args: pytest.fail("partial report passed to model"))
    patrol.save_settings(owner, {"source": "web", "sensors": ["store_profit"]})
    result = await patrol.run_once(patrol.memory.owner_key(owner))
    assert result["error"] and not result["sensors"][0]["ok"] and not result["suggestions"]


def test_store_only_ad_fee_requires_matched_detail_and_unique_store():
    from app.core.errors import ServiceError
    from app.services.data_gateway.web_evidence import Settlement, SETTLEMENT
    day = "2025-01-02"
    raw = {"sid": 42, "storeName": "甲-US", "msku": None, "asin": "", "totalSalesQuantity": 0,
           "currencyCode": "USD", "totalSalesAmount": 0, "totalAdsCost": -12, "grossProfit": -12}
    visible = {"店铺": "甲-US", "MSKU": "--", "ASIN": "", "销量": "0", "销售额": "0",
               "广告费": "-12", "结算毛利润": "-12"}

    def checked(row, displayed, other=None):
        evidence = Settlement(None)
        records = [row] + ([other] if other else [])
        items = [dict(displayed)] + ([{**displayed, "MSKU": "B"}] if other else [])
        evidence.accept(SETTLEMENT, {"startDate": day, "endDate": day},
                        {"current": 1, "size": 10, "total": len(records), "records": records})
        evidence.bind(items, (day, day), 1, len(items), 10)
        return store_fields.normalize("settlement", items[0])

    assert store_fields.normalize("settlement", {**visible, "币种": "USD"}) is None
    fee = checked(raw, visible)
    assert fee["shop"] == "甲-US" and fee["currency"] == "USD" and "asin" not in fee
    product = {**fee, "asin": "B000000001", "sales": 100, "profit": 20}
    out = store_boards._profit({"rows": [product, fee], "fetched": 1, "period": [day, day]})
    assert out["stores"][0]["profit"] == 8 and out["rows"][0]["profit"] == 20
    assert out["stores"][0]["unassigned"]["profit"] == -12
    for change in ({"sid": None}, {"currencyCode": None}, {"isTotal": True}, {"msku": "汇总"},
                   {"totalSalesAmount": 0.001}, {"totalSalesQuantity": 1}, {"totalAdsCost": 0}):
        with pytest.raises(ServiceError):
            checked({**raw, **change}, visible)
    with pytest.raises(ServiceError):
        checked(raw, visible, {**raw, "msku": "B", "sid": 43})
    with pytest.raises(ServiceError):
        checked({**raw, "msku": "小计"}, {**visible, "MSKU": "小计"})
