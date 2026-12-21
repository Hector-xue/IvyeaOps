"""数据网关、会员限额、按需读取与前台数据契约。测试仅访问临时库和模拟节点。"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import report_sources, warehouse
from app.services.data_gateway import cache, member, providers, routing, service
from app.services.desk import service as desk, store as queue
from app.services.warehouse import store
from app.services.watchlist import asins, keywords

ASIN = "B0ABC01234"
WEB = "web:sellersprite"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    try:
        assert not asyncio.get_event_loop().is_closed()
    except (AssertionError, RuntimeError):
        asyncio.set_event_loop(asyncio.new_event_loop())
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(providers.sorftime, "api_key", lambda: "")
    monkeypatch.setattr(providers.seller, "_key", lambda: "")
    monkeypatch.setattr(providers.h10, "configured", lambda: False)
    monkeypatch.setattr(providers.custom_source_registry, "list_all", lambda **kw: [])
    node = queue.add_node("test")["node"]
    desk.hello(
        node,
        {
            "types": ["member.sellersprite", "member.helium10"],
            "apps": [],
            "member_scopes": ["sellersprite:asin:US", "helium10:asin:US", "helium10:keyword:US"],
        },
    )
    yield SimpleNamespace(node=node)


@pytest.fixture
def http():
    from app.main import app
    from app.core.security import require_user, require_admin

    saved = app.dependency_overrides.copy()
    app.dependency_overrides[require_admin] = lambda: "admin"
    app.dependency_overrides[require_user] = lambda: "admin"
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)


def enable(env, source=WEB, cap=10):
    member.configure(source, enabled=True, node=env.node["id"], cap=cap, approved=True, actor="admin")


def fetch(**kw):
    return service.lookup("monthly_sales", **{"source": WEB, "asin": ASIN, "actor": "admin", **kw})


async def claim(env):
    for _ in range(100):
        task = desk._claim(env.node)
        if task:
            desk.report(env.node, task["id"], "start", {})
            return task
        await asyncio.sleep(0.02)
    pytest.fail("没有收到派发任务")


def done(env, task, **over):
    p = task["params"]
    data = {
        "query": p["query"],
        "site": p["site"],
        "kind": p["kind"],
        "provider": task["type"].split(".")[1],
        "channel": "page-json",
        "revision": 1,
        "values": {"est_sales": 356, "title": "Travel bag", "price": 12.99},
    }
    desk.finish(env.node, task["id"], True, {**data, **over})


def test_member_default_off_risk_confirmation_and_no_arbitrary_task(env, http):
    url = "/api/data-sources/members"
    state = http.get(url).json()
    assert len(state["channels"]) == 2 and all(not r["enabled"] for r in state["channels"])
    assert http.get("/api/data/product_detail", params={"asin": ASIN, "source": WEB}).status_code == 403
    assert http.post("/api/desk/tasks", json={"type": "member.sellersprite", "params": {}}).status_code == 403
    assert all("member." not in t["key"] for t in http.get("/api/desk").json()["catalog"]["types"])
    request = {"enabled": True, "node": env.node["id"]}
    assert http.post(url + "/" + WEB, json=request).status_code == 403
    assert http.post(url + "/" + WEB, json=dict(request, approved=True, cap=41)).status_code == 422
    assert (
        http.post(url + "/" + WEB, json=dict(request, approved=True, url="http://example.com")).status_code
        == 422
    )
    assert http.post(url + "/" + WEB, json=dict(request, approved=True, node="missing")).status_code == 409
    assert http.post(url + "/" + WEB, json=dict(request, approved=True)).status_code == 200
    assert http.get("/api/data-sources").json()["member_views"][0]["id"] == WEB
    assert http.get("/api/data/product_detail", params={"asin": ASIN}).status_code == 409
    assert queue.list_tasks(limit=1) == []


@pytest.mark.parametrize(
    "name,payload",
    [
        ("monthly_sales", {"asin": "A"}),
        ("search_volume", {"asin": ASIN}),
        ("product_detail", {"asin": ASIN, "keyword": "k"}),
        ("search_volume", {"keyword": "x\nx"}),
        ("unknown", {}),
        ("home_asin_pulse", {"site": "USA", "asin": ASIN}),
    ],
)
def test_invalid_query_never_dispatched(env, name, payload):
    enable(env)
    with pytest.raises(ServiceError):
        asyncio.run(service.lookup(name, **payload, source=WEB, actor="me"))
    assert not queue.list_tasks(limit=1)


def test_two_clients_share_one_lookup_and_consumers_do_not_trigger_traffic(env):
    enable(env)

    async def run():
        one = asyncio.create_task(fetch())
        two = asyncio.create_task(
            service.lookup("product_detail", source=WEB, asin=ASIN.lower(), site="us", actor="me")
        )
        task = await claim(env)
        assert task["params"]["query"] == ASIN and task["type"] == "member.sellersprite"
        assert set(task["params"]) == {"kind", "query", "site", "expires"}
        with pytest.raises(ServiceError, match="已有查询"):
            await fetch(asin="B0ABC01235")
        done(env, task)
        r, d = await asyncio.gather(one, two)
        assert r["data"] == {"asin": ASIN, "monthly_sales": 356} and d["data"]["title"] == "Travel bag"
        assert d["coalesced"] and not r["cached"] and r["source"] == WEB
        again = await fetch()
        assert again["cached"] and again["fetched_at"] and again["ttl_days"] == 7
        card = await asins._fetch_pulse(ASIN, "US", WEB)
        assert card["est_sales"] == 356 and card["data_source"] == WEB
        assert not await asins.record_asin_one(ASIN, "US", WEB)
        report = report_sources.pipeline_for(WEB)
        assert (await report.asin_pipeline(ASIN, "US"))[0]["ASIN 监控卡片"]["est_sales"] == 356
        assert "没有有效" in (await asins._fetch_pulse("B0ABC01235", "US", WEB))["error"]
        assert "没有有效" in (await report.home_keyword_pulse("bag", "US"))["detail_error"]

    asyncio.run(run())
    row = service.overview()["channels"][0]
    assert row["monthly"] == row["today"] == 1 and row["saved"] == row["reused"] >= 3
    assert len(queue.list_tasks(limit=100)) == 1


def test_keyword_member_and_daily_limit(env):
    enable(env, source="web:helium10", cap=1)

    async def run():
        f = asyncio.create_task(
            service.lookup("search_volume", source="web:helium10", keyword="travel bag", actor="me")
        )
        task = await claim(env)
        done(env, task, values={"monthly_search_volume": 3184})
        assert (await f)["data"]["search_volume"] == 3184
        view = keywords.custom("web:helium10")
        assert (await view.home_keyword_pulse("travel bag", "US"))["detail"]["月搜索量"] == 3184
        with pytest.raises(ServiceError, match="上限"):
            await fetch(source="web:helium10")

    asyncio.run(run())


@pytest.mark.parametrize(
    "invalid",
    [
        {"query": "OTHER"},
        {"site": "UK"},
        {"values": {"session": "x"}},
        {"values": {"est_sales": -1}},
        {"values": {"est_sales": False}},
        {"channel": "unknown"},
    ],
)
def test_result_binding(invalid):
    row = {
        "query": ASIN,
        "site": "US",
        "provider": "sellersprite",
        "kind": "asin",
        "channel": "visible-grid",
        "values": {"est_sales": 50},
        "revision": 2,
    }
    with pytest.raises(ServiceError):
        member.sanitize(WEB, "asin", ASIN, "US", {**row, **invalid})


@pytest.mark.parametrize("revoke", [True, False])
def test_stop_on_challenge_or_revoke_while_in_flight(env, revoke):
    enable(env)

    async def run():
        f = asyncio.create_task(fetch())
        task = await claim(env)
        if revoke:
            member.configure(WEB, enabled=False, node="", cap=10, approved=False, actor="admin")
            assert desk.detail(task["id"])["status"] == "cancelled"
            done(env, task)
        else:
            desk.finish(env.node, task["id"], False, error="检测到验证码，已停止")
        with pytest.raises(ServiceError):
            await f
        with pytest.raises(ServiceError) as exc:
            await fetch()
        assert exc.value.status_code == 403

    asyncio.run(run())
    if not revoke:
        assert "验证码" in member.inbox_items()[0]["body"]
    assert service.overview()["channels"][0]["monthly"] == 0
    assert store.stats()[0]["entries"] == 0


def test_api_cache_per_source_scope_metric_and_daily_observations(monkeypatch, http):
    calls = []

    async def read(asin, site):
        calls.append((asin, site))
        return {"asin": asin, "marketplace": site, "title": "travel bag", "est_sales": 125, "error": None}

    monkeypatch.setattr(providers.sorftime, "api_key", lambda: "x")
    monkeypatch.setattr(providers.asin_pulse_service, "fetch_asin_pulse", read)
    assert http.get("/api/data-sources/gateway").json()["sources"][0]["id"] == "sorftime"
    path = "/api/data/monthly_sales?asin=" + ASIN
    first = http.get(path).json()
    assert (
        first["ttl_days"] == 7
        and first["definition"]
        and first["source"] == "sorftime"
        and not first["cached"]
    )
    assert http.get("/api/data/product_detail?asin=" + ASIN).json()["cached"]
    assert http.get(path + "&site=UK").json()["data"]["monthly_sales"] == 125 and len(calls) == 2
    real = time.time()
    monkeypatch.setattr(time, "time", lambda: real + 6 * 86400)
    assert http.get(path).json()["cached"]
    assert http.post("/api/data-sources/gateway", json={"days": {"monthly_sales": 0}}).status_code == 422
    assert http.post("/api/data-sources/gateway", json={"days": {"monthly_sales": 5}}).status_code == 200
    assert http.get(path).json()["cached"] is False and len(calls) == 3
    key = cache.address("sorftime", "v1", routing.ASIN, ASIN, "US")[0]
    assert len(store.observations(key)) == 2
    assert store.clear("sorftime") == 2 and not store.observations(key)


def test_custom_provider_mapping_configuration_change_and_switch(monkeypatch):
    cfg = {
        "id": "gw",
        "name": "REST",
        "url": "https://example.test",
        "enabled": True,
        "transport": "rest",
        "capabilities": {
            "home_asin_pulse": {
                "tool": "GET /asin/{asin}",
                "record": "data",
                "fields": {"title": "name", "price": "price", "est_sales": "sales"},
            }
        },
    }
    monkeypatch.setattr(providers.custom_source_registry, "list_all", lambda **kw: [cfg])
    calls = []

    async def request(self, spec, variables):
        calls.append(variables["asin"])
        return {"data": {"name": "P", "price": "55", "sales": 81, "units": 65}}

    monkeypatch.setattr(providers.custom_source_provider.CustomProvider, "_call", request)
    first = asyncio.run(fetch(source="custom:gw"))
    assert first["source_name"] == "REST" and first["data"]["monthly_sales"] == 81
    monkeypatch.setattr(providers.sorftime, "api_key", lambda: "configured")
    assert asyncio.run(fetch(source="auto"))["source"] == "custom:gw" and len(calls) == 1
    cfg["capabilities"]["home_asin_pulse"]["fields"]["est_sales"] = "units"
    assert asyncio.run(fetch(source="custom:gw"))["data"]["monthly_sales"] == 65
    monkeypatch.setattr(warehouse, "enabled", lambda: False)
    assert not asyncio.run(fetch(source="custom:gw"))["cached"]
    assert len(calls) == 3
    cfg["enabled"] = False
    with pytest.raises(ServiceError):
        asyncio.run(fetch(source="custom:gw"))


def test_child_sales_only_and_unknown_is_not_zero(monkeypatch):
    monkeypatch.setattr(providers.seller, "_key", lambda: "x")
    points = [{"parentUnitSales": "100", "childUnitSales": "20"}]

    async def seller(query, site):
        return {
            "asin": query,
            "marketplace": site,
            "est_sales": 100,
            "raw_report": {"salesTrendPoints": points},
        }

    monkeypatch.setattr(providers.seller, "home_asin_pulse", seller)
    assert asyncio.run(fetch(source="sellersprite"))["data"]["monthly_sales"] == 20
    points[0].pop("childUnitSales")
    with pytest.raises(ServiceError, match="空值"):
        asyncio.run(fetch(source="sellersprite", site="UK"))
    assert (
        service.project("search_volume", {"keyword": "x", "detail": {"月搜索量": "0"}})["search_volume"] == 0
    )
    rows = providers.h10.product_rows(
        {"products": [{"amazon_standard_identification_number": ASIN, "monthly_sales": 150}]}
    )
    assert rows[0]["child_units"] is None and rows[0]["units"] == 150


def test_failed_paid_request_never_falls_through_or_leaks_diagnostics(monkeypatch):
    monkeypatch.setattr(providers.sorftime, "api_key", lambda: "x")
    monkeypatch.setattr(providers.seller, "_key", lambda: "x")
    calls = []

    async def bogus(source, *a):
        calls.append(source)
        raise ConnectionError("key=secret")

    monkeypatch.setattr(providers, "load", bogus)
    with pytest.raises(ServiceError) as ex:
        asyncio.run(fetch(source="auto"))
    assert calls == ["sorftime"] and "secret" not in str(ex.value)
    assert store.stats()[0]["entries"] == 0


def test_read_apis_cannot_dispatch_and_only_registered_sites_may_run(env, http):
    enable(env)
    path = "/api/data/product_detail"
    for source in (WEB, "  WEB:SellerSprite "):
        assert http.get(path, params={"asin": ASIN, "site": "US", "source": source}).status_code == 404
    request = {"asin": ASIN, "site": "CA", "source": WEB}
    response = http.post(path, json=request)
    assert response.status_code == 409 and "此站点" in response.text
    assert http.post(path, json={**request, "source": "auto"}).status_code == 422
    assert not queue.list_tasks(limit=100)
    assert member.permission(WEB)["enabled"] and service.overview()["channels"][0]["today"] == 0
