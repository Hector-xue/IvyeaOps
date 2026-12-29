"""来源隔离、缺数状态、后台补齐与健康中心。"""
import pytest


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return tmp_path


def test_health_only_reads_local_state(isolated):
    from app.services import data_health
    from app.services.data_gateway import store_scope
    a, b = {"id": 101}, {"id": 102}
    store_scope.select(a, "web")
    store_scope.select(b, "api")
    result = data_health.overview(a)
    assert result["preferred"] == "web"
    assert store_scope.preferred(b) == "api"
    assert "web" not in result["datasets"]
    api = result["datasets"]["api"]
    assert api["check"] == "待补齐"
    assert "running" in api["progress"]
    assert len(api["missing"]) == 7
    assert not result["resources"]["missing"]
    assert result["space"]["free"] > 0
    assert "session" not in str(result["channels"])


def test_web_health_uses_only_current_grant(isolated, monkeypatch):
    from app.services import data_health, warehouse
    from app.services.data_gateway import member, routing, state, performance
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    with state.db(True) as c:
        c.execute("INSERT INTO permissions VALUES(?,?,?,?,?,?,?,?,?)",
                  (routing.LX, True, member.BUILTIN, None, "", 1, "qa", "sample", 0))
    def snapshot(rev, currency):
        assert rev == "sample"
        return {"2026-01-01": ([{"shop": "Example", "country": "US", "asin": "ITEM1", "amount": 50}], 1768000000)}
    monkeypatch.setattr(performance, "snapshot", snapshot)
    result = data_health.overview({"id": 101})
    assert result["datasets"]["web"]["rows"] == 1
    assert result["datasets"]["web"]["stores"][0]["site"] == "US"
    assert result["preferred"] == "web"
    item = next(c for c in result["channels"] if c["name"] == member.ALL[routing.LX])
    assert item["grant_state"] == "missing" and item["ready"] is False


def test_saved_web_grant_is_not_a_supplier_health_check(isolated):
    from app.services import data_health
    from app.services.data_gateway import member
    member.connect_browser(member.SPRITE, "synthetic-private-record", actor="admin", cap=None,
                           on_demand=False, previous="")
    channels = data_health.overview({"id": 101})["channels"]
    item = next(c for c in channels if c["name"] == member.ALL[member.SPRITE])
    assert item["grant_state"] == "saved" and item["ready"] is None
    assert "synthetic-private-record" not in str(channels) and "enc:v1:" not in str(channels)


def test_daily_reconciliation_detects_detail_loss(isolated, monkeypatch):
    from app.services import data_health
    from app.services.bi import query, warehouse, sync, business_time
    from datetime import timedelta, date
    monkeypatch.setattr(sync, "currency", lambda: "CNY")
    warehouse.save_stores([{"sid": 301, "name": "Demo", "country": "US", "currency": "USD"}])
    for d in range(1, 15):
        day = (date(2026, 1, 15) - timedelta(days=d)).isoformat()
        warehouse.replace_day(301, day, "CNY", [{"asin": "A" if d <= 7 else "B", "amount": 20}])
    args = ("api", "", "2026-01-08", "2026-01-14")
    assert data_health.reconcile(*args)["check"] == "一致"
    real = query._table_rows
    def omit(dim, *a, **kw):
        return [r for r in real(dim, *a, **kw) if dim != "parent" or not r.get("previous_only")]
    monkeypatch.setattr(query, "_table_rows", omit)
    assert data_health.reconcile(*args)["check"] == "存在差异"
    monkeypatch.setattr(business_time, "today", lambda *args, **kw: date(2026, 1, 15))
    assert data_health.daily_reconciliation()["api"]["check"] == "存在差异"


def test_oversized_tool_preserves_numeric_totals_and_basis(isolated, monkeypatch):
    from app.services import ivyea_ops_tools as ops
    from app.services.data_gateway import store_scope
    principal = {"role": "admin", "id": 33}
    store_scope.select(principal, "web")

    def report(args):
        rows = [{"day": i, "amount": i + 1.2} for i in range(600)]
        return {"source": args["source"], "quality": "complete", "currency": "CNY",
                "totals": {"amount": 123.4}, "series": rows, "missing_dates": [],
                "prev": {"start": "2026-01-01", "end": "2026-01-07",
                         "totals": {"amount": 80}, "series": rows}}
    monkeypatch.setattr(store_scope, "bi", report)
    import asyncio
    reply = asyncio.run(ops._execute("bi_query", {}, principal))
    data = reply["result"]
    assert reply["truncated"] and data["detail_note"]
    assert data["quality"] == "complete" and data["source"] == "web"
    assert data["totals"]["amount"] == 123.4 and data["prev"]["totals"]["amount"] == 80
    assert "preview" not in data and data["currency"] == "CNY"
