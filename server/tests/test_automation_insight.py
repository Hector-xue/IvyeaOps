"""自动化「往深里看」的纯计算：走势、运行健康、问题台账、接下来谁跑、全板块待处理（ADR-0077）。"""
from __future__ import annotations

from app.services import automation_insight as ai


def _it(iid, level="mid", title=None, **kw):
    return {"id": iid, "title": title or iid, "level": level, **kw}


def _run(rid, at, status="done", items=None, verdict=None, secs=10, **kw):
    rep = None if status != "done" else {"verdict": verdict or ("act" if items else "ok"), "items": items or [],
                                         "new_count": kw.pop("new", 0), "gone": kw.pop("gone", [])}
    return {"id": rid, "started": at, "finished": at + secs, "status": status, "report": rep, **kw}


def test_trend_is_chronological_and_counts_items():
    runs = [_run("r3", 300, items=[_it("a"), _it("b")], new=1, gone=["x"]), _run("r2", 200, status="error"),
            _run("r1", 100, items=[_it("a")]), {"id": "r4", "started": 400, "status": "running"}]
    t = ai.trend(runs)
    assert [p["id"] for p in t] == ["r1", "r2", "r3"]                   # 在跑的不算，按时间正序
    assert (t[2]["count"], t[2]["new"], t[2]["gone"], t[1]["verdict"]) == (2, 1, 1, "error")


def test_health_rates_and_failure_streak():
    runs = [_run("r1", 100, secs=20), _run("r2", 200, secs=40), _run("r3", 300, status="error", error="领星超时"),
            _run("r4", 400, status="error", error="又超时")]
    h = ai.health(runs)
    assert (h["runs"], h["done"], h["failed"], h["success_rate"], h["avg_seconds"], h["fail_streak"]) == (4, 2, 2, 0.5, 30, 2)
    assert h["last_error"]["message"] == "又超时"
    assert ai.health([])["success_rate"] is None


def test_ledger_tracks_open_streak_and_resolved_ignoring_failed_runs():
    runs = [
        _run("r1", 100, items=[_it("a", "high"), _it("b")]),
        _run("r2", 200, items=[_it("a", "high"), _it("b"), _it("c", "low")]),
        _run("r3", 300, status="error"),                                  # 没取到数 ≠ 问题解决了
        _run("r4", 400, verdict="nodata"),
        _run("r5", 500, items=[_it("a", "high"), _it("c", "low"), _it("m")]),
    ]
    lg = ai.ledger(runs, muted={"m": "x"})
    assert lg["runs"] == 3 and lg["since"] == 100
    opened = {e["id"]: e for e in lg["open"]}
    assert set(opened) == {"a", "c"}                                       # m 被点过「不再提醒」
    assert (opened["a"]["times"], opened["a"]["streak"], opened["a"]["first_at"]) == (3, 3, 100)
    assert opened["c"]["streak"] == 2 and lg["open"][0]["id"] == "a"       # high 排前面
    assert [e["id"] for e in lg["resolved"]] == ["b"] and lg["resolved"][0]["resolved_at"] == 500
    assert ai.ledger([])["open"] == []


def test_upcoming_lists_next_week_and_survives_bad_cron():
    def nf(cron, after):
        if cron == "bad":
            raise ValueError("坏的")
        return after + (86400 if cron == "daily" else 7 * 86400)
    up = ai.upcoming([("s1", "每天", "daily"), ("s2", "每周", "weekly"), ("s3", "坏", "bad")], nf, now=0, days=7)
    assert [x["step"] for x in up].count("s1") == 7 and [x["step"] for x in up].count("s2") == 1
    assert up == sorted(up, key=lambda x: x["at"])


def test_todo_takes_high_and_mid_from_acting_reports_only():
    v1 = {"id": "s1", "name": "巡检", "state": "stopped", "last": {"at": 123.0}}
    v2 = {"id": "s2", "name": "库存", "state": "normal"}
    rep1 = {"verdict": "act", "items": [_it("a", "mid", streak=1), _it("b", "high", streak=4, actions=[{}]), _it("c", "low")]}
    rep2 = {"verdict": "ok", "items": [_it("z", "high")]}
    out = ai.todo([(v1, rep1, "r1"), (v2, rep2, "r2"), (v2, None, "")])
    assert [x["id"] for x in out] == ["b", "a"] and out[0]["step_name"] == "巡检" and out[0]["actions"] == 1
    assert out[0]["at"] == 123.0 and out[0]["stale"] is True          # 停掉的环节：最后那份结论要标几号
