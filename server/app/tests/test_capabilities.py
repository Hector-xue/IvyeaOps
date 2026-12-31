"""任务台能力：覆盖守卫、权限矩阵、审批凭据、结果分页、进程内调用。

权限这一组是"先红后绿"的：在改造前的代码上，只读档能直接执行写操作、目录接口一坏
审批就被跳过、点一次「同类都批准」等于放行全部写类能力 —— 三条都真实发生过。
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import ivyea_ops_tools as ops
from app.services.capabilities import grants, invoke as inv, policy, registry, results, table, tasks


def run(coro):
    """不用 asyncio.run：它收尾会把主线程的事件循环清空，别的测试文件就拿不到循环了。"""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


ADMIN = {"id": "admin", "role": "admin", "email": "admin", "permissions": []}


@pytest.fixture(scope="module")
def app():
    # 3.9 下 asyncio.Lock() 在 import 时就要一个当前循环，而别的测试用过 asyncio.run 之后
    # 主线程是没有循环的 —— 补一个，免得结果取决于谁先跑
    asyncio.set_event_loop(asyncio.new_event_loop())
    from app.main import app as real
    registry.set_app(real)
    return real


@pytest.fixture(autouse=True)
def _clean():
    grants.reset_for_tests()
    yield
    grants.reset_for_tests()


def _ctx(mode, principal=None, jti="j1"):
    return ops.BridgeContext(principal=principal or ADMIN, mode=mode, jti=jti)


def call(name, args=None, **kw):
    return run(ops.call_tool(name, args or {}, **kw))


# ── 守卫：板块加了接口，任务台必须跟上 ──────────────────────────────────────

def test_every_business_route_is_registered(app):
    missing = [f"{m} {route.path}" for m, route, _ in registry.business_routes(app)
               if (m, route.path) not in table.NOTES]
    assert not missing, "这些接口没在 capabilities/table.py 登记（名字、风险级别、说明）：" + "\n".join(missing)


def test_no_stale_rows_in_table(app):
    live = {(m, route.path) for m, route, _ in registry.business_routes(app)}
    stale = [f"{m} {p}" for m, p in table.NOTES if (m, p) not in live]
    assert not stale, "能力表里这些接口已经不存在：" + "\n".join(stale)


def test_legacy_references_and_risks_are_complete():
    names = {t.name for t in ops.TOOLS}
    assert names == set(table.LEGACY_RISK), names ^ set(table.LEGACY_RISK)
    assert {n.legacy for n in table.NOTES.values() if n.legacy} <= names


def test_coverage_of_workbench_functions(app):
    real = [n for n in table.NOTES.values() if n.risk != "X"]
    usable = [n for n in real if n.risk != "R4"]
    # 签发凭据、关键批准和人工对账必须拒绝 Agent。逐个锁定，原有能力的覆盖门槛不变。
    human_only = {"digital.install", "digital.launch", "digital.decide",
                  "desk.add_node", "desk.decide", "listing.publish_confirm", "listing.publish_reconcile",
                  "lingxing.launch_submit", "lingxing.launch_reconcile", "lingxing.rule_config", "lingxing.ad_reconcile",
                  "data_sources.member_grant", "data_sources.member_query",
                  "data_sources.web_window", "data_sources.web_receipt", "data_sources.member_login",
                  "data_sources.member_cap", "data_sources.web_refresh", "data_sources.local_import",
                  "data_sources.local_review", "data_sources.local_task_update", "data_sources.local_sync",
                  "data_sources.reports", "data_sources.report_upload", "data_sources.report_command",
                  "data_sources.report_file", "data_sources.member_h10", "digital.schedule",
                  "shopping.settings", "shopping.configure", "shopping.check", "shopping.tasks", "shopping.save",
                  "shopping.run", "shopping.stop", "shopping.questions", "shopping.changes", "shopping.sample"}
    assert {n.name for n in real if n.risk == "R4" and n.name in human_only} == human_only
    assert len(usable) / (len(real) - len(human_only)) >= 0.93
    for n in real:
        if n.risk == "R4":
            assert len(n.description) >= 4, f"{n.name} 不开放，必须写明理由"


def test_every_capability_has_usable_schema(app):
    caps = registry.capabilities()
    assert len(caps) > 240
    for c in caps.values():
        props = c.parameters["properties"]
        assert set(c.parameters["required"]) <= set(props), c.name
        assert "$ref" not in json.dumps(c.parameters), c.name
        for p in c.path_params:
            assert p in c.parameters["required"], (c.name, p)


# ── 权限矩阵 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("risk,mode,want", [
    (r, m, w) for m, row in {
        "none": ("allow", "allow", "deny", "deny", "deny"),
        "scheduled": ("allow", "allow", "deny", "deny", "deny"),
        "remote": ("allow", "allow", "ask", "ask", "deny"),
        "auto": ("allow", "allow", "allow", "ask", "deny"),
        "user": ("allow", "allow", "allow", "deny", "deny"),
        "没见过的档位": ("deny",) * 5,
    }.items() for r, w in zip(("R0", "R1", "R2", "R3", "R4"), row)
])
def test_policy_matrix(risk, mode, want):
    assert policy.decide(risk, mode) == want


def test_unknown_tool_is_r4():
    assert ops.risk_of("没有这个工具") == "R4"


@pytest.mark.parametrize("payload,mode", [
    ({}, "none"), ({"plan_mode": True, "approval": "auto"}, "none"),
    ({"plan_mode": False}, "none"), ({"plan_mode": False, "approval": "remote"}, "remote"),
    ({"plan_mode": False, "approval": "auto"}, "auto"),
    ({"plan_mode": False, "approval": "user"}, "none"), ({"plan_mode": False, "approval": "x"}, "none"),
])
def test_token_mode_follows_approval(payload, mode):
    assert ops.mode_from_payload(payload) == mode
    assert ops.bridge_context(ops.issue_bridge_token(ops.mode_from_payload(payload), ADMIN)).mode == mode


def test_token_can_never_claim_user_mode():
    assert ops.bridge_context(ops.issue_bridge_token("user", ADMIN)).mode == "none"


def test_old_token_without_mode_is_readonly():
    tok = ops._serializer.dumps({"principal": ADMIN, "iat": 1})
    assert ops.bridge_context(tok).mode == "none"


@pytest.fixture()
def spy(monkeypatch):
    """把写类老工具换成探针，看它到底有没有被执行。"""
    ran = []

    def _swap(name):
        tool = ops._TOOL_BY_NAME[name]
        import dataclasses
        monkeypatch.setitem(ops._TOOL_BY_NAME, name,
                            dataclasses.replace(tool, handler=lambda a: ran.append((name, a)) or {"done": 1}))
    for n in ("lingxing_operate", "lingxing_operate_enable", "lingxing_operate_disable", "home_add_watch"):
        _swap(n)
    return ran


@pytest.mark.parametrize("mode", ["none", "scheduled"])
def test_readonly_and_unattended_never_write(spy, mode):
    res = call("lingxing_operate", {"op_type": "x"}, ctx=_ctx(mode))
    assert res["error"] == "not_allowed" and not spy


@pytest.mark.parametrize("mode", ["none", "scheduled", "remote", "auto"])
def test_write_master_switch_is_never_reachable(spy, mode):
    assert call("lingxing_operate_enable", {}, ctx=_ctx(mode))["error"] == "not_allowed"
    assert not spy


def test_remote_without_grant_is_refused(spy):
    assert call("lingxing_operate", {"op_type": "x"}, ctx=_ctx("remote"))["error"] == "approval_required"
    assert call("lingxing_operate", {"op_type": "x"}, ctx=_ctx("remote"), grant="瞎编的")["error"] == "approval_required"
    assert not spy


def _grant(name, args, ctx, choice="approve", owner="admin"):
    prep = ops.prepare_call(name, args, ctx)
    assert prep["decision"] == "ask"
    grants.decide(prep["grant_id"], owner, choice)
    return prep["grant_id"]


def test_approved_grant_runs_exactly_once(spy):
    ctx, args = _ctx("remote"), {"op_type": "x", "value": 9}
    g = _grant("lingxing_operate", args, ctx)
    assert call("lingxing_operate", args, ctx=ctx, grant=g)["ok"]
    assert call("lingxing_operate", args, ctx=ctx, grant=g)["error"] == "approval_required"
    assert len(spy) == 1


@pytest.mark.parametrize("change", ["args", "tool", "turn", "denied", "other_user"])
def test_grant_is_bound_to_what_was_approved(spy, change):
    ctx, args = _ctx("remote"), {"op_type": "x", "value": 9}
    g = _grant("lingxing_operate", args, ctx,
               choice="deny" if change == "denied" else "approve",
               owner="别人" if change == "other_user" else "admin")
    name, use, c = "lingxing_operate", dict(args), ctx
    if change == "args":
        use["value"] = 9999
    elif change == "tool":
        name, use = "home_add_watch", args
    elif change == "turn":
        c = _ctx("remote", jti="另一轮")
    assert call(name, use, ctx=c, grant=g)["error"] == "approval_required"
    assert not spy


def test_session_choice_only_covers_the_same_tool(spy):
    ctx = _ctx("remote")
    g = _grant("lingxing_operate_disable", {}, ctx, choice="session")
    assert call("lingxing_operate_disable", {}, ctx=ctx, grant=g)["ok"]
    assert call("lingxing_operate_disable", {}, ctx=ctx)["ok"]                     # 同一个：放行
    assert call("lingxing_operate", {"op_type": "x"}, ctx=ctx)["error"] == "approval_required"
    assert call("lingxing_operate_disable", {}, ctx=_ctx("remote", jti="j2"))["error"] == "approval_required"


def test_external_actions_ask_even_in_auto_and_never_offer_session(app):
    ctx = _ctx("auto")
    prep = ops.prepare_call("mail.send", {"mid": "1", "text": "hi"}, ctx)
    assert prep["decision"] == "ask" and prep["allow_session"] is False
    grants.decide(prep["grant_id"], "admin", "session")
    assert not grants.session_allowed(ctx.jti, "mail.send")


def test_preview_masks_secrets(app):
    prep = ops.prepare_call("skill_market.install",
                            {"slug": "a", "version": "1", "confirm_token": "TOPSECRET"}, _ctx("remote"))
    assert "TOPSECRET" not in prep["preview"] and "***" in prep["preview"]


def test_release_kills_the_token():
    tok = ops.issue_bridge_token("auto", ADMIN)
    ctx = ops.bridge_context(tok)
    grants.revoke(ctx.jti)
    with pytest.raises(Exception) as e:
        ops.bridge_context(tok)
    assert "收回" in str(e.value.detail)


def test_token_outlives_fifteen_minutes(monkeypatch):
    import itsdangerous.timed as t
    import time as _t
    tok = ops.issue_bridge_token("none", ADMIN)
    real = _t.time
    monkeypatch.setattr(t.time, "time", lambda: real() + 3600)
    assert ops.bridge_context(tok).mode == "none"


# ── 目录与检索 ──────────────────────────────────────────────────────────────

def test_catalog_has_no_duplicates_and_hides_r4(app):
    rows = ops.list_tools(principal=ADMIN)["tools"]
    names = [r["name"] for r in rows]
    assert len(names) == len(set(names))
    assert all(r["risk"] != "R4" for r in rows)
    assert "lingxing_operate_enable" not in names and "settings.get" not in names


@pytest.mark.parametrize("query,expect", [
    ("买家来信 回复", "mail."), ("翻译图片", "image_translate.translate"), ("每天定时跑", "schedules.create"),
    ("库存 补货", "store_inventory"), ("关键词 监控", "home.add_keyword"), ("知识库 入库 网页", "brain.ingest_url"),
    ("优惠券 倒计时", "cockpit.promotions"), ("广告 预算 领星 campaign budget", "lingxing_operate"),
    ("差评 分析", "analysis.reviews"), ("使用手册", "help.doc"),
])
def test_search_finds_the_right_capability(app, query, expect):
    top = [r["name"] for r in ops.list_tools(query=query, principal=ADMIN, limit=10)["tools"]]
    assert any(n.startswith(expect) for n in top), top


def test_ordinary_user_sees_open_boards(app):
    user = {"id": 7, "role": "user", "email": "u@x.com", "permissions": ["listing"]}
    mods = set(ops.list_tools(principal=user)["modules"])
    assert {"home", "listing", "market", "inbox", "asin"} <= mods
    assert not {"mail", "bi", "lingxing", "cockpit", "hub_settings"} & mods


def test_missing_tool_suggests_similar(app):
    res = call("mail.sendd", {}, ctx=_ctx("auto"))
    assert res["error"] == "tool_not_found" and "mail.send" in res["similar"]


# ── 进程内调用 ──────────────────────────────────────────────────────────────

@pytest.fixture()
def users(app):
    from app.core import users as us
    us.init_db()
    u = next((x for x in us.list_users() if x["email"] == "op@example.com"), None)
    u = u or us.create_user("op@example.com", "Passw0rd!x")
    us.set_status(u["id"], "active")
    us.set_permissions(u["id"], "运营专员", ["listing"])
    return {"id": u["id"], "role": "user", "email": "op@example.com", "permissions": ["listing"]}


def test_invoke_goes_through_real_auth(app, users):
    cap = registry.get("bi.status")
    with pytest.raises(inv.InvokeError) as e:
        run(inv.invoke(cap, {}, users))
    assert e.value.status == 403
    assert isinstance(run(inv.invoke(registry.get("listing.projects"), {}, users)), (dict, list))
    assert run(inv.invoke(cap, {}, ADMIN))


def test_forged_admin_role_is_ignored(app, users):
    forged = {**users, "role": "admin", "permissions": ["bi"]}
    with pytest.raises(inv.InvokeError) as e:
        run(inv.invoke(registry.get("bi.status"), {}, forged))
    assert e.value.status == 403


def test_permission_revoked_mid_turn_takes_effect(app, users):
    from app.core import users as us
    us.set_permissions(users["id"], "", [])
    with pytest.raises(inv.InvokeError) as e:
        run(inv.invoke(registry.get("listing.projects"), {}, users))
    assert e.value.status == 403


def test_write_passes_csrf_and_lands(app):
    cap = registry.get("home.add_watch")
    run(inv.invoke(cap, {"asin": "B0TESTTEST", "marketplace": "US"}, ADMIN))
    rows = run(inv.invoke(registry.get("home.watch"), {}, ADMIN))
    assert "B0TESTTEST" in json.dumps(rows)


@pytest.mark.parametrize("args,needle", [
    ({}, "缺必填"), ({"mid": "a/b", "text": "x"}, "不能包含"),
    ({"mid": "..", "text": "x"}, "不合法"), ({"mid": "1", "text": "x", "to": "y"}, "没有这些参数"),
])
def test_bad_arguments_are_reported_not_dropped(app, args, needle):
    with pytest.raises(inv.InvokeError) as e:
        inv.build_request(registry.get("mail.send"), args)
    assert needle in str(e.value.detail)


def test_path_parameter_is_quoted(app):
    req = inv.build_request(registry.get("mail.get"), {"mid": "a?x=1#y"})
    assert "?" not in req["url"] and "#" not in req["url"]


def test_colliding_body_goes_under_body(app):
    cap = registry.get("skill.snapshot_restore")
    req = inv.build_request(cap, {"snapshot_id": "s1", **(
        {"body": {"name": "n"}} if cap.body_is_raw else {"name": "n"})})
    assert req["json"] == {"name": "n"}


def _mini():
    mini = FastAPI()

    @mini.get("/api/x/file")
    def f():
        from fastapi import Response
        return Response(b"\x89PNG", media_type="image/png")

    @mini.get("/api/x/sse")
    def s():
        from fastapi.responses import StreamingResponse
        return StreamingResponse(iter(["data: {\"type\":\"chunk\",\"text\":\"你\"}\n\n",
                                       "data: {\"type\":\"chunk\",\"text\":\"好\"}\n\n",
                                       "event: done\ndata: {\"id\":\"r1\",\"elapsed\":1}\n\n"]),
                                 media_type="text/event-stream")

    @mini.get("/api/x/boom")
    def b():
        raise RuntimeError("炸了")
    return mini


def _cap(path):
    return registry.Capability("x.y", "help", "t", "d", "R0", "GET", path,
                               {"type": "object", "properties": {}, "required": []})


def test_responses_are_shaped_for_the_model(app):
    registry.set_app(_mini())
    try:
        out = run(inv.invoke(_cap("/api/x/file"), {}, ADMIN))
        assert out["download"] == "/api/x/file" and out["bytes"] == 4
        out = run(inv.invoke(_cap("/api/x/sse"), {}, ADMIN))
        assert out["text"] == "你好" and out["result"]["id"] == "r1"
        with pytest.raises(inv.InvokeError) as e:
            run(inv.invoke(_cap("/api/x/boom"), {}, ADMIN))
        assert e.value.status == 500
    finally:
        registry.set_app(app)


def test_upload_is_confined_to_bound_workspaces(app, tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "a.csv").write_text("x", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("s", encoding="utf-8")
    from app.services import agent_context
    monkeypatch.setattr(agent_context, "bound_workspace_roots", lambda: [root.resolve()])
    assert inv._read_file(str(root / "a.csv"))[1] == b"x"
    for bad in (str(secret), str(root / ".." / "secret.txt"), "/etc/passwd",
                "/api/assistant/session-file/../../x"):
        with pytest.raises(inv.InvokeError):
            inv._read_file(bad)
    link = root / "link"
    try:
        link.symlink_to(secret)
    except OSError:
        return
    with pytest.raises(inv.InvokeError):
        inv._read_file(str(link))


def test_sse_error_surfaces():
    out = inv.parse_sse("event: error\ndata: {\"error\":\"余额不足\"}\n\n")
    assert out["errors"] == ["余额不足"]


# ── 回归：具体的老故障 ──────────────────────────────────────────────────────

def test_skill_tools_list_runs(app):
    res = call("skill_tools_list", {"limit": 2}, ctx=_ctx("none"))
    assert res["ok"], res


def test_operate_maps_value_state_reason(monkeypatch):
    from app.services import lingxing_console as lingxing
    seen = {}

    async def fake(t):
        seen.update(t.model_dump())
        return {"id": ""}
    monkeypatch.setattr(lingxing, "operate_manual", fake)
    run(ops._lingxing_operate({"op_type": "campaign_budget", "sid": 1, "target_id": "c",
                                       "value": 12.5, "reason": "超支"}))
    assert seen["new_value"] == 12.5 and seen["rationale"] == "超支"


def test_lingxing_token_is_bound_to_credentials(monkeypatch, tmp_path):
    from app.services import lingxing_openapi as lo
    monkeypatch.setattr(lo, "_token_path", lambda acct=None: tmp_path / "t.json")
    cur = {"id": "A"}
    monkeypatch.setattr(lo, "_appid", lambda acct=None: cur["id"])
    monkeypatch.setattr(lo, "_secret", lambda acct=None: "s")
    lo._save_token({"access_token": "旧"})
    assert lo._load_token()["access_token"] == "旧"
    cur["id"] = "B"
    assert lo._load_token() == {}


# ── 结果分页 ────────────────────────────────────────────────────────────────

def test_small_result_is_untouched(tmp_path):
    v = {"a": [1, 2, 3]}
    assert results.shape("u", v) == (v, {})


@pytest.mark.parametrize("value,path", [
    ({"meta": {"k": 1}, "rows": [{"i": i, "t": "字" * 50} for i in range(2000)]}, "rows"),
    ([{"i": i, "t": "字" * 50} for i in range(2000)], ""),
    ({"data": {"list": [{"i": i, "t": "字" * 50} for i in range(2000)]}}, "data.list"),
])
def test_big_result_pages_back_losslessly(value, path):
    shaped, more = results.shape("u", value)
    json.loads(json.dumps(shaped, ensure_ascii=False))
    assert len(json.dumps(shaped, ensure_ascii=False)) <= results.INLINE_CHARS * 1.1
    assert more["path"] == path and more["total_rows"] == 2000 > more["shown_rows"] > 0
    got, off = [], 0
    while off is not None:
        page = results.read("u", more["result_id"], path=path, offset=off)
        got += page["rows"]
        off = page["next_offset"]
    assert [r["i"] for r in got] == list(range(2000))


def test_result_filter_and_isolation():
    _, more = results.shape("u", [{"i": i, "t": "x" * 100} for i in range(1000)])
    assert results.read("u", more["result_id"], query='"i": 777')["total_rows"] == 1
    for who, rid in (("别人", more["result_id"]), ("u", "../../etc"), ("u", "0" * 24)):
        with pytest.raises(ValueError):
            results.read(who, rid)


def test_long_text_pages_back(tmp_path):
    text = "报告" * 40000
    shown, more = results.shape("u", text)
    out, off = "", 0
    while off is not None:
        p = results.read("u", more["result_id"], offset=off)
        out += p["text"]
        off = p["next_offset"]
    assert out == text and len(shown) == results.INLINE_CHARS


# ── 长任务 ──────────────────────────────────────────────────────────────────

def test_slow_call_returns_task_then_result():
    async def go():
        async def slow():
            await asyncio.sleep(0.05)
            return {"ok": True, "result": 42}
        first = await tasks.run("u", slow(), 0.0)
        assert first["pending"]
        assert (await tasks.collect("别人", first["task_id"], 0))["error"] == "task_not_found"
        res = await tasks.collect("u", first["task_id"], 5)
        assert res["result"] == 42
        assert (await tasks.collect("u", first["task_id"], 0))["error"] == "task_not_found"
    run(go())


# ── 桥的 HTTP 面 ────────────────────────────────────────────────────────────

def test_bridge_http_flow(app, spy):
    c = TestClient(app)
    tok = {"Authorization": "Bearer " + ops.issue_bridge_token("remote", ADMIN)}
    base = "/api/ivyea-agent-bridge"
    assert c.post(base + "/tools", json={"brief": True, "limit": 5}, headers=tok).json()["total"] > 100
    args = {"op_type": "x"}
    prep = c.post(base + "/prepare", json={"name": "lingxing_operate", "arguments": args}, headers=tok).json()
    assert c.post(base + "/call", json={"name": "lingxing_operate", "arguments": args,
                                        "grant": prep["grant_id"]}, headers=tok).json()["error"] == "approval_required"
    assert not spy
    prep = c.post(base + "/prepare", json={"name": "lingxing_operate", "arguments": args}, headers=tok).json()
    grants.decide(prep["grant_id"], "admin", "approve")
    assert c.post(base + "/call", json={"name": "lingxing_operate", "arguments": args,
                                        "grant": prep["grant_id"], "wait": 5}, headers=tok).json()["ok"]
    assert c.post(base + "/release", json={}, headers=tok).json()["ok"]
    assert c.post(base + "/tools", json={}, headers=tok).status_code == 401
    assert c.post(base + "/tools", json={}).status_code == 401


def test_scheduled_task_gets_readonly_bridge(monkeypatch):
    from app.services import ivyea_agent_service as svc, schedules as sc
    sent = {}
    monkeypatch.setattr(svc, "ensure_available", lambda: {"available": True})
    monkeypatch.setattr(svc, "chat_stream", lambda p: sent.update(p) or [b'event: final\ndata: {"text": "ok"}\n\n'])
    sc.init_db() if hasattr(sc, "init_db") else None
    monkeypatch.setattr(sc, "_start_run", lambda *a: "r")
    monkeypatch.setattr(sc, "_finish_run", lambda *a, **k: None)
    monkeypatch.setattr(sc, "list_runs", lambda *a, **k: [{"id": "r"}])
    try:
        sc.run_task_now({"id": "t", "principal": "admin", "role": "admin", "prompt": "看看"})
    except Exception as exc:  # 收尾写库在没建表的测试库里会失败，与本用例无关
        assert "scheduled_tasks" in str(exc)
    ctx = ops.bridge_context(sent["ops_bridge"]["token"])
    assert ctx.mode == "scheduled" and sent["ops_bridge"]["base_url"].startswith("http://127.0.0.1:")


def test_base_url_uses_loopback_for_local_agent(monkeypatch):
    from app.routers import ivyea_agent as r
    monkeypatch.delenv("IVYEA_OPS_BRIDGE_URL", raising=False)

    class Req:
        scope = {"server": ("127.0.0.1", 8001)}
        base_url = "https://ops.example.com/"
    monkeypatch.setattr(r.svc, "is_loopback", lambda: True)
    assert r._bridge_base_url(Req()) == "http://127.0.0.1:8001/api/ivyea-agent-bridge"
    monkeypatch.setattr(r.svc, "is_loopback", lambda: False)
    assert r._bridge_base_url(Req()) == "https://ops.example.com/api/ivyea-agent-bridge"




# ── 结果卡片 ────────────────────────────────────────────────────────────────

from app.services.capabilities import cards  # noqa: E402
from app.core.errors import ServiceError


def _card(value, board="bi"):
    return cards.build("x", "标题", board, "/bi", value)


def test_daily_series_becomes_a_line_sorted_by_day():
    rows = [{"day": f"2026-11-{d:02d}", "amount": d * 10.0, "spend": 1.5, "acos": 0.12} for d in (3, 1, 2, 4)]
    c = _card({"currency": "USD", "total": {"amount": 1}, "series": rows, "movers": [{"k": 1}, {"k": 2}]})
    assert c["chart"] == {"type": "line", "x": "day", "y": ["amount", "spend"]}
    assert [r["day"] for r in c["rows"]] == [f"2026-11-{d:02d}" for d in (1, 2, 3, 4)]
    assert {x["key"]: x["fmt"] for x in c["columns"]}["acos"] == "pct"


def test_same_day_twice_is_not_a_single_line():
    rows = [{"day": "2026-11-01", "store": s, "amount": 1.0} for s in "abc"]
    c = _card({"series": rows})
    assert c["chart"] is None or c["chart"]["type"] == "bar"


def test_ranking_becomes_bars_and_keeps_total():
    c = _card({"rows": [{"asin": f"B0{i:08d}", "amount": float(i), "currency": "USD"} for i in range(100)]})
    assert c["chart"]["type"] == "bar" and c["total"] == 100 and len(c["rows"]) == cards.MAX_ROWS and c["currency"] == "USD"


@pytest.mark.parametrize("board", ["bi", "store_insights"])
def test_money_without_declared_unit_has_table_but_no_shared_axis(board):
    if board == "bi":
        rows = [{"day": f"2026-11-{d:02d}", "amount": d * 10.0, "spend": 1.5, "acos": 0.12} for d in (3, 1, 2, 4)]
        c = _card({"total": {"amount": 1}, "series": rows, "movers": [{"k": 1}, {"k": 2}]})
    else:
        rows = [{"store": "UK", "asin": "B01", "sales": 10.0, "profit": 1.0},
                {"store": "UK", "asin": "B02", "sales": 20.0, "profit": -2.0}]
        c = _card({"rows": rows}, board)
    assert c["currency"] == "" and c["chart"] is None
    assert len(c["rows"]) == len(rows) and all(r["currency"] == "待核实" for r in c["rows"])
    key = "amount" if board == "bi" else "profit"
    assert [r[key] for r in c["rows"]] == [r[key] for r in rows]


def test_money_in_different_currencies_is_never_on_one_axis():
    rows = [{"store": s, "sales": 10.0, "orders": 3, "currency": cur} for s, cur in (("UK", "GBP"), ("DE", "EUR"), ("JP", "JPY"))]
    c = _card({"rows": rows}, "store_insights")
    assert c["currency"] == "" and c["chart"]["y"] == ["orders"]
    assert all(r["currency"] for r in c["rows"])


@pytest.mark.parametrize("value", [
    {}, [], "文本", {"rows": []}, {"rows": [{"asin": "B0"}]}, {"rows": [{"secret_field": 1, "x": 2}, {"secret_field": 3, "x": 4}]},
    {"rows": [{"amount": "不是数字", "asin": "a"}, {"amount": 2, "asin": "b"}]}, None, 5])
def test_unclear_data_draws_nothing_or_only_known_columns(value):
    c = _card(value)
    assert c is None or {x["key"] for x in c["columns"]} <= set(cards.FIELDS)


def test_unknown_fields_never_leak_into_the_card():
    c = _card({"rows": [{"asin": "a", "amount": 1.0, "api_key": "sk-x"}, {"asin": "b", "amount": 2.0, "api_key": "sk-y"}]})
    assert "sk-" not in json.dumps(c)


@pytest.mark.parametrize("bad", ["javascript:alert(1)", "http://insecure/x.png", "//evil/x.png"])
def test_unsafe_images_drop_the_column(bad):
    c = _card({"rows": [{"asin": "a", "image": bad, "amount": 1.0}, {"asin": "b", "image": bad, "amount": 2.0}]})
    assert "image" not in {x["key"] for x in c["columns"]}


def test_config_like_boards_have_no_card():
    assert _card({"rows": [{"name": "a", "status": "b"}, {"name": "c", "status": "d"}]}, "skill") is None


def test_nested_metrics_are_lifted():
    c = _card([{"asin": "a", "metrics": {"price": 9.9, "bsr": 12}}, {"asin": "b", "metrics": {"price": 8.0, "bsr": 3}}], "home")
    assert {"price", "bsr"} <= {x["key"] for x in c["columns"]}


def test_card_travels_with_the_call_but_not_inside_the_result(app, monkeypatch):
    import dataclasses
    rows = [{"asin": f"B{i}", "amount": float(i)} for i in range(5)]
    monkeypatch.setitem(ops._TOOL_BY_NAME, "bi_query",
                        dataclasses.replace(ops._TOOL_BY_NAME["bi_query"], handler=lambda a: {"rows": rows}))
    res = call("bi_query", {}, ctx=_ctx("none"))
    assert res["card"]["page"] == "/bi" and "card" not in res["result"]


def test_rewind_route_checks_ownership_and_passes_conflicts_through(monkeypatch):
    from fastapi import HTTPException
    from app.routers import ivyea_agent as r
    monkeypatch.setattr(r.console_sessions, "can_access", lambda sid, p, a: sid == "mine")
    info = {"id": "admin", "role": "admin", "email": "admin"}
    with pytest.raises((HTTPException, ServiceError)) as e:
        r.chat_rewind(r.ChatRewindBody(session_id="theirs", turn=0), info)
    assert e.value.status_code == 403
    err = r.svc.IvyeaAgentError("HTTP 409")
    err.payload = {"ok": False, "error": "conflict", "detail": "有文件被改过"}

    def boom(_p):
        raise err
    monkeypatch.setattr(r.svc, "chat_rewind", boom)
    assert r.chat_rewind(r.ChatRewindBody(session_id="mine", turn=0), info)["error"] == "conflict"


def test_bar_label_skips_a_column_that_is_the_same_on_every_row():
    from app.services.capabilities import cards
    c = cards.build("store_profit", "利润", "store_insights", "/store", {"currency": "GBP", "rows": [
        {"store": "UK", "asin": "B01", "sales": 10.0, "profit": 1.0}, {"store": "UK", "asin": "B02", "sales": 20.0, "profit": -2.0}]})
    assert c["chart"]["type"] == "bar" and c["chart"]["x"] == "asin"


def test_generic_call_endpoint_never_performs_external_actions(monkeypatch):
    """/ops-tools/call 没有审批卡：发邮件、改广告这类一个都不许从这里执行。"""
    import asyncio

    from app.services import ivyea_ops_tools
    ran = []

    async def boom(name, *a, **k):
        ran.append(name)
        return {"ok": True}

    monkeypatch.setattr(ivyea_ops_tools, "_execute", boom)
    names = [x["name"] for x in ivyea_ops_tools.list_tools()["tools"] if ivyea_ops_tools.risk_of(x["name"]) == "R3"]
    assert "mail.send" in names
    loop = asyncio.new_event_loop()
    try:
        for n in names:
            res = loop.run_until_complete(ivyea_ops_tools.call_tool(n, {}, {"id": 1, "role": "admin", "username": "admin"}))
            assert res["error"] == "not_allowed", n
    finally:
        loop.close()
    assert ran == []


def test_shopping_agent_and_digital_employee_scope(app, users):
    from app.services.bots import runner

    tools = {row["name"]: row["risk"] for row in runner.program_tools(ADMIN)
             if row["name"].startswith("shopping.")}
    assert tools == {"shopping.board": "R0", "shopping.analyze": "R1"}
    assert not ops.list_tools(module="shopping", principal=users)["tools"]
    for blocked in ("shopping.configure", "shopping.run", "shopping.save", "shopping.check"):
        assert call(blocked, ctx=_ctx("auto"))["error"] == "not_allowed"
    with pytest.raises(inv.InvokeError) as exc:
        run(inv.invoke(registry.get("shopping.board"), {}, users))
    assert exc.value.status == 403
    assert run(runner.run_program(ADMIN, "shopping.board", {}, jti="shopping-read"))["ok"]
