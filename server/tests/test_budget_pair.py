"""One usage scan per budget read. Synthetic clock uses the token report's month boundary."""
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from app.services import budget, token_report


@pytest.fixture
def clock(monkeypatch):
    stamp = datetime(2026, 11, 30, 16, 1, tzinfo=timezone.utc).timestamp()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(stamp, tz or timezone.utc)

    monkeypatch.setattr(budget, "datetime", Clock)
    monkeypatch.setattr(budget, "time", Mock(time=lambda: stamp))
    monkeypatch.setattr(budget, "_refresh_async", Mock())
    monkeypatch.setattr(budget, "limit_usd", lambda: 10)
    monkeypatch.setattr(budget, "_cache", {"at": 0, "value": None})
    return stamp


def test_amount_and_tokens_from_same_scan(monkeypatch):
    monkeypatch.setattr(budget, "limit_usd", lambda: 15)
    reports = Mock(side_effect=[
        {"monthly": [{"month": budget._month_key(), "cost_usd": cost, "total_tokens": n}]}
        for cost, n in [(12, 101), (18, 202)]
    ])
    monkeypatch.setattr(token_report, "summary", reports)
    result = budget.status()
    assert (result["spend_usd"], result["total_tokens"], result["level"]) == (12, 101, "warn")
    assert reports.call_count == 1
    result = budget.status()
    assert (result["spend_usd"], result["total_tokens"], result["level"]) == (18, 202, "exceeded")
    assert reports.call_count == 2


def test_month_matches_token_report_at_local_midnight(monkeypatch, clock):
    monkeypatch.setattr(token_report, "summary", lambda: {"monthly": [
        {"month": "2026-12", "cost_usd": 0, "total_tokens": 10},
        {"month": "2026-11", "cost_usd": 11, "total_tokens": 200},
    ]})
    row = budget.status()
    assert row["month"] == "2026-12" and row["known"] and row["total_tokens"] == 10
    assert not row["exceeded"] and row["spend_usd"] == 0


def test_cold_month_does_not_pause_for_old_month(clock):
    budget._cache.update(at=clock-90, value={"cost_usd": 12, "total_tokens": 101})
    result = budget.status(cached=True)
    assert not result["known"] and not result["exceeded"]
    assert not budget.auto_tasks_paused() and budget.month_tokens(cached=True) is None
    assert budget.cache_age_seconds() is None


def test_cached_tokens_and_age_are_not_from_a_late_refresh(monkeypatch, clock):
    budget._cache.update(at=clock-360, value={"cost_usd": 5, "total_tokens": 101})
    # Stale data is allowed only within the same report month.
    monkeypatch.setattr(budget, "time", Mock(time=lambda: clock+3600))
    budget._cache["at"] = clock+3240
    monkeypatch.setattr(budget, "_refresh_async", lambda: budget._cache.update(
        at=clock+3600, value={"cost_usd": 12, "total_tokens": 202}))
    row = budget.status(cached=True)
    assert row["known"] and (row["spend_usd"], row["total_tokens"], row["age_seconds"]) == (5, 101, 360)
    assert budget.status(cached=True)["total_tokens"] == 202


@pytest.mark.parametrize("data", [None, {}, {"monthly": [{"month": "2026-12", "total_tokens": 5}]}])
def test_read_error_not_measured_zero(monkeypatch, clock, data):
    monkeypatch.setattr(token_report, "summary", Mock(return_value=data, side_effect=OSError if data is None else None))
    st = budget.status()
    assert st["known"] is False and st["level"] == "ok"
    monkeypatch.setattr(token_report, "summary", lambda: {"monthly": []})
    st = budget.status()
    assert st["known"] and st["spend_usd"] == st["total_tokens"] == 0
