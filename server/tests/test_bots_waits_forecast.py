"""额度预估（quota/forecast）+ 撞额度等重置后自动接着做（bots/waits）。ADR-0084。"""
from __future__ import annotations

import asyncio
import shutil
import time

import pytest

from app.services.agent_backends.protocol import AgentError
from app.services.bots import resume, roster, service, state, store, triggers, waits
from app.services.quota import forecast
from test_bots import OWNER, ROSTER, _plan, _until
import test_bots

fake = test_bots.fake


@pytest.fixture(autouse=True)
def _clean():
    def wipe():
        for d in store.root().iterdir():
            shutil.rmtree(d, ignore_errors=True)
        triggers._path().unlink(missing_ok=True)
        state.busy.clear()
    wipe()
    yield
    wipe()


# ── 额度预估 ─────────────────────────────────────────────────────────────────

def test_forecast_needs_enough_span_and_growth():
    t0 = 1_000_000.0
    reset = t0 + 5 * 3600
    s = forecast.record(None, 10, reset, t0)
    assert forecast.predict(s, 10, reset, t0) is None                     # 一个样本不预估
    s = forecast.record(s, 12, reset, t0 + 600)
    assert forecast.predict(s, 12, reset, t0 + 600) is None               # 跨度不到 15 分钟
    s = forecast.record(s, 30, reset, t0 + 3600)                          # 一小时涨 20 个点
    f = forecast.predict(s, 30, reset, t0 + 3600)
    assert f["rate_per_h"] == 20.0
    assert f["exhaust_at"] == pytest.approx(t0 + 3600 + 70 / 20 * 3600, abs=1)
    assert f["enough"] is False                                           # 3.5 小时后用完，重置还要 4 小时
    slow = forecast.record(forecast.record(None, 10, reset, t0), 11, reset, t0 + 3600)
    assert forecast.predict(slow, 11, reset, t0 + 3600)["enough"] is True
    flat = forecast.record(forecast.record(None, 10, reset, t0), 10, reset, t0 + 3600)
    assert forecast.predict(flat, 10, reset, t0 + 3600) is None           # 没在用就不报


def test_forecast_new_window_resets_series():
    t0 = 1_000_000.0
    s = forecast.record(forecast.record(None, 50, t0 + 100, t0), 60, t0 + 100, t0 + 3600)
    s2 = forecast.record(s, 5, t0 + 5 * 3600, t0 + 4000)                  # 重置时间变了
    assert len(s2["samples"]) == 1
    s3 = forecast.record(s, 1, t0 + 100, t0 + 4000)                       # 用量往回掉
    assert len(s3["samples"]) == 1
    s4 = forecast.record(s, 61, t0 + 130, t0 + 4000)                     # 重置时间抖了 30 秒：同一个窗口
    assert len(s4["samples"]) == 3
    assert forecast.predict(s, 60, t0 + 9999, t0 + 3600) is None          # 窗口对不上不预估


def test_quota_view_carries_forecast(monkeypatch, tmp_path):
    from app.core.config import settings
    from app.services.quota import service as quota
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(quota, "_state", {"snapshots": {}, "refreshed_at": 0.0, "next_at": 0.0, "alerted": {},
                                          "history": {}, "loaded": True})
    pid = quota.registry.ids()[0]
    now = time.time()
    for i, used in enumerate((10, 40)):
        snap = {"id": pid, "label": "x", "status": "ok", "fetched_at": now - 3600 + i * 3600,
                "windows": [{"key": "session", "label": "5 小时", "used_pct": used, "resets_at": now + 4 * 3600}]}
        quota._state["snapshots"][pid] = snap
        quota._remember(snap)
    row = next(p for p in quota.view()["providers"] if p["id"] == pid)
    f = row["windows"][0]["forecast"]
    assert f and f["rate_per_h"] == 30.0 and f["enough"] is False


# ── 等重置 ───────────────────────────────────────────────────────────────────

def test_due_and_plan_resume_pure():
    now = 1_000_000.0
    assert waits.plan_resume(None, now) is None
    assert waits.plan_resume(now + 3600, now) == now + 3600 + waits.GRACE_S
    assert waits.plan_resume(now - 9999, now) == now + 5                   # 早过了：马上接
    assert waits.plan_resume(now + 30 * 86400, now) is None               # 太远不自动
    card = {"id": "c1", "status": "needs_you", "needs": {"kind": "limit", "resume_at": now - 1}}
    ms = [{"id": "m1", "status": "needs_you", "cards": [card]},
          {"id": "m2", "status": "paused", "cards": [dict(card)]}]
    assert waits.due(ms, now) == [("m1", "c1")]
    card["needs"]["no_wait"] = True
    assert waits.due(ms, now) == []


def test_limit_waits_then_resumes(fake, monkeypatch):
    solo = [dict(ROSTER[0]), dict(ROSTER[1])]
    monkeypatch.setattr(roster, "build", lambda fresh=False: [dict(b) for b in solo])
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "ivyea", "accept": ["x"]})
    reset = time.time() + 3600
    calls = {"n": 0}
    orig = fake.run_agent

    async def limited(bot, system, prompt, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise AgentError(bot, "额度用完了", kind="limit", resets_at=reset)
        return await orig(bot, system, prompt, **kw)
    monkeypatch.setattr("app.services.bots.runner.run_agent", limited)

    async def go():
        m = await service.create("写个结论", OWNER, auto_start=True)
        mid = m["id"]
        m = await _until(mid, lambda x: x["cards"] and x["cards"][0]["status"] == "needs_you")
        need = m["cards"][0]["needs"]
        assert need["kind"] == "limit" and need["resume_at"] == pytest.approx(reset + waits.GRACE_S)
        assert "自动接着做" in need["text"]
        assert await resume.sweep(time.time()) == 0                        # 还没到点
        assert await resume.sweep(reset + waits.GRACE_S + 1) == 1
        waiting = await _until(mid, lambda x: x["status"] == "needs_you" and
                               (x["cards"][0].get("needs") or {}).get("kind") == "review")
        assert waiting["cards"][0]["reviews"][-1]["advisory"]
        # 重置后补上另一家，重新验收已有结果，不得重做。
        solo.append(dict(ROSTER[2]))
        await service.reply(mid, waiting["cards"][0]["id"], "", "retry", OWNER)
        return await _until(mid, lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert calls["n"] == 2 and m["cards"][0]["status"] == "done"
    assert m["cards"][0]["reviews"][-1]["independent"]
    assert any("额度重置了" in e["text"] for e in store.events(m["id"]))


def test_stop_waiting(fake, monkeypatch):
    solo = [dict(ROSTER[0]), dict(ROSTER[1])]
    monkeypatch.setattr(roster, "build", lambda fresh=False: [dict(b) for b in solo])
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "ivyea", "accept": ["x"]})

    async def limited(bot, system, prompt, **kw):
        raise AgentError(bot, "额度用完了", kind="limit", resets_at=time.time() + 600)
    monkeypatch.setattr("app.services.bots.runner.run_agent", limited)

    async def go():
        m = await service.create("写个结论", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["cards"] and x["cards"][0]["status"] == "needs_you")
        cid = m["cards"][0]["id"]
        v = await service.stop_waiting(m["id"], cid, OWNER)
        assert v["cards"][0]["needs"]["no_wait"] is True
        assert await resume.sweep(time.time() + 99999) == 0
        from app.core.errors import ServiceError
        with pytest.raises(ServiceError):
            await service.stop_waiting(m["id"], cid, OWNER)
    asyncio.run(go())


def test_reset_time_from_quota_when_error_has_none(monkeypatch):
    from app.services.quota import service as quota
    pid = next(i for i in quota.registry.ids() if quota.registry.get(i).agent)
    agent = quota.registry.get(pid).agent
    at = time.time() + 7200
    monkeypatch.setattr(quota, "_state", {"snapshots": {pid: {"id": pid, "status": "ok", "windows": [
        {"key": "session", "used_pct": 100, "resets_at": at}, {"key": "weekly", "used_pct": 40, "resets_at": at + 9e5}]}},
        "refreshed_at": 0.0, "next_at": 0.0, "alerted": {}, "history": {}, "loaded": True})
    assert waits.reset_from_quota(agent) == at                            # 只看用满的那个窗口
    assert waits.reset_from_quota("no-such-agent") is None
