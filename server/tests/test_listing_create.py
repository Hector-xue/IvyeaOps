"""AT-B02. 新旧工具、页面 API 和下游工作单共用临时 SQLite。"""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from app.core import audit
from app.core.config import settings
from app.core.security import issue_session
from app.services import ivyea_ops_tools as ops
from app.services.capabilities import registry
from app.services.listing import common, copywriting

URL = "/api/listing/projects"
TOOLS = ("listing_create_project", "listing.create_project")
ADMIN = {"id": "admin", "role": "admin", "email": "admin", "permissions": []}


@pytest.fixture(scope="module")
def app():
    from app.main import app
    return app


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "_db_path", lambda: tmp_path / "audit.sqlite3")
    audit.init_db()
    monkeypatch.setattr(common, "DB_PATH", tmp_path / "listing.sqlite3")
    monkeypatch.setattr(copywriting, "COPY_JOB_DB", tmp_path / "drafts.sqlite3")
    with closing(common._db()) as conn, conn:
        conn.execute("ALTER TABLE listing_projects ADD COLUMN copy_result TEXT")
        conn.execute("INSERT INTO listing_projects(id, asin, marketplace) VALUES('old','','JP')")
    return common.DB_PATH


@pytest.fixture
def api(app, db):
    with closing(TestClient(app, cookies={settings.session_cookie_name: issue_session("admin", "admin")})) as client:
        yield client


def rows(db):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute("SELECT id, asin, marketplace FROM listing_projects ORDER BY id").fetchall()


def call(name, args, mode="auto"):
    ctx = ops.BridgeContext(principal=ADMIN, mode=mode, jti="listing-test")
    with closing(asyncio.new_event_loop()) as loop:
        return loop.run_until_complete(ops.call_tool(name, args, ctx=ctx))


@pytest.mark.parametrize("channel", ("api", *TOOLS))
@pytest.mark.parametrize("args", [
    {}, {"asin": None}, {"asin": ""}, {"asin": " \t "}, {"asin": "!"},
    {"asin": "A12345678"}, {"asin": "A1234567890"}, {"asin": "A12-456789"},
    {"asin": "A12 456789"}, {"asin": "ß12345678"}, {"asin": "Ａ123456789"},
    {"asin": 1234567890}, {"asin": "!", "supplier_url": "https://example.invalid"},
], ids=["missing", "null", "empty", "whitespace", "bang", "short", "long", "punctuation",
        "space", "unicode-upper-expands", "fullwidth", "number", "supplier"])
def test_bad_identity_never_writes(api, db, channel, args):
    before = rows(db)
    if channel == "api":
        response = api.post(URL, json=args)
        code, detail = response.status_code, response.json().get("detail")
    else:
        result = call(channel, args)
        code, detail = result.get("status_code"), result.get("detail")
    assert rows(db) == before == [("old", "", "JP")]
    assert code == 422 and "asin" in str(detail).lower()
    if channel != "api":
        assert result["ok"] is False and result["error"] == "bad_arguments"


@pytest.mark.parametrize("channel", ("api", *TOOLS))
def test_normalized_project_and_site_round_trip(api, db, channel):
    expected = [("old", "", "JP")]
    for raw, normalized, site in [
        ("  b0qa000001\t", "B0QA000001", "DE"), ("B0Qa000001", "B0QA000001", "CA"),
        ("0123456789", "0123456789", "US"),
    ]:
        args = {"asin": raw, "marketplace": site}
        if channel == "api":
            created = api.post(URL, json=args).json()
        else:
            result = call(channel, args)
            assert result["ok"], result
            created = result["result"]
        pid = created["id"]
        expected.append((pid, normalized, site))
        assert rows(db) == sorted(expected)
        detail = api.get(f"{URL}/{pid}").json()
        assert detail["asin"] == created["asin"] == normalized and detail["marketplace"] == site
        assert call("listing.project", {"project_id": pid})["result"] == detail
    assert len(api.get(URL).json()) == 4


@pytest.mark.parametrize("name", TOOLS)
def test_required_and_approval(app, db, name):
    if name == "listing.create_project":
        schema = registry.get(name).parameters
    else:
        schema = next(ops._public_tool(t)["parameters"] for t in ops.TOOLS if t.name == name)
    denied = call(name, {"asin": "B0QA000001"}, mode="remote")
    assert denied["error"] == "approval_required" and rows(db) == [("old", "", "JP")]
    assert schema["required"] == ["asin"]


def test_old_project_manual_update_and_standalone_draft(api, db):
    assert api.get(URL + "/old").json()["asin"] == ""
    assert api.post(URL + "/old/product-info", json={"product_name": "Lamp"}).json()["ok"]
    old = call("listing_get_project", {"project_id": "old"})["result"]
    assert old["asin"] == "" and json.loads(old["scrape_data"])["manual"]["product_name"] == "Lamp"
    draft = api.post("/api/listing/copy-jobs", json={"product_type": "lamp", "product_notes": "LED"}).json()
    with closing(sqlite3.connect(copywriting.COPY_JOB_DB)) as conn:
        assert conn.execute("SELECT status,project_id,asins,product_notes FROM copy_jobs WHERE id=?",
                            (draft["job_id"],)).fetchone() == ("pending", None, "[]", "LED")
    assert rows(db) == [("old", "", "JP")]


def test_digital_workflow_reads_new_project(api, db):
    from app.services.digital import production

    handoff = {"reference": "B0QA000001", "site": "DE", "query": "Lamp"}
    with closing(asyncio.new_event_loop()) as loop:
        pid = loop.run_until_complete(production.project(handoff, "LED"))
    assert (pid, handoff["reference"], "DE") in rows(db)
    item = api.get(f"{URL}/{pid}").json()
    manual = json.loads(item["scrape_data"])["manual"]
    assert (manual["product_name"], manual["description"]) == ("Lamp", "LED")
    assert production.next_job(production.materials(pid)) == "copy"


@pytest.fixture
def operator(tmp_path, monkeypatch):
    from app.core import users

    monkeypatch.setattr(users, "_DB", tmp_path / "accounts.sqlite3")
    users.init_db()
    with closing(sqlite3.connect(users._DB)) as conn, conn:
        conn.execute("INSERT INTO users(id,email,password_hash,status,created_at) VALUES(1,?,'','active',1)",
                     ("operator@example.invalid",))
    return users, users.set_permissions(1, "", ["listing"])


@pytest.mark.parametrize("name", (*TOOLS, "listing.projects", "listing_projects", "listing.project", "listing_get_project"))
def test_listing_user_approval_revoked_mid_turn(app, db, operator, name):
    """同一轮内撤销 Listing 权限，兼容工具和路由都不能继续读写共享项目。"""
    users, principal = operator
    token = ops.issue_bridge_token("auto", principal=principal)
    with closing(TestClient(app, headers={"Authorization": "Bearer " + token})) as client:
        def run():
            args = ({"asin": "B0QA000001"} if name in TOOLS else
                    {} if name.endswith("projects") else {"project_id": "old"})
            return client.post("/api/ivyea-agent-bridge/call", json={"name": name, "arguments": args}).json()

        allowed = run()
        assert allowed["ok"]
        before = rows(db)
        if name in TOOLS:
            assert (allowed["result"]["id"], "B0QA000001", "US") in before
        elif name.endswith("projects"):
            assert [x["id"] for x in allowed["result"]] == ["old"]
        else:
            assert allowed["result"]["id"] == "old"
        users.set_permissions(1, "", [])
        denied = run()
        assert rows(db) == before
        assert denied.get("error") == "permission_denied" and "result" not in denied


@pytest.mark.parametrize("name", [tool.name for tool in ops.TOOLS if tool.module == "listing"])
def test_suspended_operator_cannot_start_legacy_action(app, db, operator, monkeypatch, name):
    from dataclasses import replace
    users, principal = operator
    users.set_status(1, "suspended")
    ctx = ops.BridgeContext(principal=principal, mode="auto", jti="listing-test")
    called = []
    # 只验证分派边界。禁止真正启动采集或模型。
    tool = replace(ops._TOOL_BY_NAME[name], handler=lambda args: called.append(name))
    monkeypatch.setitem(ops._TOOL_BY_NAME, name, tool)
    with closing(asyncio.new_event_loop()) as loop:
        response = loop.run_until_complete(ops.call_tool(name, {}, ctx=ctx))
    assert not called and response["error"] == "permission_denied"


def test_asin_detail_rechecks_each_module_on_revocation(api, db, operator, app, monkeypatch):
    from app.routers import asin

    users, _ = operator
    project = api.post(URL, json={"asin": "B0QA000001"}).json()
    before = rows(db)
    url = "/api/asin/B0QA000001"
    calls = []
    monkeypatch.setattr(asin, "_monitor", lambda a, m: {"label": a})
    monkeypatch.setattr(asin, "_analyses", lambda a: calls.append("analyses") or [{"id": "A"}])
    monkeypatch.setattr(asin, "_audits", lambda a: calls.append("audits") or [{"job_id": "B"}])
    assert api.get(url).json()["listing"][0]["id"] == project["id"]
    with closing(TestClient(app, cookies={settings.session_cookie_name: issue_session(1, "user")})) as client:
        users.set_permissions(1, "", ["listing", "tools"])
        granted = client.get(url).json()
        assert granted["listing"][0]["id"] == project["id"] and "store" not in granted
        assert granted["analyses"] == [{"id": "A"}] and granted["audits"] == [{"job_id": "B"}]
        calls.clear()
        users.set_permissions(1, "", ["listing"])
        limited = client.get(url).json()
        users.set_permissions(1, "", [])
        denied = client.get(url).json()
        assert denied["listing"] == [] and "listing" in denied["errors"]
        assert limited["listing"] == granted["listing"]
        assert not calls
        for r in (limited, denied):
            assert r["monitor"] == {"label": "B0QA000001"}
            assert r["analyses"] == r["audits"] == []
            assert {"audits", "analyses"} <= set(r["errors"])
        assert rows(db) == before
        users.set_permissions(1, "", ["listing"])

        def unavailable(_):
            raise RuntimeError("库坏了")

        monkeypatch.setattr(asin, "_listing", unavailable)
        failed = client.get(url).json()
        assert failed["listing"] == [] and failed["errors"]["listing"] == "库坏了"
        assert failed["monitor"] == denied["monitor"]


@pytest.mark.parametrize("create,get", [
    ("listing_create_copy_job", "listing.copy_job"),
    ("listing.create_copy_job", "listing_get_copy_job"),
])
def test_standalone_copy_draft_bridge_revocation(app, db, operator, create, get):
    """AT-B02 独立文案草稿无 ASIN，互通详情。撤权后原令牌不能继续取详情或建草稿。"""
    users, principal = operator
    token = ops.issue_bridge_token("auto", principal=principal)
    with closing(TestClient(app, headers={"Authorization": "Bearer " + token})) as client:
        def request(name, args):
            return client.post("/api/ivyea-agent-bridge/call", json={"name": name, "arguments": args}).json()

        args = {"product_type": "lamp", "product_notes": "fixture-draft"}
        draft = request(create, args)["result"]
        job = {"job_id": draft["job_id"]}
        detail = request(get, job)["result"]
        assert detail["status"] == "pending" and detail["product_notes"] == "fixture-draft"
        assert not detail.get("project_id") and not detail.get("asins")
        users.set_permissions(1, "", [])
        for name, params in [(get, job), (create, args)]:
            reply = request(name, params)
            assert not reply["ok"] and reply["error"] == "permission_denied"
            assert "result" not in reply and "fixture-draft" not in str(reply)
        with closing(sqlite3.connect(copywriting.COPY_JOB_DB)) as conn:
            assert conn.execute("SELECT id FROM copy_jobs").fetchall() == [(job["job_id"],)]
        assert rows(db) == [("old", "", "JP")]


@pytest.mark.parametrize("boundary", ["queue", "progress", "completion"])
def test_p4_listing_job_stops_at_revocation(db, operator, boundary):
    from app.core.security import current_user
    from app.services.listing import jobs
    users, principal = operator
    actions = []

    async def runner(handle):
        actions.append("started")
        if boundary == "progress":
            users.set_permissions(1, "", [])
        handle.update(message="work")
        actions.append("next")
        if boundary == "completion":
            users.set_permissions(1, "", [])
        return {"data": "private"}

    async def exercise():
        token = current_user.set(principal)
        try:
            job = jobs.start_job("scrape", "old", {}, runner)
            if boundary == "queue":
                users.set_permissions(1, "", [])
            await jobs._TASKS[job["id"]]
            return jobs.get_job(job["id"])
        finally:
            current_user.reset(token)

    with closing(asyncio.new_event_loop()) as loop:
        row = loop.run_until_complete(exercise())
    assert actions == {"queue": [], "progress": ["started"], "completion": ["started", "next"]}[boundary]
    assert row["status"] == "failed" and not row["result"] and "授权" in row["error"]


def test_p4_listing_sse_stops_before_disclosing_queued_update(db, operator):
    from app.core.security import current_user
    from app.services.listing import jobs
    users, principal = operator

    async def exercise():
        token = current_user.set(principal)
        events = jobs.subscribe("fixture")
        try:
            assert (await events.__anext__())["event"] == "progress"
            jobs._publish("fixture", {"event": "end", "data": "private"})
            users.set_permissions(1, "", [])
            with pytest.raises(StopAsyncIteration):
                await events.__anext__()
        finally:
            await events.aclose()
            current_user.reset(token)

    with closing(asyncio.new_event_loop()) as loop:
        loop.run_until_complete(exercise())
    assert "fixture" not in jobs._SUBSCRIBERS


def test_p4_direct_tool_rechecks_before_return(app, db, operator, monkeypatch):
    users, principal = operator

    async def revoke(*args):
        users.set_permissions(1, "", [])
        return {"ok": True, "result": "private"}

    monkeypatch.setattr(ops, "_execute", revoke)
    with closing(asyncio.new_event_loop()) as loop:
        result = loop.run_until_complete(ops.call_tool("listing_projects", {}, principal))
    assert result.get("error") == "permission_denied" and "result" not in result


def test_p4_export_revoked_before_return(app, db, operator, monkeypatch):
    from app.services.listing import export

    users, _ = operator

    async def build(*args):
        users.set_permissions(1, "", [])
        return b"private-content", "fixture.psd"

    monkeypatch.setattr(export, "build_project_psd", build)
    with closing(TestClient(app, cookies={settings.session_cookie_name: issue_session(1, "user")})) as client:
        response = client.get(URL + "/old/psd")
        assert response.status_code == 403 and b"private-content" not in response.content
