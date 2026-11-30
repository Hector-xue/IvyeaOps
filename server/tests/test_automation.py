"""自动化页（环节总览 + 启停 + 否词周清理）。

钉住的是：
  * 每个环节都有五态之一，前置连接没连时不让启用（并说清先连什么）；
  * 模板启停只动同名那一个任务，重复启用不会建出第二个；
  * 只读环节没有「试运行 / 正常」可切；会写的环节新启用一律回到试运行；
  * 否词周清理：试运行只建工单不确认；正常档尝试自动确认，但领星档位是「逐项确认」时
    被挡住、工单原样等人点，并把原因写出来；写白名单为空直接报错，不白跑；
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
    from app.services import inbox_service
    monkeypatch.setattr(inbox_service, "_alerts", lambda: [])
    yield conns


def _by(data):
    return {s["id"]: s for s in data["steps"]}


def test_overview_has_every_step_with_a_state():
    data = auto.overview(force=True)
    assert [l["id"] for l in data["lanes"]][:6] == ["research", "listing", "ads", "inventory", "service", "supply"]
    by = _by(data)
    assert set(auto.STEP_BY_ID) <= set(by)
    for s in by.values():
        assert s["state"] in auto.STATE_WORD and s["state_word"]
    assert by["ad_patrol"]["state"] == "off"
    # 邮箱没连：收信环节不能启用，并写明先连什么
    assert by["mail_sync"]["blocked"] == "先连邮箱" and by["mail_sync"]["toggle"] is False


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


def test_mode_only_for_write_steps_and_reenable_resets_to_trial():
    with pytest.raises(auto.StepError):
        auto.set_mode("ad_patrol", "normal")
    # 写白名单为空时启用会直接显示「异常」（工单都会被护栏拦下）——先配上
    v = auto.set_enabled("neg_cleanup", True, principal="admin@x")
    assert v["state"] == "error" and "白名单" in v["error"]
    hs.save({"lingxing_scope_stores": "101"})
    auto.invalidate()
    v = auto.step_detail("neg_cleanup")
    assert v["state"] == "trial" and v["mode"] == "trial"
    assert auto.set_mode("neg_cleanup", "normal")["state"] == "normal"
    auto.set_enabled("neg_cleanup", False, principal="admin@x")
    assert auto.set_enabled("neg_cleanup", True, principal="admin@x")["mode"] == "trial"


def test_neg_cleanup_needs_write_whitelist(monkeypatch):
    from app.services import lingxing_service as lx
    monkeypatch.setattr(lx, "is_master_enabled", lambda: True)
    run = asyncio.run(auto.run_neg_cleanup("manual"))
    assert run["status"] == "error" and "白名单" in run["error"]


def _neg_fixture(monkeypatch):
    from app.services import lingxing_operate as op
    from app.services import lingxing_optimizer as opt
    from app.services import lingxing_service as lx
    monkeypatch.setattr(lx, "is_master_enabled", lambda: True)
    hs.save({"lingxing_scope_stores": "101"})

    async def fake_store(sid, progress=None):
        return {"candidates": [
            {"lever": "否词", "payload": {"op_type": "negate_keyword", "sid": sid, "campaign_id": "C1",
                                         "keyword_text": "cheap chair", "match_type": "negativeExact"}},
            {"lever": "降bid", "payload": {"op_type": "keyword_bid", "sid": sid}},
        ]}

    seen = {}

    async def fake_batch(payloads, source="manual"):
        seen["source"] = source
        seen["n"] = len(payloads)
        return {"created": len(payloads), "tickets": ["t1"], "errors": []}

    monkeypatch.setattr(opt, "run_store", fake_store)
    monkeypatch.setattr(op, "create_tickets_batch", fake_batch)
    return seen


def test_neg_cleanup_trial_only_creates_tickets(monkeypatch):
    seen = _neg_fixture(monkeypatch)
    auto.set_enabled("neg_cleanup", True, principal="admin@x")
    spawned = []
    monkeypatch.setattr(auto, "_spawn", lambda coro, name: (spawned.append(name), coro.close()))
    run = asyncio.run(auto.run_neg_cleanup("manual"))
    assert run["status"] == "done" and run["created"] == 1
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
    run = {"id": "neg-x", "at": 0, "note": ""}
    asyncio.run(auto._auto_confirm(["t1", "t2"], run, timeout_s=5))
    assert "逐项确认" in run["note"]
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
