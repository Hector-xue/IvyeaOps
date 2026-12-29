"""Actual aggregate rows must not stand in for the number of archived input records."""
from contextlib import closing
from datetime import datetime
import sqlite3
from types import SimpleNamespace

import pytest

from app.services import token_archive, token_report, token_usage


@pytest.mark.parametrize("mode", ["archive", "live", "mixed"])
def test_usage_after_archive_backfill(tmp_path, monkeypatch, mode):
    stamp = datetime(2026, 10, 2, 13, tzinfo=token_usage._LOCAL_TZ).timestamp()
    monkeypatch.setattr(token_report, "time", SimpleNamespace(time=lambda: stamp))
    monkeypatch.setattr(token_archive, "DB_PATH", tmp_path / "archive.sqlite3")
    rows = [token_usage._rec(ts=stamp-i, model="sample", agent="Alpha", source=source,
                             inp=1, out=2, cache_read=3, cache_write=4, credits=0.5)
            for i, source in enumerate(["A", "A", "B"])]
    monkeypatch.setattr(token_archive, "iter_all_records", lambda since: (rows, []))
    for _ in range(2):
        assert token_archive.archive_run(7)["records"] == 3
    with closing(sqlite3.connect(token_archive.DB_PATH)) as db:
        assert db.execute("SELECT source,sessions FROM token_daily ORDER BY source").fetchall() == [("A", 2), ("B", 1)]
    live = {"archive": [], "live": rows, "mixed": rows[2:]}[mode]
    monkeypatch.setattr(token_usage, "iter_all_records", lambda since: (live, []))
    report = token_report.summary()
    assert report["totals"]["total_tokens"] == 30
    assert report["totals"]["sessions"] == 3
    for key in ("daily", "weekly", "monthly", "agents", "models", "today_agents"):
        assert len(report[key]) == 1
        assert report[key][0]["total_tokens"] == 30
        assert report[key][0]["sessions"] == 3
    items = [(r["sessions"], r["total_tokens"], r["credits"]) for r in report["coverage"]
             if r["status"] == "from-archive"]
    assert items == {"archive": [(2, 20, 1), (1, 10, 0.5)], "live": [], "mixed": [(2, 20, 1)]}[mode]
