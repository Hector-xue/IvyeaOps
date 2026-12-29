"""稀疏日表的计算次数与数值语义。只使用独立的合成数据。"""
from contextlib import closing
import sqlite3

import pytest

from app.core.config import settings
from app.routers import bi
from app.services.bi import fx, precision, query, sync, warehouse

OLD, DAY = "2024-02-29", "2024-03-01"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    warehouse.save_stores([{"sid": sid, "country": "US", "name": str(sid)} for sid in (1, 2)])


def test_only_report_zero_totals_when_api_has_matching_records():
    assert "source_warning" not in query.overview(DAY, DAY, [1], compare=False)
    warehouse.replace_day(1, DAY, "USD", [{"asin": "B000000001", "amount": 0, "volume": 0}])
    assert "领星 API" in query.overview(DAY, DAY, [1], compare=False)["source_warning"]
    warehouse.replace_day(1, DAY, "USD", [{"asin": "B000000001", "amount": 0, "volume": 1}])
    assert "source_warning" not in query.overview(DAY, DAY, [1], compare=False)


def test_zero_rows_do_not_call_decimal_per_field(monkeypatch):
    # 不以机器运行时间作断言。每个原始行只需验证一次报价。
    calls = {"sum": 0, "fx": 0}
    step = precision._MoneySum.step

    def counted(self, number):
        calls["sum"] += 1
        step(self, number)

    monkeypatch.setattr(precision._MoneySum, "step", counted)
    with closing(sqlite3.connect(":memory:")) as conn, fx.display("USD") as display:
        def convert(day, currency, amount):
            calls["fx"] += 1
            return display.convert(day, currency, amount)

        precision.register(conn)
        conn.create_function("fx_amount", 3, convert, deterministic=True)
        conn.row_factory = sqlite3.Row
        fields = ", ".join(f"0 AS {key}" for key in warehouse.SUM_METRICS)
        sql = f"""WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<41278),
                  raw AS (SELECT '{DAY}' AS day, 'USD' AS currency, NULL AS buy_box_percentage, {fields} FROM n)
                  SELECT {query._sums()} FROM raw"""
        row = conn.execute(sql).fetchone()
        assert row["matched_rows"] == 41278
        assert all(row[k] == 0 for k in warehouse.SUM_METRICS)
        if sqlite3.sqlite_version_info >= (3, 30, 0):
            assert calls["sum"] == 0 and calls["fx"] <= 41278
        empty = conn.execute(sql + " WHERE 0").fetchone()
        assert empty["matched_rows"] == 0 and all(empty[k] is None for k in warehouse.SUM_METRICS)


def test_zero_requires_quotes_and_all_fields(monkeypatch):
    rows = [{"asin": f"B{i:09}", "amount": value, "volume": 1, "spend": 0 if i else None}
            for i, value in enumerate((0, 1e10, 1e-6, -1e10))]
    warehouse.replace_day(1, OLD, "USD", rows[:1])
    warehouse.replace_day(1, DAY, "USD", rows)
    monkeypatch.setattr(fx, "cache", lambda: {"rates": {DAY: {"USD": "2", "EUR": "1"}}})
    result = bi.overview(OLD, DAY, sids="1", currency="EUR", compare=False)
    assert result["fx"]["missing"] == 1
    assert result["totals"]["amount"] is None and result["totals"]["volume"] == 5
    assert result["series"][0]["amount"] is None
    assert result["series"][1]["amount"] == 5e-7 and result["series"][1]["spend"] is None
    assert bi.overview(OLD, DAY, sids="1", report_currency="USD")["totals"]["amount"] == 1e-6


def test_comparison_reuses_periods_and_checks_rows_not_net(monkeypatch):
    periods, dimensions = [], []
    series, details = query._series, query._table_rows

    def days(start, end, *args):
        periods.append((start, end))
        return series(start, end, *args)

    def groups(dim, *args, **kwargs):
        dimensions.append(dim)
        return details(dim, *args, **kwargs)

    monkeypatch.setattr(query, "_series", days)
    monkeypatch.setattr(query, "_table_rows", groups)
    for day in (OLD, DAY):
        warehouse.replace_day(1, day, "USD", [{"asin": "B000000001", "amount": 0}])
        warehouse.replace_day(2, day, "USD", [{"asin": "B000000003", "amount": 50}])
    zero = bi.overview(DAY, DAY, sids="1")
    assert zero["movers"] == {"up": [], "down": []}
    assert periods == [(DAY, DAY), (OLD, OLD)] and dimensions == ["store"]
    warehouse.replace_day(1, DAY, "USD", [{"asin": "B000000001", "amount": 3},
                                         {"asin": "B000000002", "amount": -3}])
    result = bi.overview(DAY, DAY, sids="1")
    assert result["totals"]["amount"] == 0
    assert result["movers"]["up"][0]["amount_delta"] == 3
    assert result["movers"]["down"][0]["amount_delta"] == -3


def test_multicurrency_status_counts_only_active_stores_once(monkeypatch):
    for day, code in ((OLD, "USD"), (DAY, "CNY")):
        for sid in (1, 2):
            warehouse.replace_day(sid, day, code, [{"asin": "B000000001", "amount": 0}])
    warehouse.save_stores([{"sid": 1, "country": "US", "name": "1"}], snapshot=True)
    calls = []
    coverage = warehouse.coverage

    def counted(cur=""):
        calls.append(cur)
        return coverage(cur)

    monkeypatch.setattr(warehouse, "coverage", counted)
    status = sync.status()
    assert status["coverage"]["rows"] == 2 and calls == [""]
    assert status["currency"] == "USD" and set(status["currencies"]) == {"USD", "CNY"}
