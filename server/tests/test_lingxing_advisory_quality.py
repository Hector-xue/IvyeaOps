"""Weekly ad recommendations require a complete window and verified monetary inputs."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.services import lingxing_ai, lingxing_automation as auto, lingxing_data, lingxing_service as gw


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    gw.init_db()
    cfg = {"lingxing_auto_stores": "41", "lingxing_auto_report_days": 2, "lingxing_auto_max_campaigns": 40}
    monkeypatch.setattr(auto._hs, "get", lambda key, *args, **kwargs: cfg.get(key))
    monkeypatch.setattr(gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(lingxing_ai, "send_alert", AsyncMock())
    model = AsyncMock(return_value='{"summary":"QA","proposals":[]}')
    monkeypatch.setattr(lingxing_ai, "_review_generate", model)
    return cfg, model


def execute(monkeypatch, fetch):
    async def check():
        monkeypatch.setattr(auto, "_run_lock", asyncio.Lock())
        monkeypatch.setattr(lingxing_data, "fetch_dataset", fetch)
        run = await auto.run_once()
        return auto.get_run(run["id"])

    return asyncio.run(check())


def budget(cid, sid=41):
    return {"sid": sid, "campaign_id": str(cid), "currency": "EUR", "name": "Desk lamp",
            "daily_budget": "25.50", "state": "enabled"}


def report(cid, date, sid=41):
    return {"sid": sid, "campaign_id": str(cid), "currency": "EUR", "report_date": date,
            "cost": 2, "sales": 20, "clicks": 10, "impressions": 100, "orders": 1}


@pytest.mark.parametrize("fault", [
    "missed_day", "missed_store", "other_store", "other_day", "mixed", "no_currency", "budget_currency",
    "budget_missing_currency", "missing_budget", "partial", "stale", "short_page", "duplicate",
    "bad_cost", "bad_count", "bad_impressions", "unknown_campaign", "mixed_stores",
])
def test_incomplete_advice_cannot_reach_model(monkeypatch, setup, fault):
    cfg, model = setup
    if fault in ("missed_store", "mixed_stores"):
        cfg["lingxing_auto_stores"] = "41,42"
    days = []

    async def fetch(ds, params, **kw):
        sid = params["sid"]
        if sid == 42 and fault == "missed_store":
            raise gw.LingXingError("synthetic store unavailable")
        if ds == "sp_campaigns":
            b = budget(91, sid)
            if fault == "budget_missing_currency":
                b.pop("currency")
            if fault == "budget_currency" or sid == 42:
                b["currency"] = "USD"
            if fault == "missing_budget":
                b.pop("daily_budget")
            return {"rows": [b], "total": 1}
        assert ds == "sp_campaign_report"
        days.append(params["report_date"])
        r = report(91, days[-1], sid)
        if sid == 42:
            r["currency"] = "USD"
        page = {"rows": [r], "total": 1}
        if len(days) == 2:
            if fault == "missed_day":
                raise gw.LingXingError("synthetic day unavailable")
            if fault in ("partial", "stale"):
                page[fault] = True
            if fault in ("duplicate", "short_page"):
                page["total"] = 2
            if fault == "duplicate":
                page["rows"].append(dict(r))
            if fault == "no_currency":
                r.pop("currency")
            r.update({"other_store": {"sid": 42}, "other_day": {"report_date": days[0]},
                      "mixed": {"currency": "USD"}, "bad_cost": {"cost": None},
                      "bad_count": {"orders": "1.1"}, "bad_impressions": {"impressions": None},
                      "unknown_campaign": {"campaign_id": "92"}}.get(fault, {}))
        return page

    run = execute(monkeypatch, fetch)
    model.assert_not_called()
    assert run["status"] == "failed" and run["finished_at"] and run["error"]
    assert not run.get("proposals")
    if fault == "missed_day":
        assert "synthetic day unavailable" in run["error"]


def test_all_pages_contribute_before_spend_ranking(monkeypatch, setup):
    cfg, model = setup
    cfg["lingxing_auto_max_campaigns"] = 1
    days, offsets = [], {}

    async def fetch(ds, params, **kw):
        day, start, limit = params.get("report_date"), params.get("offset", 0), params["length"]
        offsets.setdefault(day, []).append(start)
        if day and day not in days:
            days.append(day)
        rows = []
        for i in range(start + 1, min(start + limit, 301) + 1):
            if ds == "sp_campaigns":
                rows.append(budget(i))
            else:
                row = report(i, day)
                if i == 301 and len(days) == 2:
                    row.update(cost="8.00", sales="20", orders=3, clicks=30, impressions=300)
                rows.append(row)
        return {"rows": rows, "total": 301}

    run = execute(monkeypatch, fetch)
    assert run["status"] == "done" and run["finished_at"]
    assert len(days) == 2 and all(len(offsets[d]) >= 2 for d in [None, *days])
    row, = run["metrics"]
    expected = {"sid": 41, "campaign_id": "301", "spend": 10, "sales": 40, "currency": "EUR", "clicks": 40,
                "orders": 4, "impressions": 400, "cvr": .1, "ctr": .1, "acos": .25, "roas": 4, "daily_budget": 25.5}
    assert all(row[k] == v for k, v in expected.items())
    model.assert_awaited_once()
    assert json.dumps(run["metrics"], ensure_ascii=False, indent=1) in model.await_args.args[1]


@pytest.mark.parametrize("empty", [True, False])
def test_valid_empty_or_explicit_zero_is_not_bad_data(monkeypatch, setup, empty):
    _, model = setup

    async def fetch(ds, params, **kw):
        if empty:
            return {"rows": [], "total": 0}
        if ds == "sp_campaigns":
            return {"rows": [budget(91)], "total": 1}
        row = report(91, params["report_date"])
        row.update(cost=0, sales=0, clicks=0, orders=0, impressions=0)
        return {"rows": [row], "total": 1}

    run = execute(monkeypatch, fetch)
    assert run["status"] == "done" and run["finished_at"]
    if empty:
        assert run["metrics"] == []
        model.assert_not_called()
    else:
        row, = run["metrics"]
        assert row["spend"] == row["sales"] == row["orders"] == 0
        assert all(row[key] is None for key in ("ctr", "cvr", "acos", "roas"))
        model.assert_awaited_once()
