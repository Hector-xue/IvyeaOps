"""桌面操作员服务器一侧（services/desk + routers/desk，ADR-0089）。

纯函数（任务类型校验、状态机）单测；整条路用真实路由走：管理端加电脑 → 派任务 → 节点用令牌领活 → 上报步骤 →
R3 确认（同意 / 超时按拒绝）→ 交差；以及取消、重连放回队列、锁屏挂起 / 解锁恢复、超时清理、收件箱。
节点端请求故意不带 Origin：它认 Bearer 令牌，CSRF 守卫要放行。
"""
from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app.services.desk import machine, service as svc, store, task_types as TT


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    yield tmp_path


ORIGIN = "https://ops.example.test"


@pytest.fixture()
def admin(monkeypatch):
    import app.main as main
    from app.core import security as sec
    from app.main import app
    # 测试环境默认没配允许的来源（守卫等于没开）；这里开上，才验得到「节点端不带 Origin 也放行、别的写接口照拦」
    monkeypatch.setattr(main, "_ALLOWED", {ORIGIN})
    app.dependency_overrides[sec.require_admin] = lambda: "admin"
    app.dependency_overrides[sec.require_user] = lambda: "admin"
    try:
        yield TestClient(app, headers={"Origin": ORIGIN})
    finally:
        app.dependency_overrides.pop(sec.require_admin, None)
        app.dependency_overrides.pop(sec.require_user, None)


def _node_client(token: str) -> TestClient:
    from app.main import app
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})     # 不带 Origin


# ── 纯函数 ────────────────────────────────────────────────────────────────


def test_overview_keeps_pending_task_beyond_recent_page(admin):
    node_id, node = _add(admin)
    task = svc.create("desk.ping", {}, node_id=node_id)
    tid = task["id"]
    assert node.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == tid
    url = f"/api/desk-node/tasks/{tid}/report"
    assert node.post(url, json={"kind": "start"}).status_code == 200
    cid = node.post(url, json={"kind": "confirm", "body": {"summary": "核对步骤"}}).json()["confirm_id"]
    for _ in range(32):
        svc.create("desk.ping", {})
    data = admin.get("/api/desk").json()
    assert [c["id"] for c in data["confirms"]] == [cid]
    assert [t["node_id"] for t in data["tasks"] if t["id"] == tid] == [node_id]
    assert len(data["tasks"]) == len({t["id"] for t in data["tasks"]}) == 31
    assert admin.post(f"/api/desk/confirms/{cid}", json={"approve": False}).status_code == 200
    assert len(admin.get("/api/desk").json()["tasks"]) == 30


def test_only_registered_task_types_and_params_get_through():
    out = TT.clean("desk.goal", {"app": "lingxing", "goal": "查 B0TEST 的广告", "shell": "rm -rf /"})
    assert out == {"app": "lingxing", "goal": "查 B0TEST 的广告", "mode": "background", "max_steps": 40}
    for bad, match in [(("desk.exec", {"cmd": "x"}), "没有这种任务"), (("desk.goal", {"app": "lingxing"}), "缺参数"),
                       (("desk.goal", {"app": "notepad", "goal": "x"}), "不认识的应用"),
                       (("desk.goal", {"app": "lingxing", "goal": "x", "mode": "god"}), "模式"),
                       (("desk.goal", {"app": "lingxing", "goal": "x", "max_steps": "many"}), "int")]:
        with pytest.raises(TT.TaskTypeError, match=match):
            TT.clean(*bad)
    assert TT.clean("desk.goal", {"app": "lingxing", "goal": "x", "max_steps": 9999})["max_steps"] == 200


def test_state_machine():
    s = "queued"
    for ev, want in [("dispatch", "dispatched"), ("start", "running"), ("ask_confirm", "waiting_confirm"),
                     ("answered", "running"), ("finish_ok", "done")]:
        s = machine.step(s, ev)
        assert s == want
    with pytest.raises(machine.TransitionError):
        machine.step("done", "start")
    with pytest.raises(machine.TransitionError):
        machine.step("queued", "finish_ok")           # 没开跑不能报成功
    assert machine.step("waiting_confirm", "cancel") == "cancelled"
    assert machine.step("suspended", "resume") == "queued"
    with pytest.raises(machine.TransitionError):
        machine.step("cancelled", "cancel")


# ── 整条路 ────────────────────────────────────────────────────────────────

def _add(admin) -> tuple:
    r = admin.post("/api/desk/nodes", json={"name": "办公室电脑"}).json()
    assert r["token"].startswith("ivnode_") and r["node"]["online"] is False
    return r["node"]["id"], _node_client(r["token"])


def test_full_round_trip_with_a_confirmed_r3_step(admin):
    node_id, node = _add(admin)
    assert node.post("/api/desk-node/hello", json={"platform": "Windows 11", "version": "1.17.0",
                                                   "drivers": ["uia"], "apps": ["lingxing"]}).status_code == 200
    assert admin.get("/api/desk").json()["nodes"][0]["online"] is True

    t = admin.post("/api/desk/tasks", json={"type": "desk.goal", "params": {"app": "lingxing", "goal": "停到提交前"}}).json()
    assert t["status"] == "queued" and "领星" in t["title"]
    got = node.post("/api/desk-node/poll?wait=0").json()["task"]
    assert got["id"] == t["id"] and got["params"]["mode"] == "background"
    assert node.post("/api/desk-node/poll?wait=0").json()["task"] is None        # 同一件不会被领两次

    url = f"/api/desk-node/tasks/{t['id']}"
    assert node.post(f"{url}/report", json={"kind": "start"}).json()["cancel"] is False
    node.post(f"{url}/report", json={"kind": "step", "body": {"kind": "act", "line": "click #3", "ok": True,
                                                                "times": {"received": 1.0, "ended": 1.2}, "junk": "x"}})
    cid = node.post(f"{url}/report", json={"kind": "confirm", "body": {"summary": "点「提交」", "risk": "R3"}}).json()["confirm_id"]
    assert store.get_task(t["id"])["status"] == "waiting_confirm"
    items = svc.inbox_items()
    assert items and items[0]["kind"] == "desk_confirm" and "点「提交」" in items[0]["title"]

    assert node.post(f"{url}/confirms/{cid}/wait?wait=0").json()["decision"] is None   # 还没人点
    assert admin.post(f"/api/desk/confirms/{cid}", json={"approve": True}).json()["decision"] == "approve"
    assert node.post(f"{url}/confirms/{cid}/wait?wait=0").json()["decision"] == "approve"
    assert store.get_task(t["id"])["status"] == "running" and not svc.inbox_items()

    assert node.post(f"{url}/finish", json={"ok": True, "result": {"summary": "已停在提交前"}}).json()["status"] == "done"
    d = admin.get(f"/api/desk/tasks/{t['id']}").json()
    assert d["result"] == {"summary": "已停在提交前"}
    assert [s["line"] for s in d["steps"]] == ["click #3"] and "junk" not in d["steps"][0]


def test_confirm_timeout_means_no(admin, monkeypatch):
    _, node = _add(admin)
    t = admin.post("/api/desk/tasks", json={"type": "desk.goal", "params": {"app": "ads_console", "goal": "x"}}).json()
    node.post("/api/desk-node/poll?wait=0")
    url = f"/api/desk-node/tasks/{t['id']}"
    node.post(f"{url}/report", json={"kind": "start"})
    cid = node.post(f"{url}/report", json={"kind": "confirm", "body": {"summary": "发布", "timeout_s": 30}}).json()["confirm_id"]
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 31)
    assert node.post(f"{url}/confirms/{cid}/wait?wait=0").json()["decision"] == "timeout"
    assert admin.post(f"/api/desk/confirms/{cid}", json={"approve": True}).status_code == 409


def test_cancel_reaches_the_node_and_later_reports_are_refused(admin):
    _, node = _add(admin)
    t = admin.post("/api/desk/tasks", json={"type": "desk.inspect", "params": {"app": "seller_central"}}).json()
    node.post("/api/desk-node/poll?wait=0")
    url = f"/api/desk-node/tasks/{t['id']}"
    node.post(f"{url}/report", json={"kind": "start"})
    assert admin.post(f"/api/desk/tasks/{t['id']}/cancel").json()["status"] == "cancelled"
    assert node.post(f"{url}/report", json={"kind": "step", "body": {"line": "x"}}).json()["cancel"] is True
    assert node.post(f"{url}/finish", json={"ok": True}).json()["status"] == "cancelled"


def test_reconnect_requeues_unstarted_work_and_lock_suspends(admin):
    node_id, node = _add(admin)
    t = admin.post("/api/desk/tasks", json={"type": "desk.ping"}).json()
    node.post("/api/desk-node/poll?wait=0")
    node.post("/api/desk-node/hello", json={})                 # 领了没开跑就断了又连上
    assert store.get_task(t["id"])["status"] == "queued"

    node.post("/api/desk-node/poll?wait=0")
    url = f"/api/desk-node/tasks/{t['id']}"
    node.post(f"{url}/report", json={"kind": "start"})
    node.post(f"{url}/report", json={"kind": "suspend", "body": {"reason": "电脑锁屏了"}})
    assert store.get_task(t["id"])["status"] == "suspended"
    node.post("/api/desk-node/hello", json={"locked": True})   # 还锁着：不动
    assert store.get_task(t["id"])["status"] == "suspended"
    node.post("/api/desk-node/hello", json={"locked": False})  # 解锁：放回队列重新领
    assert store.get_task(t["id"])["status"] == "queued"


def test_tokens_are_per_node_and_revocable(admin):
    _, a = _add(admin)
    b_id, b = _add(admin)
    t = admin.post("/api/desk/tasks", json={"type": "desk.ping", "node_id": b_id}).json()
    assert a.post("/api/desk-node/poll?wait=0").json()["task"] is None      # 指定给 b 的，a 领不到
    assert b.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == t["id"]
    assert a.post(f"/api/desk-node/tasks/{t['id']}/report", json={"kind": "start"}).status_code == 404
    admin.delete(f"/api/desk/nodes/{b_id}")
    assert b.post("/api/desk-node/poll?wait=0").status_code == 401
    assert _node_client("ivmcp_whatever").post("/api/desk-node/poll?wait=0").status_code == 401


def test_sweep_expires_stale_work():
    node = store.add_node("x")["node"]
    queued = svc.create("desk.ping", {})["id"]
    running = svc.create("desk.ping", {}, node_id=node["id"])["id"]
    store.set_status(running, "queued", "dispatched", node_id=node["id"])
    store.set_status(running, "dispatched", "running")
    assert svc.sweep(now=time.time() + svc.ACTIVE_IDLE + 5) == 1               # 执行中半小时没动静
    assert store.get_task(running)["status"] == "expired"
    assert svc.sweep(now=time.time() + svc.QUEUE_TTL + 5) == 1                 # 排队一天没人领
    assert "一天" in store.get_task(queued)["error"]


def test_origin_guard_still_applies_to_everything_but_the_node_side(admin):
    from app.main import app
    bare = TestClient(app)                                         # 不带 Origin、不带令牌
    assert bare.post("/api/desk/tasks", json={"type": "desk.ping"}).status_code == 403
    assert bare.post("/api/desk-node/poll?wait=0").status_code == 401   # 放过了 CSRF 守卫，被令牌拦下


def test_admin_side_needs_login():
    from app.main import app
    assert TestClient(app).get("/api/desk").status_code in (401, 403)


def _waiting(admin):
    nid, node = _add(admin)
    t = svc.create("desk.goal", {"app": "lingxing", "goal": "查询"}, node_id=nid)
    assert node.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == t["id"]
    url = f"/api/desk-node/tasks/{t['id']}"
    assert node.post(url + "/report", json={"kind": "start"}).is_success
    cid = node.post(url + "/report", json={"kind": "confirm", "body": {"summary": "提交"}}).json()["confirm_id"]
    return nid, node, t["id"], url, cid


@pytest.mark.parametrize("event", ["cancel", "revoke", "reject", "timeout"])
def test_approval_cannot_outlive_task(admin, event):
    nid, node, tid, url, cid = _waiting(admin)
    if event == "cancel":
        svc.cancel(tid, "admin")
    elif event == "revoke":
        store.revoke_node(nid)
        with pytest.raises(svc.DeskError):
            svc.create("desk.ping", {}, node_id=nid)
    elif event == "reject":
        svc.decide(cid, False, "admin")
    else:
        svc.sweep(time.time() + 3601)
    assert machine.is_final(svc.detail(tid)["status"])
    assert not store.pending_confirms()
    assert admin.post("/api/desk/confirms/" + cid, json={"approve": True}).status_code == 409
    res = node.post(f"{url}/confirms/{cid}/wait?wait=0")
    assert res.status_code == 401 if event == "revoke" else res.json()["cancel"]


def test_grant_one_shot_and_no_orphan_on_bad_transition(admin):
    _, node, tid, url, cid = _waiting(admin)
    assert node.post(url + "/report", json={"kind": "confirm"}).status_code == 409
    assert len(store.pending_confirms()) == 1
    assert admin.post("/api/desk/confirms/" + cid, json={"approve": "true"}).status_code == 422
    svc.decide(cid, True, "admin")
    wait = f"{url}/confirms/{cid}/wait?wait=0"
    assert node.post(wait).json()["decision"] == "approve"
    assert node.post(wait).json()["cancel"]
    cid2 = node.post(url + "/report", json={"kind": "confirm"}).json()["confirm_id"]
    assert node.post(wait).json()["cancel"]
    assert svc.detail(tid)["status"] == "waiting_confirm"
    svc.decide(cid2, True, "admin")
    svc.sweep(time.time() + 3601)
    assert svc.detail(tid)["status"] == "expired"


def test_login_cannot_replay_a_partially_executed_task(admin):
    nid, node = _add(admin)
    t = svc.create("desk.goal", {"app": "lingxing", "goal": "查询"}, node_id=nid)
    node.post("/api/desk-node/poll?wait=0")
    url = f"/api/desk-node/tasks/{t['id']}/report"
    for data in [{"kind": "start"}, {"kind": "step", "body": {"kind": "intent"}},
                 {"kind": "suspend", "body": {"reason": "已锁屏"}}]:
        assert node.post(url, json=data).is_success
    for locked in (True, False):
        node.post("/api/desk-node/hello", json={"locked": locked})
    assert svc.detail(t["id"])["status"] == "failed"
    assert node.post("/api/desk-node/poll?wait=0").json()["task"] is None


def test_queue_selects_by_node_ability_and_lock(admin):
    nid, node = _add(admin)
    node.post("/api/desk-node/hello", json={"locked": True, "apps": ["lingxing"]})
    svc.create("desk.inspect", {"app": "seller_central"})
    inspect = svc.create("desk.inspect", {"app": "lingxing"})
    ping = svc.create("desk.ping", {})
    assert node.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == ping["id"]
    assert node.post("/api/desk-node/poll?wait=0").json()["task"] is None
    node.post("/api/desk-node/hello", json={"locked": False, "apps": ["lingxing"]})
    assert node.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == inspect["id"]


def test_dispatch_in_flight_after_node_revocation():
    n = store.add_node("x")["node"]
    svc.create("desk.ping", {})
    store.revoke_node(n["id"])
    with pytest.raises(svc.DeskError) as err:
        svc._claim(n)
    assert err.value.status == 401
    assert svc.tasks()[0]["status"] == "queued"


def test_declared_empty_permissions_are_not_wildcards(admin):
    _, node = _add(admin)
    svc.create("desk.inspect", {"app": "lingxing"})
    for hello in ({"apps": []}, {"types": []}):
        node.post("/api/desk-node/hello", json=hello)
        assert node.post("/api/desk-node/poll?wait=0").json()["task"] is None
    assert admin.post("/api/desk/tasks", json={"type": "desk.form", "params": {}}).status_code == 403


def test_older_hello_cannot_expand_an_explicit_deny_or_unlock(admin):
    _, node = _add(admin)
    task = svc.create("desk.inspect", {"app": "lingxing"})
    for info in ({"apps": [], "locked": True}, {}, {"locked": False}):
        assert node.post("/api/desk-node/hello", json=info).is_success
        assert node.post("/api/desk-node/poll?wait=0").json()["task"] is None
    assert store.get_task(task["id"])["status"] == "queued"
    assert node.post("/api/desk-node/hello", json={"apps": ["lingxing"]}).is_success
    assert node.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == task["id"]


@pytest.mark.parametrize("state", ["scope_removed", "expired", "old_node"])
def test_member_task_cannot_be_reissued_outside_current_scope(admin, state):
    nid, node = _add(admin)
    kind = "member.sellersprite"
    hello = {"types": [kind], "member_scopes": ["sellersprite:asin:US"]}
    assert node.post("/api/desk-node/hello", json=hello).is_success
    params = {"query": "B0ABC01234", "site": "US", "kind": "asin", "expires": int(time.time()) + 300}
    t = svc.create(kind, params, node_id=nid)
    assert node.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == t["id"]
    if state == "expired":
        import json
        with store._conn() as db:
            db.execute("UPDATE tasks SET params=? WHERE id=?", (json.dumps(dict(params, expires=1)), t["id"]))
    elif state == "scope_removed":
        hello["member_scopes"] = ["sellersprite:asin:CA"]
    else:
        hello = {}
    assert node.post("/api/desk-node/hello", json=hello).is_success
    assert node.post("/api/desk-node/poll?wait=0").json()["task"] is None
    assert store.get_task(t["id"])["status"] in ("cancelled", "expired")
    assert node.post(f"/api/desk-node/tasks/{t['id']}/report", json={"kind": "start"}).json()["cancel"]


def test_revoked_stale_wait_must_not_refresh_last_seen(admin):
    nid, _, tid, _, cid = _waiting(admin)
    stale = store.get_node(nid)
    assert store.revoke_node(nid)
    with pytest.raises(svc.DeskError) as err:
        asyncio.run(svc.wait_confirm(stale, tid, cid, 0))
    assert err.value.status == 401
    assert store.get_node(nid)["last_seen"] == stale["last_seen"]
    assert store.get_task(tid)["status"] == "cancelled"


def test_member_reply_after_expiry_cannot_publish_result(admin, monkeypatch):
    nid, node = _add(admin)
    kind = "member.sellersprite"
    hello = {"types": [kind], "member_scopes": ["sellersprite:keyword:US"]}
    assert node.post("/api/desk-node/hello", json=hello).is_success
    expires = int(time.time()) + 60
    params = {"query": "lamp", "site": "US", "kind": "keyword", "expires": expires}
    task = svc.create(kind, params, node_id=nid)
    assert node.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == task["id"]
    url = f"/api/desk-node/tasks/{task['id']}"
    assert node.post(url + "/report", json={"kind": "start"}).json()["cancel"] is False
    monkeypatch.setattr(time, "time", lambda: expires)
    answer = node.post(url + "/finish", json={"ok": True, "result": {"summary": "late"}})
    assert answer.json()["status"] == "expired"
    assert store.get_task(task["id"])["result"] is None


@pytest.mark.parametrize("restriction", [{"apps": []}, {"types": []}, {"locked": True}])
def test_reconnect_cannot_claim_an_approval_after_scopes_change(admin, restriction):
    _, node, tid, url, cid = _waiting(admin)
    svc.decide(cid, True, "admin")
    assert node.post("/api/desk-node/hello", json=restriction).is_success
    answer = node.post(f"{url}/confirms/{cid}/wait?wait=0").json()
    assert answer["cancel"] and answer["decision"] != "approve"
    assert store.get_task(tid)["status"] == "cancelled"
    assert store.get_confirm(cid)["decision"] == "approve"


@pytest.mark.parametrize("restriction", [{"apps": []}, {"types": []}, {"locked": True}, {}])
def test_running_reconnect_rechecks_authority_before_another_confirmation(admin, restriction):
    nid, node = _add(admin)
    initial = {"apps": ["lingxing"], "types": ["desk.goal"], "locked": False}
    assert node.post("/api/desk-node/hello", json=initial).is_success
    task = svc.create("desk.goal", {"app": "lingxing", "goal": "只读演练"}, node_id=nid)
    assert node.post("/api/desk-node/poll?wait=0").json()["task"]["id"] == task["id"]
    url = f"/api/desk-node/tasks/{task['id']}"
    assert not node.post(url + "/report", json={"kind": "start"}).json()["cancel"]
    # Isolate each restriction. The last variant is an older client omitting all capability fields.
    hello = dict(initial, **restriction) if restriction else {}
    assert node.post("/api/desk-node/hello", json=hello).is_success
    assert node.post(url + "/report", json={"kind": "confirm"}).json()["cancel"]
    assert not store.history(task["id"])
    assert node.post(url + "/finish", json={"ok": True}).json()["status"] == "cancelled"
    assert node.post("/api/desk-node/hello", json=initial).is_success
    assert node.post("/api/desk-node/poll?wait=0").json()["task"] is None
