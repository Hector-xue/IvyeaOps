"""结果分页、后台回执和正在返回的工具都不能沿用已收窄的授权。"""
import asyncio
from contextlib import closing
from dataclasses import replace
import sqlite3

import pytest

from app.core import security
from app.core.config import settings
from app.routers import ivyea_agent as bridge
from app.services import ivyea_ops_tools as ops
from app.services.bi import warehouse
from app.services.capabilities import results, tasks
from app.services.capabilities.receipts import OpsToolResultBody, OpsToolTaskBody
from app.services.data_gateway import state
from app.services.shared_layer import business


@pytest.fixture
def actor(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(tasks, "_tasks", {})
    user = security.current_user.set(None)
    session = security.current_session.set("")
    try:
        yield {"id": "admin", "role": "admin", "email": settings.admin_user}
    finally:
        security.current_user.reset(user)
        security.current_session.reset(session)


def roster(*ids):
    warehouse.save_stores([{"sid": sid, "country": "US"} for sid in ids], snapshot=True)


def test_result_owner_does_not_initialize_or_migrate(actor, tmp_path):
    owner = ops.result_owner(actor)
    assert not warehouse.db_path().exists() and not state.path().exists()
    old = tmp_path / "bi.sqlite3"
    old.write_bytes(b"unbound")
    with closing(sqlite3.connect(state.path())) as db:
        db.execute("CREATE TABLE permissions(source TEXT PRIMARY KEY)")
    before = state.path().read_bytes()
    assert ops.result_owner(actor) == owner
    assert state.path().read_bytes() == before and old.read_bytes() == b"unbound"
    assert not (tmp_path / "bi-scoped.sqlite3").exists()


def test_same_revision_new_approval_invalidates_pages(actor):
    with state.db(True) as db:
        db.execute("INSERT INTO permissions(source,enabled,rev,changed) VALUES('web:lingxing',1,'same',10)")
    owner = ops.result_owner(actor)
    rid = results.save(owner, [{"amount": 22}])
    with state.db(True) as db:
        db.execute("UPDATE permissions SET next=21")
    assert results.load(ops.result_owner(actor), rid) == [{"amount": 22}]
    with state.db(True) as db:
        db.execute("UPDATE permissions SET changed=11")
    with pytest.raises(ValueError):
        results.load(ops.result_owner(actor), rid)


def test_shrunk_roster_with_same_credentials_invalidates_both_transports(actor):
    roster(1, 2)
    auth = "Bearer " + ops.issue_bridge_token("none", actor)
    with business.scheduled_access(actor):
        key = business.handle()
        owner = ops.result_owner(actor)
        _, cursor = results.shape(owner, [{"sid": 2, "amount": 33}] * 1000)
        body = OpsToolResultBody(result_id=cursor["result_id"], offset=900, limit=1)
        roster(1, 2)
        assert business.resolve(key)
        assert bridge.bridge_result(body, auth)["rows"] == [{"sid": 2, "amount": 33}]
        roster(1)
        assert not business.resolve(key)
        denied = bridge.bridge_result(body, auth)
        assert not denied["ok"] and "rows" not in denied


@pytest.mark.asyncio
@pytest.mark.parametrize("during", [False, True])
async def test_shrunk_roster_denies_background_result(actor, during):
    roster(1, 2)
    auth = "Bearer " + ops.issue_bridge_token("none", actor)
    release = asyncio.Event()

    async def delayed():
        await release.wait()
        return {"ok": True, "result": {"sid": 2, "amount": 33}}

    pending = await tasks.run(ops.result_owner(actor), delayed(), 0)
    request = OpsToolTaskBody(task_id=pending["task_id"], wait=1)
    if during:
        collecting = asyncio.create_task(bridge.bridge_task(request, auth))
        await asyncio.sleep(0)
    roster(1)
    release.set()
    denied = await collecting if during else await bridge.bridge_task(request, auth)
    await asyncio.sleep(0)
    assert not denied["ok"] and "result" not in denied
    assert denied["error"] == ("permission_denied" if during else "task_not_found")


@pytest.mark.asyncio
async def test_direct_response_rechecks_roster(actor, monkeypatch):
    roster(1, 2)

    async def late(_):
        roster(1)
        return {"rows": [{"sid": 2, "amount": 33}]}

    name = "bi_query"
    monkeypatch.setitem(ops._TOOL_BY_NAME, name, replace(ops._TOOL_BY_NAME[name], handler=late))
    denied = await ops.call_tool(name, {"source": "api"}, principal=actor)
    assert denied["error"] == "permission_denied" and "result" not in denied


@pytest.mark.asyncio
async def test_clear_invalidates_previous_result_and_keeps_only_count(actor, monkeypatch):
    from app.main import app
    from app.services.capabilities import registry
    from app.services.warehouse import store

    registry.set_app(app)
    before = ops.result_owner(actor)
    assert not store.db_path().exists()
    store.put("synthetic", "web:lingxing#gateway", "web_product_performance", "{}", {"amount": 33}, 60)
    assert ops.result_owner(actor) == before
    rid = results.save(before, [{"amount": 33}])

    async def clear(cap, args, principal):
        return {"cleared": store.clear(), "extra": "omit"}

    monkeypatch.setattr(ops, "invoke", clear)
    reply = await ops.call_tool("data_sources.warehouse_clear", {}, principal=actor)
    assert reply["ok"] and reply["result"] == {"cleared": 1}
    assert store.get("synthetic") is None
    with pytest.raises(ValueError):
        results.load(ops.result_owner(actor), rid)
