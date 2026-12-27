"""自动化页（环节总览 + 启停 + 否词周清理）。

钉住的是：
  * 每个环节都有五态之一，前置连接没连时不让启用（并说清先连什么）；
  * 模板启停只动同名那一个任务，重复启用不会建出第二个；
  * 只读环节没有「试运行 / 正常」可切；会写的环节新启用一律回到试运行；
  * 否词周清理：试运行只建工单不确认；正常档尝试自动确认，但领星档位是「逐项确认」时
    被挡住、工单原样等人点；没配店铺范围时只列候选、不建工单；
  * 自己建的定时任务落在「自定义任务」那条线，跑失败了显示「异常」。
"""
from __future__ import annotations

import asyncio

import pytest

from app.core import hub_settings as hs
from app.core import secret_env
from app.core.config import settings
from app.main import app  # noqa: F401 —— 先于 asyncio.run 导入
from app.services import automation as auto
from app.services import schedules


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(secret_env, "get", lambda name, default="": default)
    # py3.9：别的测试文件 asyncio.run 之后当前线程没有事件循环了，而有几个模块在**首次导入**时
    # 建 asyncio.Lock（要 get_event_loop）。补一个，让这个文件和测试顺序无关。
    asyncio.set_event_loop(asyncio.new_event_loop())
    schedules.init_db()
    auto.invalidate()
    conns = {"ai": "ok", "lingxing": "ok", "market": "ok", "mail": "off", "amazon": "off", "feishu": "off"}
    monkeypatch.setattr(auto, "_conn_states", lambda: dict(conns))
    monkeypatch.setattr(auto, "_tickets", lambda limit=300: [])
    from app.services.watchlist import asins
    monkeypatch.setattr(asins, "recent_alert_items", lambda *a: [])
    yield conns


def _by(data):
    return {s["id"]: s for s in data["steps"]}


def test_overview_has_every_step_with_a_state():
    data = auto.overview(force=True)
    assert [x["id"] for x in data["lanes"]] == ["market", "ads", "inventory", "service", "custom", "sync"]
    by = _by(data)
    assert set(auto.STEP_BY_ID) <= set(by)
    lanes = {x["id"] for x in data["lanes"]}
    for sid in auto.STEP_BY_ID:
        assert by[sid]["state"] in auto.STATE_WORD and by[sid]["lane"] in lanes
    # 邮箱没连：说清先连什么，也不给开关
    assert "邮箱" in by["mail_sync"]["blocked"] and not by["mail_sync"]["toggle"]


def test_enable_template_creates_one_task_and_reuses_it():
    auto.set_enabled("ad_patrol", True, principal="admin@x")
    tasks = schedules.list_tasks("", True)
    assert [t["name"] for t in tasks] == ["每日广告巡检"] and tasks[0]["enabled"]
    assert _by(auto.overview(force=True))["ad_patrol"]["state"] == "normal"
    auto.set_enabled("ad_patrol", False, principal="admin@x")
    assert _by(auto.overview(force=True))["ad_patrol"]["state"] == "stopped"
    auto.set_enabled("ad_patrol", True, principal="admin@x")
    assert len(schedules.list_tasks("", True)) == 1


def test_enable_blocked_when_connection_missing(_clean):
    _clean["lingxing"] = "off"
    with pytest.raises(auto.StepError, match="领星"):
        auto.set_enabled("stock_alert", True, principal="admin@x")


def test_flag_step_toggles_setting_and_remembers_stopped():
    auto.set_enabled("lx_advisory", True, principal="admin@x")
    assert hs.load()["lingxing_auto_enabled"] is True
    auto.set_enabled("lx_advisory", False, principal="admin@x")
    assert hs.load()["lingxing_auto_enabled"] is False
    assert _by(auto.overview(force=True))["lx_advisory"]["state"] == "stopped"


def test_asin_alert_toggle_is_the_dashboard_auto_record_switch():
    """ASIN 异动的开关就是市场看板「异动」栏上那个：同一个设置，默认开（老用户照旧每天记）。"""
    assert hs.load()["watch_auto_record"] is True
    v = _by(auto.overview(force=True))["asin_alert"]
    assert v["state"] == "normal" and v["toggle"] is True
    auto.set_enabled("asin_alert", False, principal="admin@x")
    assert hs.load()["watch_auto_record"] is False
    v = _by(auto.overview(force=True))["asin_alert"]
    assert v["state"] == "stopped" and "全部刷新" in v["note"]
    auto.set_enabled("asin_alert", True, principal="admin@x")
    assert hs.load()["watch_auto_record"] is True


def test_mode_only_for_write_steps_and_reenable_resets_to_trial():
    with pytest.raises(auto.StepError):
        auto.set_mode("ad_patrol", "normal")
    v = auto.set_enabled("neg_cleanup", True, principal="admin@x")
    assert v["state"] == "trial" and v["mode"] == "trial"
    assert auto.set_mode("neg_cleanup", "normal")["state"] == "normal"
    auto.set_enabled("neg_cleanup", False, principal="admin@x")
    assert auto.set_enabled("neg_cleanup", True, principal="admin@x")["mode"] == "trial"


def test_neg_cleanup_without_scope_lists_candidates_but_creates_nothing(monkeypatch):
    """白名单是空的 ≠ 这个环节跑不了：列出候选，每条给一个「建工单」，自己不建。"""
    seen = _neg_fixture(monkeypatch)
    hs.save({"lingxing_scope_stores": ""})

    hs.save({"lingxing_scope_stores": ""})
    run = auto.run_neg_cleanup("manual")
    rep = run["report"]
    assert run["status"] == "done" and rep["verdict"] == "act" and seen == {}
    assert rep["items"][0]["actions"][0]["type"] == "ticket" and "范围" in rep["notes"][0]


def _neg_fixture(monkeypatch):
    from app.services import lingxing_operate as op
    from app.services import lingxing_optimizer as opt
    from app.services import lingxing_service as lx
    from app.services import lingxing_openapi as lo
    monkeypatch.setattr(lx, "is_master_enabled", lambda: True)
    monkeypatch.setattr(lo, "is_configured", lambda: True)
    hs.save({"lingxing_scope_stores": "101"})

    async def fake_store(sid, progress=None):
        return {"candidates": [
            {"lever": "否词", "sid": sid, "target_name": "cheap chair", "metrics": {"clicks": 40, "spend": 9.0}, "payload": {"op_type": "negate_keyword", "sid": sid, "campaign_id": "C1",
                                         "keyword_text": "cheap chair", "match_type": "negativeExact"}},
            {"lever": "降bid", "payload": {"op_type": "keyword_bid", "sid": sid}},
        ]}

    seen = {}

    async def fake_batch(payloads, source="manual"):
        seen["source"] = source
        seen["n"] = len(payloads)
        return {"created": len(payloads), "tickets": ["t1"], "errors": []}

    from app.services.auto_reports import stores

    async def sids():
        return {101: "UK"}
    monkeypatch.setattr(stores, "ad_sids", sids)
    monkeypatch.setattr(opt, "run_store", fake_store)
    monkeypatch.setattr(op, "create_tickets_batch", fake_batch)
    return seen


def test_neg_cleanup_trial_only_creates_tickets(monkeypatch):
    seen = _neg_fixture(monkeypatch)
    auto.set_enabled("neg_cleanup", True, principal="admin@x")
    spawned = []
    monkeypatch.setattr(auto, "_spawn", lambda coro, name: (spawned.append(name), coro.close()))
    run = auto.run_neg_cleanup("manual")
    assert run["status"] == "done" and "建了 1 张工单" in run["report"]["headline"]
    assert run["report"]["items"][0]["actions"][0]["done_at"]      # 建过的按钮显示成做过了
    assert seen == {"source": "auto:neg_cleanup", "n": 1}   # 只取否词，降 bid 不在这个环节
    assert spawned == []                                     # 试运行：不自动确认


def test_neg_cleanup_normal_is_still_gated_by_lingxing_tier(monkeypatch):
    from app.services import lingxing_operate as op
    from app.services import lingxing_service as lx
    _neg_fixture(monkeypatch)
    auto.set_enabled("neg_cleanup", True, principal="admin@x")
    auto.set_mode("neg_cleanup", "normal")
    monkeypatch.setattr(op, "get_ticket", lambda tid: {"id": tid, "status": "awaiting_human"})

    async def blocked(tid, decided_by="human", dry_run=False):
        assert decided_by.startswith("automation")
        raise lx.LingXingError("当前是「逐项确认」档：写操作必须由人确认。")

    monkeypatch.setattr(op, "confirm_ticket", blocked)

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(auto.asyncio, "sleep", no_sleep)
    res = asyncio.run(auto._auto_confirm(["t1", "t2"], timeout_s=5))
    assert res["confirmed"] == 0 and "逐项确认" in res["blocked"]
    v = _by(auto.overview(force=True))["neg_cleanup"]
    assert v["state"] == "normal" and "逐项确认" in v["note"]


def test_custom_task_lane_and_error_state():
    t = schedules.create_task(name="我自己的任务", cron="0 7 * * *", prompt="看看", principal="u", role="admin")
    rid = schedules._start_run(t["id"], "manual")   # noqa: SLF001
    schedules._finish_run(rid, t["id"], status="error", error="IvyeaAgent 不可用")   # noqa: SLF001
    v = _by(auto.overview(force=True))["task:" + t["id"]]
    assert v["lane"] == "custom" and v["state"] == "error" and "不可用" in v["error"]
    auto.set_enabled("task:" + t["id"], False, principal="u")
    assert _by(auto.overview(force=True))["task:" + t["id"]]["state"] == "stopped"


def test_inbox_schedule_link_points_at_step():
    from app.services import inbox_service
    t = auto.set_enabled("ad_patrol", True, principal="admin@x")["task_id"]
    rid = schedules._start_run(t, "manual")   # noqa: SLF001
    schedules._finish_run(rid, t, status="done", output="ok")   # noqa: SLF001
    items = inbox_service._schedule_runs("admin@x", True)   # noqa: SLF001
    assert items and items[0]["link"] == "/automation?step=ad_patrol"


def test_manual_ticket_keeps_source(monkeypatch):
    from app.services import lingxing_operate as op
    got = {}

    async def fake_create(intent, source="manual"):
        got["source"] = source
        return {"id": "x"}

    monkeypatch.setattr(op, "create_ticket", fake_create)
    asyncio.run(op.create_manual_ticket({"op_type": "negate_keyword", "sid": 1, "campaign_id": "C1",
                                         "keyword_text": "x"}, source="auto:neg_cleanup"))
    assert got["source"] == "auto:neg_cleanup"


def test_api_requires_admin_for_changes():
    from fastapi.testclient import TestClient

    from app.core import security as sec
    app.dependency_overrides[sec.require_user_info] = lambda: {"email": "u@x", "role": "user", "id": "u"}
    app.dependency_overrides[sec.require_user] = lambda: "u@x"
    try:
        c = TestClient(app)
        assert c.get("/api/automation/overview").status_code == 200
    finally:
        app.dependency_overrides.pop(sec.require_user_info, None)
        app.dependency_overrides.pop(sec.require_user, None)
    assert TestClient(app).post("/api/automation/steps/ad_patrol/enable", json={"enabled": True}).status_code in (401, 403)


def test_non_admin_only_sees_own_tasks():
    """Codex 评审 #171：自动化接口不能把别人的定时任务（描述、提示词、运行结果）给非管理员看。"""
    mine = schedules.create_task(name="我的任务", cron="0 7 * * *", prompt="看我的店", principal="u@x", role="user")
    other = schedules.create_task(name="别人的任务", cron="0 7 * * *", prompt="看老板的店", principal="boss@x", role="admin")
    auto.set_enabled("ad_patrol", True, principal="boss@x")
    data = auto.overview(principal="u@x", force=True, is_admin=False)
    ids = {s["id"] for s in data["steps"]}
    assert "task:" + mine["id"] in ids and "task:" + other["id"] not in ids
    # 管理员建的模板任务对普通用户也不可见（显示未启用，看不到提示词和运行结果）
    assert _by(data)["ad_patrol"]["state"] == "off"
    with pytest.raises(KeyError):
        auto.step_detail("task:" + other["id"], principal="u@x", is_admin=False)
    assert "prompt" not in auto.step_detail("ad_patrol", principal="u@x", is_admin=False)
    # 管理员照常看全部
    assert "task:" + other["id"] in {s["id"] for s in auto.overview(principal="boss@x", force=True)["steps"]}


@pytest.mark.parametrize("weekday, at, stored, shown", [
    (0, "08:30", (6, 8, 30), "每周日 08:30"),        # 周日是 0，不能被当成「没填」
    (1, "00:00", (0, 0, 0), "每周一 00:00"),         # 0 点 0 分也是有效值
    (6, "23:59", (5, 23, 59), "每周六 23:59"),
])
def test_advisory_time_keeps_sunday_and_minute(weekday, at, stored, shown):
    from app.services import lingxing_automation as lxa
    auto.configure("lx_advisory", at=at, weekday=weekday, principal="admin@x")
    assert lxa.advisory_time() == stored
    assert _by(auto.overview(force=True))["lx_advisory"]["when"] == shown


def test_advisory_fires_at_the_minute_once_a_day():
    from datetime import datetime

    from app.services import lingxing_automation as lxa
    hs.save({"lingxing_auto_weekday": 6, "lingxing_auto_hour": 0, "lingxing_auto_minute": 30})
    sun = datetime(2026, 12, 6, 0, 29)                                  # 2026-12-06 是周日
    assert sun.weekday() == 6
    assert not lxa.due(sun, None)                                       # 还差一分钟
    assert lxa.due(sun.replace(minute=30), None)
    assert lxa.due(sun.replace(minute=45), None)                        # 醒晚了几分钟也补上
    assert not lxa.due(sun.replace(minute=45), "2026-12-06")            # 今天跑过了
    assert not lxa.due(sun.replace(hour=1), None)                       # 过了那一小时不再追
    assert not lxa.due(datetime(2026, 12, 7, 0, 30), None)              # 周一不跑


def test_neg_cleanup_catches_up_once_after_a_missed_monday():
    from datetime import datetime
    mon = datetime(2026, 11, 30, 10, 5)                                 # 2026-11-30 是周一
    assert mon.weekday() == 0
    before = datetime(2026, 11, 30, 9, 0).timestamp()
    assert auto.neg_due(mon.replace(hour=9), "", before) is None        # 还没到点
    assert auto.neg_due(mon, "", before) == "2026-11-30"
    wed = datetime(2026, 12, 2, 15, 0)
    assert auto.neg_due(wed, "2026-11-23", before) == "2026-11-30"      # 周一停机，周三补一次
    assert auto.neg_due(wed, "2026-11-30", before) is None              # 本周跑过了
    assert auto.neg_due(wed, "", datetime(2026, 12, 1, 8, 0).timestamp()) is None   # 周二才启用：不补上周一那次
    assert auto.neg_due(datetime(2026, 12, 7, 10, 0), "2026-11-30", before) == "2026-12-07"
    assert auto.neg_due(wed, "2026-11-23", None) == "2026-11-30"        # 老装机没有启用时间：照补


def test_enabling_neg_cleanup_records_when():
    import time as _t
    t0 = _t.time()
    auto.set_enabled("neg_cleanup", True, principal="admin@x")
    assert auto._load()["enabled_at"]["neg_cleanup"] >= t0


def test_personal_reminders_keep_report_and_new_events(monkeypatch):
    from app.services.watchlist import asins
    alerts = [{"id": "a", "title": "自有商品", "level": "warn", "body": "10 → 8", "ts": 1000},
              {"id": "b", "title": "竞品", "level": "info", "ts": 900}]
    monkeypatch.setattr(asins, "recent_alert_items", lambda: alerts)
    original = auto._step_view
    report = {"verdict": "act", "items": [
        {"id": str(i), "level": level, "title": level} for i, level in enumerate(["high", "mid", "low"])]}
    run = ["week1"]

    def view(step, ctx):
        v = original(step, ctx)
        if v["id"] == "category_weekly":
            v.update(state="stopped", last={"id": run[0], "verdict": "act", "status": "done", "at": 1, "headline": "周报", "count": 3})
        return v

    monkeypatch.setattr(auto, "_step_view", view)
    monkeypatch.setattr(auto, "_latest_report", lambda v, ctx: (report, run[0]))
    data = auto.overview("alice", True)
    assert data["header"]["act"] == 2
    groups = {g["step"]: g for g in data["header"]["reminders"]}
    weekly = groups["category_weekly"]
    assert weekly["stopped"] and len(weekly["items"]) == 2
    assert len(groups["asin_alert"]["items"]) == 1
    assert _by(data)["asin_alert"]["attention"] == 1
    key = groups["asin_alert"]["items"][0]["key"]
    assert auto.set_reminders("alice", True, [key], True)["header"]["act"] == 1
    assert auto.overview("bob", True)["header"]["act"] == 2
    keys = [i["key"] for i in weekly["items"]]
    assert auto.set_reminders("alice", True, keys, True)["header"]["act"] == 0
    digest = auto.digest("alice")
    assert not digest["todo"] and not digest["live"]
    assert len(report["items"]) == 3 and not auto.muted_of("category_weekly")
    assert auto.set_reminders("alice", True, [key], False)["header"]["act"] == 1
    auto.set_reminders("alice", True, [key], True)
    run[0] = "week2"
    alerts.append({**alerts[0], "id": "a2", "ts": 2000})
    with pytest.raises(ValueError):
        auto.set_reminders("alice", True, keys, True)
    new = auto.overview("alice", True)
    assert new["header"]["act"] == 2 and _by(new)["asin_alert"]["attention"] == 1
    assert _by(new)["category_weekly"]["attention"] == 2


@pytest.mark.parametrize("accepted", [0, 1])
def test_neg_batch_uses_per_item_receipts(monkeypatch, accepted):
    from app.services import lingxing_operate as op
    from app.services.auto_reports import stores

    _neg_fixture(monkeypatch)

    async def negs(ctx, sids):
        return {"negs": [
            {"sid": 101, "target_name": key, "payload": {"campaign_id": key, "keyword_text": key}}
            for key in ("A", "B")
        ], "errors": [], "harvest": []}

    async def reply(payloads, source):
        assert [p["campaign_id"] for p in payloads] == ["A", "B"]
        return {"created": accepted, "tickets": ["ticket"] * accepted, "errors": [
            {"index": i, "target": payloads[i]["campaign_id"], "error": "failed"}
            for i in range(1 + (1 - accepted))
        ]}

    monkeypatch.setattr(stores, "neg_candidates", negs)
    monkeypatch.setattr(op, "create_tickets_batch", reply)
    result = auto.run_neg_cleanup("manual")
    assert result["status"] == ("partial" if accepted else "error")
    actions = {i["actions"][0]["intent"]["campaign_id"]: i["actions"][0] for i in result["report"]["items"]}
    assert not actions["A"].get("done_at")
    assert bool(actions["B"].get("done_at")) == bool(accepted)
