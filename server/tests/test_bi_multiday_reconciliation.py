"""跨页换日对账，从原始合成行直接复算，不使用业务派生函数。"""
import asyncio
import csv
from decimal import Decimal
import io
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def test_independent_multiday_reconciliation(monkeypatch, tmp_path):
    from app.core import security
    from app.core.config import settings
    from app.main import app
    from app.services import lingxing_service, ivyea_ops_tools
    from app.services.bi import source, sync, warehouse

    days = ["2025-03-08", "2025-03-09"]
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    warehouse.save_stores([{"sid": sid, "name": str(sid), "country": "US"} for sid in (1, 2)])
    pages = []
    total = 1003
    raw = {}

    async def read(route, params, **kwargs):
        sid, day = int(params["sid"]), params["start_date"]
        assert params["end_date"] == day and params["currency_code"] == "USD"
        offset = params["offset"]
        pages.append([sid, day, offset])
        return {"code": 0, "data": {"total": total, "list": raw[sid, day][offset:offset+params["length"]]}}

    monkeypatch.setattr(lingxing_service, "call_openapi_read", read)
    for sid in (1, 2):
        for d, day in enumerate(days):
            raw[sid, day] = [{
                "asins": [{"asin": f"B{n:09d}", "sid": str(sid)}], "currency_code": "USD",
                "amount": str(Decimal((n + 1) * sid + d) / 100), "spend": "0.04" if d else "0.02",
                "ad_sales_amount": "0.20", "gross_profit": "-0.01" if d else "0.03",
                "predict_gross_profit": "0.01", "volume": 2 + d, "order_items": 1,
                "afn_fulfillable_quantity": 7 if d else 103,
                "sessions_total": 10 + d, "clicks": 4, "impressions": 30,
                "buy_box_percentage": "50" if not d else "80", "return_count": d,
                "return_goods_count": 0, "page_views_total": 40, "ad_order_quantity": 1,
            } for n in range(total)]
            rows = asyncio.run(source.fetch_store_day(sid, day, "USD"))
            assert [p[-1] for p in pages[-2:]] == [0, 1000]
            for _ in range(2):
                warehouse.replace_day(sid, day, "USD", rows)
    # 失败发生在事务内旧数据已删、新日第一行已写之后。
    with pytest.raises(ValueError):
        warehouse.replace_day(2, days[-1], "USD", [rows[0], dict(rows[1], currency="CNY")])
    with warehouse.connect() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        saved = db.execute("SELECT sid,day,asin,amount,spend FROM bi_asin_daily ORDER BY sid,day,asin").fetchall()
    assert [(r[0], r[1], r[2], Decimal(str(r[3])), Decimal(str(r[4]))) for r in saved] == [
        (s, t, row["asins"][0]["asin"], Decimal(row["amount"]), Decimal(row["spend"]))
        for (s, t), items in raw.items() for row in items]
    params = {"start": days[0], "end": days[-1], "sids": "1", "compare": False}
    amounts = {f"B{n:09d}": sum(Decimal(raw[1, t][n]["amount"]) for t in days) for n in range(total)}
    money = sum(amounts.values())
    expected = {"amount": float(money), "volume": 5*total, "order_items": 2*total, "spend": .06*total,
                    "gross_profit": .02*total, "acos": .06/.40, "roas": .40/.06, "ctr": 8/60, "cvr": 2/21, "cpc": .06/8,
                    "buy_box": (.5*10+.8*11)/21, "tacos": float(Decimal(".06")*total/money), "refund_rate": 1/5}
    with TestClient(app) as client:
        client.cookies.set(settings.session_cookie_name, security.issue_session("admin", "admin"))
        def get(name, **args):
            res = client.get("/api/bi/" + name, params={**params, **args})
            assert res.status_code == 200, res.text[:150]
            return res

        overview = get("overview").json()
        details = []
        for offset in range(0, total, 113):
            details.extend(get("table", limit=113, offset=offset).json()["rows"])
        export = get("export").content
        csv_rows = list(csv.DictReader(io.StringIO(export.decode("utf-8-sig"))))
    order = sorted(amounts, key=amounts.get, reverse=True)
    assert [r["asin"] for r in details] == [r["ASIN"] for r in csv_rows] == order
    for r, flat in zip(details, csv_rows):
        assert Decimal(flat["销售额（USD）"]) == amounts[r["asin"]]
        assert flat["库存日期"] == days[-1] and r["afn_fulfillable_quantity"] == 7
    reply = asyncio.run(ivyea_ops_tools.call_tool("bi_query", {
        "start": days[0], "end": days[1], "sids": "1", "source": "api"
    }, principal={"role": "admin", "id": "admin"}))
    assert reply["ok"], reply.get("error")
    for data in [overview["totals"], reply["result"]["totals"]]:
        for k, val in expected.items():
            assert data[k] == pytest.approx(val, abs=0.00000051), (k, data[k], val)
    if dest := os.getenv("P5_LEDGER"):
        path = Path(dest)
        (path/"bi.csv").write_bytes(export)
        (path/"reconcile.json").write_text(json.dumps({"pages": pages, "db": len(saved), "csv": len(csv_rows),
            "expected": expected, "api": overview["totals"], "tool": reply["result"]["totals"]}, ensure_ascii=False))
