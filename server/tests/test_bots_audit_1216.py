"""Bot 工作台 2026-12-16 体检找到的问题（每条先在这里复现，再修）。

1. 两个工作单抢同一家智能体：后一个不该被挂成「需要你」，前一个做完它要自己接着跑；
2. 服务重启 / 暂停时，已经交回结果、正在验收的卡：只重做验收，不重新执行（不白花一次额度）；
3. 赛跑只有一家做成：验收不能派回给做成的那一家自己；
4. 拆任务的时候点了取消：拆完不能把工作单又改回「待确认」；
5. 智能体反问 / 拆细那一次的花费要记上；
6. 定时 / Webhook 触发：按建它那个账号**现在**的身份跑（停用了不跑、降成普通用户就不能动代码仓库）；
7. 卡片短编号撞上了：先认进行中的、再认最近动过的那个工作单。

假智能体沿用 test_bots 的 ``Fake``，不碰真命令行；数据目录由 conftest 隔离。
"""
from __future__ import annotations

import asyncio
import shutil

import pytest

from app.core.errors import ServiceError
from app.services.bots import model, roster, runner, scheduler, service, state, store, triggers
from test_bots import OWNER, ROSTER, _plan, _until
import test_bots

fake = test_bots.fake          # 沿用 test_bots 的夹具（假智能体）：测试函数按参数名 fake 取用

SOLO = [dict(ROSTER[0]), dict(ROSTER[1])]                     # 程序 + 只有 IvyeaAgent 一家能用


@pytest.fixture(autouse=True)
def _clean():
    """数据目录整场共用：前后清掉工作单和触发器，留下「进行中」的会挡住别的用例建单。"""
    def wipe():
        for d in store.root().iterdir():
            shutil.rmtree(d, ignore_errors=True)
        triggers._path().unlink(missing_ok=True)
        state.busy.clear()
    wipe()
    yield
    wipe()


def _solo(monkeypatch):
    # 仅一家能执行。另一家只有文字验收能力，不参与派活或抢占执行位置。
    seats = [*SOLO, dict(ROSTER[2], caps={"text": True, "tools": False})]
    monkeypatch.setattr(roster, "build", lambda fresh=False: [dict(b) for b in seats])


# ── 1. 跨工作单抢同一家 ──────────────────────────────────────────────────────

def test_second_mission_waits_for_busy_engine_instead_of_parking(fake, monkeypatch):
    _solo(monkeypatch)
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "ivyea", "accept": ["x"]})

    async def go():
        fake.hold = asyncio.Event()                           # py3.9：Event 要在跑着的循环里建
        a = await service.create("第一单：写个结论", OWNER, auto_start=True)
        await _until(a["id"], lambda x: x["cards"] and x["cards"][0]["status"] == "running")
        b = await service.create("第二单：也写个结论", OWNER, auto_start=True)
        await _until(b["id"], lambda x: x["status"] == "running")
        await asyncio.sleep(0.4)                              # 调度跑了好几轮（TICK = 0.05）
        mid_b = store.load(b["id"])
        assert mid_b["status"] == "running", "引擎被别的工作单占着：应该排队等，不是挂成「需要你」"
        assert mid_b["cards"][0]["status"] == "ready"
        fake.hold.set()
        await _until(a["id"], lambda x: x["status"] == "done")
        return await _until(b["id"], lambda x: x["status"] == "done", timeout=15)
    m = asyncio.run(go())
    assert m["cards"][0]["status"] == "done"
    assert m["cards"][0]["reviews"][0]["independent"] and len(fake.agent_calls) == 2


def test_waiting_note_is_written_once(fake, monkeypatch):
    """排队时卡片上写一句在等谁（只写一次，不刷屏），页面上看得出不是卡死了。"""
    _solo(monkeypatch)
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "ivyea", "accept": ["x"]})

    async def go():
        fake.hold = asyncio.Event()                           # py3.9：Event 要在跑着的循环里建
        a = await service.create("第一单：写个结论", OWNER, auto_start=True)
        await _until(a["id"], lambda x: x["cards"] and x["cards"][0]["status"] == "running")
        b = await service.create("第二单：也写个结论", OWNER, auto_start=True)
        await _until(b["id"], lambda x: x["status"] == "running")
        await asyncio.sleep(0.4)
        evs = [e for e in store.events(b["id"]) if e["kind"] == "wait"]
        fake.hold.set()
        await _until(b["id"], lambda x: x["status"] == "done", timeout=15)
        return evs
    evs = asyncio.run(go())
    assert len(evs) == 1 and "IvyeaAgent" in evs[0]["text"]


# ── 2. 重启 / 暂停时正在验收的卡 ─────────────────────────────────────────────

def test_recover_keeps_reviewed_card_and_only_reviews_again(fake):
    m = model.new_mission("g", OWNER)
    c = model.new_card("写结论", accept=["x"])
    c.update(status="review", attempts=1, assignee="claude", summary="claude 的结果：月销 1234",
             started_at=model.now(), finished_at=model.now())
    m["cards"] = [c]
    m["status"] = "running"
    m["budget"] = {"max_runs": 10, "runs": 1}
    store.save(m)
    assert scheduler.recover() == [m["id"]]
    assert store.load(m["id"])["cards"][0]["status"] == "review"      # 结果还在：不放回待执行

    async def go():
        scheduler.ensure_loop(m["id"])
        return await _until(m["id"], lambda x: x["status"] == "done")
    done = asyncio.run(go())
    assert fake.agent_calls == [], "已经交回的结果不该重新执行一遍"
    card = done["cards"][0]
    assert card["status"] == "done" and card["attempts"] == 1 and card["reviews"][-1]["by"] != "claude"


def test_pause_during_review_keeps_result(fake):
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "claude", "accept": ["x"]})
    gate: asyncio.Event = None  # type: ignore[assignment]  # py3.9：在 go() 里建（循环外建会拿不到循环）
    orig = fake.generate

    async def slow_review(bot, system, prompt, timeout=0, **kwargs):
        if "验收员" in system:
            await gate.wait()
        return await orig(bot, system, prompt, timeout)
    runner.generate = slow_review                              # fake 夹具里的 monkeypatch 收尾时会还原

    async def go():
        nonlocal gate
        gate = asyncio.Event()
        m = await service.create("写个结论", OWNER, auto_start=True)
        mid = m["id"]
        await _until(mid, lambda x: x["cards"] and x["cards"][0]["status"] == "review")
        await asyncio.sleep(0.1)
        await service.pause(mid, OWNER)
        paused = store.load(mid)
        gate.set()
        await service.start(mid, OWNER)
        return paused, await _until(mid, lambda x: x["status"] == "done")
    paused, done = asyncio.run(go())
    assert paused["cards"][0]["status"] == "review" and paused["cards"][0]["summary"]
    assert len(fake.agent_calls) == 1, "暂停前已经交回了结果，继续时只验收"
    assert done["cards"][0]["attempts"] == 1


# ── 3. 赛跑只有一家做成 ──────────────────────────────────────────────────────

def test_single_race_survivor_is_not_its_own_reviewer(fake, monkeypatch):
    more = [*ROSTER, {"id": "grok", "label": "Grok", "kind": "agent", "ready": True, "primary": False, "role": "",
                      "enabled": True, "caps": {"text": True, "tools": True}}]
    monkeypatch.setattr(roster, "build", lambda fresh=False: [dict(b) for b in more])
    fake.plan = _plan({"key": "c1", "title": "起标题", "bot": "ivyea", "accept": ["x"]})
    fake.limit_for = {"ivyea"}                                 # IvyeaAgent 那份没做成

    async def go():
        m = await service.create("起三个标题", OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "draft")
        cid = m["cards"][0]["id"]
        await service.edit_card(m["id"], cid, {"race": ["ivyea", "claude"]}, OWNER)
        await service.start(m["id"], OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    c = m["cards"][0]
    assert c["race_winner"] == "claude"
    assert c["reviews"][-1]["by"] not in ("claude", ""), c["reviews"]


# ── 4. 拆任务时取消 ──────────────────────────────────────────────────────────

def test_cancel_while_planning_sticks(fake):
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "ivyea", "accept": ["x"]})
    gate: asyncio.Event = None  # type: ignore[assignment]  # py3.9：在 go() 里建（循环外建会拿不到循环）
    orig = fake.generate

    async def slow_plan(bot, system, prompt, timeout=0, **kwargs):
        if "拆成任务白板" in system:
            await gate.wait()
        return await orig(bot, system, prompt, timeout)
    runner.generate = slow_plan

    async def go():
        nonlocal gate
        gate = asyncio.Event()
        m = await service.create("写个结论", OWNER, auto_start=True)
        await asyncio.sleep(0.05)
        await service.cancel(m["id"], OWNER)
        gate.set()
        await asyncio.sleep(0.3)
        return store.load(m["id"])
    m = asyncio.run(go())
    assert m["status"] == "cancelled", m["status"]
    assert fake.agent_calls == []


# ── 5. 反问那一次的花费 ──────────────────────────────────────────────────────

def test_ask_round_cost_is_counted(fake):
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "ivyea", "accept": ["x"]})

    async def run_agent(bot, system, prompt, *, cwd, write, on_progress=None, **kw):
        fake.agent_calls.append((bot, prompt))
        if len(fake.agent_calls) == 1:
            return runner.RunOutcome(text='[[ASK]]{"question": "哪个站点？", "options": ["美国", "德国"]}',
                                     cost_usd=0.2, cost_cny=1.4)
        return runner.RunOutcome(text="结果", cost_usd=0.1, cost_cny=0.7)
    runner.run_agent = run_agent

    async def go():
        m = await service.create("写个结论", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["cards"] and x["cards"][0]["status"] == "needs_you")
        c = m["cards"][0]
        assert c["cost_usd"] == 0.2 and c["cost_cny"] == 1.4
        await service.reply(m["id"], c["id"], "美国", "answer", OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert m["cards"][0]["cost_usd"] == pytest.approx(0.3) and m["cards"][0]["cost_cny"] == pytest.approx(2.1)


# ── 6. 触发器按账号现在的身份跑 ──────────────────────────────────────────────

def _users(monkeypatch, row):
    from app.core import users
    monkeypatch.setattr(users, "get_by_id", lambda uid: row)


def test_trigger_refuses_when_owner_suspended(monkeypatch):
    t, _ = triggers.create(OWNER, kind="webhook", name="hook", goal="每次整理一下")
    _users(monkeypatch, {"id": 7, "email": "alice@x", "role": "user", "status": "suspended", "permissions": []})
    with pytest.raises(triggers.TriggerError, match="停用"):
        triggers.current_owner(triggers._load()[0])


def test_trigger_uses_current_role_and_refuses_repo_after_demotion(monkeypatch):
    admin = {**OWNER, "role": "admin"}
    triggers.create(admin, kind="schedule", name="夜里改代码", goal="每天把 lint 修干净", cron="0 3 * * *",
                    workspace="/tmp/x")
    _users(monkeypatch, {"id": 7, "email": "alice@x", "role": "user", "status": "active", "permissions": ["agents"]})
    t = triggers._load()[0]
    assert triggers.current_owner(t)["role"] == "user"
    with pytest.raises(ServiceError, match="管理员"):
        asyncio.run(triggers.fire(t))
    assert "管理员" in triggers._load()[0]["last_error"]


def test_trigger_owner_deleted(monkeypatch):
    triggers.create(OWNER, kind="webhook", name="hook", goal="整理")
    _users(monkeypatch, None)
    with pytest.raises(triggers.TriggerError, match="删"):
        triggers.current_owner(triggers._load()[0])


def test_builtin_admin_owner_kept():
    from app.core import security
    owner = {"email": "root", "id": security.ADMIN_ID, "role": "admin"}
    assert triggers.current_owner({"owner": owner})["role"] == "admin"


# ── 7. 短编号撞号 ────────────────────────────────────────────────────────────

def test_find_code_prefers_active_then_recent():
    old = model.new_mission("old", OWNER)
    new = model.new_mission("new", OWNER)
    new["id"] = "m" + "0" * 6 + old["id"][-4:]
    for m in (old, new):
        m["cards"] = [model.new_card("A")]
    old.update(status="done", updated_at=200.0)
    new.update(status="running", updated_at=100.0)
    code = model.card_code(old, old["cards"][0]["id"])
    m, c = model.find_code([old, new], code)
    assert m is new                                            # 进行中的优先
    new["status"] = "done"
    m, _ = model.find_code([new, old], code)
    assert m is old                                            # 都结束了：最近动过的
