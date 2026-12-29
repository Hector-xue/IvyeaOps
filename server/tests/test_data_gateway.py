"""数据网关、网页访问间隔、按需读取与前台数据契约。测试仅访问临时库和模拟节点。"""

from __future__ import annotations

import asyncio
import hashlib
import os
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import report_sources, warehouse
from app.services.data_gateway import cache, member, products, providers, routing, service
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
    from app.core.security import require_user, require_admin, require_user_info

    saved = app.dependency_overrides.copy()
    app.dependency_overrides[require_user_info] = lambda: {"role": "admin", "email": "admin"}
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


def test_non_admin_has_tutorial_but_cannot_read_warehouse_or_invoke_a_node(env, monkeypatch):
    from app.main import app
    from app.core import security

    enable(env)
    monkeypatch.setattr(security, "_resolve_session_principal",
                        lambda _: {"email": "operator@example.test", "role": "user"})
    client = TestClient(app)
    client.cookies.set(settings.session_cookie_name, "operator-session")
    for section in ("members", "gateway", "lingxing-products", "lingxing-reports/fba", "warehouse", "warehouse-files/windows"):
        assert client.get("/api/data-sources/" + section).status_code == 403
    path = "/api/data/monthly_sales"
    assert client.get(path, params={"source": "stored", "asin": ASIN}).status_code == 403
    assert client.post(path, json={"source": WEB, "asin": ASIN, "site": "US"}).status_code == 403
    assert client.post("/api/data-sources/shop-bridge", json={"enabled": False}).status_code == 403
    assert client.post("/api/data-sources/members/" + WEB + "/login", json={"action": "start"}).status_code == 403
    assert client.post("/api/data-sources/lingxing-products", json={}).status_code == 403
    assert client.post("/api/data-sources/lingxing-reports/campaign/import").status_code == 403
    assert client.post("/api/data-sources/refresh", json={}).status_code == 403
    assert client.post("/api/data-sources/helium10").status_code == 403
    assert not queue.list_tasks(limit=1)


def test_download_only_fixed_files_listed_and_digest_checked(http, tmp_path):
    base = "/api/data-sources/"
    path = base + "warehouse-files/"
    assert http.get(path + "windows").status_code == 404
    folder = tmp_path / "warehouse-downloads"
    folder.mkdir()
    guide = folder / "Ivyea-Warehouse-Guide.pdf"
    kit = folder / "Ivyea-Windows-Local.zip"
    guide.write_bytes(b"%PDF-1.4")
    kit.write_bytes(b"PK\x03\x04package")
    assert http.get(base + "members").json()["downloads"] == {}
    (folder / "SHA256SUMS.txt").write_text("".join(
        hashlib.sha256(f.read_bytes()).hexdigest() + "  " + f.name + "\n" for f in (guide, kit)))
    assert set(http.get(base + "members").json()["downloads"]) == {"windows", "guide"}
    for kind, file in (("guide", guide), ("windows", kit)):
        res = http.get(path + kind)
        assert res.status_code == 200 and res.content == file.read_bytes()
        assert "attachment" in res.headers["content-disposition"] and file.name in res.headers["content-disposition"]
    kit.write_bytes(b"PK\x03\x04changed")
    assert http.get(path + "windows").status_code == 409
    assert http.get(path + "members.sqlite3").status_code == 422
    kit.rename(tmp_path / "outside")
    kit.symlink_to(tmp_path / "outside")
    assert http.get(path + "windows").status_code == 404


def test_removed_custom_source_cannot_fall_through_to_paid_source(monkeypatch):
    from app.services.watchlist import sources
    monkeypatch.setattr(sources.custom_source_registry, "is_custom", lambda value: True)
    monkeypatch.setattr(sources.custom_source_provider, "provider_for", lambda value: None)
    with pytest.raises(ValueError, match="停用"):
        report_sources.pipeline_for("custom:removed")
    with pytest.raises(ServiceError, match="停用"):
        sources.custom("custom:removed")


def test_member_default_off_risk_confirmation_and_no_arbitrary_task(env, http):
    url = "/api/data-sources/members"
    state = http.get(url).json()
    assert {r["source"] for r in state["channels"]} == routing.WEB | {routing.LX}
    assert all(not r["enabled"] and not r["on_demand"] for r in state["channels"])
    assert http.get("/api/data/product_detail", params={"asin": ASIN, "source": WEB}).status_code == 403
    assert http.post("/api/desk/tasks", json={"type": "member.sellersprite", "params": {}}).status_code == 403
    assert all("member." not in t["key"] for t in http.get("/api/desk").json()["catalog"]["types"])
    request = {"enabled": True, "node": env.node["id"]}
    assert http.post(url + "/" + WEB, json=request).status_code == 403
    assert http.post(url + "/" + WEB, json=dict(request, approved=True, cap=True)).status_code == 422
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
        assert r["data"] == {"asin": ASIN, "monthly_sales": 356, "title": "Travel bag", "price": 12.99}
        assert d["data"]["title"] == "Travel bag"
        assert d["coalesced"] and not r["cached"] and r["source"] == WEB
        again = await fetch()
        assert again["cached"] and again["ttl_days"] == 7
        assert again["fetched_at"] == r["fetched_at"] == d["fetched_at"] == service.catalog()["recent"][0]["fetched_at"]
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


def test_keyword_member_and_serial_interval(env):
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
        with pytest.raises(ServiceError, match="秒后查询"):
            await fetch(source="web:helium10")

    asyncio.run(run())


def test_paired_batch_requires_explicit_bounded_list_and_matching_grant(env, http):
    path = "/api/data-sources/refresh"
    enable(env)
    args = {"scope": "paired_asin", "action": "paired_batch", "site": "US", "items": [ASIN],
            "revision": member.permission(WEB)["rev"]}
    assert http.post(path, json=args).status_code == 409
    member.configure(WEB, enabled=True, node=env.node["id"], cap=None, approved=True, actor="admin", on_demand=True)
    assert http.post(path, json=args).status_code == 409
    args.update(revision=member.permission(WEB)["rev"])
    for bad in ({"items": []}, {"items": [ASIN] * 11}, {"items": [ASIN, "https://example.invalid"]},
                {"site": "CA"}, {"action": "enable"}, {"action": "run"}, {"scope": "market"},
                {"scope": "paired_keyword", "items": ["lamp"]}, {"query": "other"}):
        assert http.post(path, json={**args, **bad}).status_code in (409, 422)
    assert not queue.list_tasks(limit=1)
    assert http.post(path, json=args).json()["status"] == "queued"
    assert http.post(path, json=args).status_code == 409
    member.connect_browser(WEB, "example", actor="admin", cap=None, on_demand=True, previous=args["revision"])
    args.update(revision=member.permission(WEB)["rev"])
    assert http.post(path, json=args).status_code == 409
    from app.services.data_gateway import refresh
    assert not refresh._claim(WEB, time.time())


@pytest.mark.parametrize("case", ["expired", "scope", "locked", "generation"])
def test_paired_batch_rechecks_before_dispatch(env, http, case, monkeypatch):
    from app.services.data_gateway import refresh, sprite_batch, state

    member.configure(WEB, enabled=True, node=env.node["id"], cap=None, approved=True, actor="admin", on_demand=True)
    args = {"scope": "paired_asin", "action": "paired_batch", "site": "US", "items": [ASIN],
            "revision": member.permission(WEB)["rev"]}
    assert http.post("/api/data-sources/refresh", json=args).json()["status"] == "queued"
    job = refresh._claim(WEB, time.time())
    if case == "expired":
        monkeypatch.setattr(sprite_batch, "LIFETIME", 0)
    elif case == "generation":
        with state.db(True) as db:
            db.execute("UPDATE permissions SET changed=changed+1 WHERE source=?", (WEB,))
    else:
        desk.hello(env.node, {"types": ["member.sellersprite"], "locked": case == "locked",
                              "member_scopes": ["sellersprite:asin:" + ("CA" if case == "scope" else "US")]})
    asyncio.run(refresh.run(job))
    assert refresh.get("paired_asin", "US")["status"] == "failed"
    assert not queue.list_tasks(limit=1)
    assert not store.get(cache.address(WEB, args["revision"], routing.ASIN, ASIN, "US")[0])


@pytest.mark.parametrize("keyword", [False, True])
def test_paired_batch_stop_and_resume_reuses_only_committed_cards(env, http, keyword):
    from app.services.data_gateway import refresh, state

    path = "/api/data-sources/refresh"
    kind = "keyword" if keyword else "asin"
    desk.hello(env.node, {"types": ["member.sellersprite"], "member_scopes": [f"sellersprite:{kind}:US"]})
    member.configure(WEB, enabled=True, node=env.node["id"], cap=None, approved=True, actor="admin", on_demand=True)
    rev = member.permission(WEB)["rev"]
    a, b = ("desk lamp", "desk light") if keyword else (ASIN, "B0ABC01235")
    key = {"scope": "paired_" + kind, "site": "US"}
    args = {**key, "action": "paired_batch", "revision": rev, "items": [a, a.swapcase(), b]}
    method = routing.KEYWORD if keyword else routing.ASIN

    def address(query):
        return cache.address(WEB, rev, method, query, "US")[0]

    def complete(task):
        done(env, task, values={"monthly_search_volume": 0} if keyword else {"est_sales": 17})

    async def process(stop):
        job = refresh._claim(WEB, time.time())
        runner = asyncio.create_task(refresh.run(job))
        if stop:
            first = await claim(env)
            assert first["params"]["query"] == a and not desk._claim(env.node)
            complete(first)
            # 模拟首条冷却已结束，不修改真实时钟。
            with state.db(True) as c:
                c.execute("UPDATE permissions SET next=0 WHERE source=?", (WEB,))
        second = await claim(env)
        assert second["params"]["query"] == b and len(store.observations(address(a))) == 1
        if stop:
            refresh.change(**key, revision=rev, action="stop")
        else:
            complete(second)
        await asyncio.wait_for(runner, 4)
        if stop:
            assert desk.detail(second["id"])["status"] == "cancelled"
            assert not store.get(address(b)) and member.permission(WEB)["enabled"]

    for stop in (True, False):
        with state.db(True) as c:
            c.execute("UPDATE permissions SET next=0 WHERE source=?", (WEB,))
        assert http.post(path, json=args).json()["status"] == "queued"
        asyncio.run(process(stop))
    status = http.get(path, params=key).json()
    assert status["total"] == status["done"] == 2 and status["status"] == "done"
    assert len(queue.list_tasks(limit=10)) == 3
    assert store.get(address(a)) and store.get(address(b))
    result = asyncio.run(service.lookup("search_volume" if keyword else "monthly_sales",
                                       **{kind: a}, source=WEB, cache_only=True))
    assert result["data"]["search_volume" if keyword else "monthly_sales"] == (0 if keyword else 17)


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


def test_full_warehouse_cache_is_safe_default_and_automatic_web_is_opt_in(env, http, monkeypatch):
    def surprise(*a, **kw):
        pytest.fail("不能调用付费接口")

    monkeypatch.setattr(providers.sorftime, "api_key", lambda: "configured")
    monkeypatch.setattr(providers.asin_pulse_service, "fetch_asin_pulse", surprise)
    enable(env)
    query = {"site": "US", "asin": ASIN, "source": "stored", "cache_only": False}
    path = "/api/data/product_detail"
    assert http.get(path, params=query).status_code == 404
    assert http.post(path, json={"site": "US", "asin": ASIN, "workbench": True, "source": WEB}).status_code == 403
    assert queue.list_tasks(limit=1) == []
    grant = {"enabled": True, "node": env.node["id"], "approved": True, "on_demand": True}
    assert http.post("/api/data-sources/members/" + WEB, json=grant).status_code == 200
    view = http.get("/api/data-sources").json()["member_views"][0]
    assert view["on_demand"] and "按需" in view["name"]
    assert report_sources.cross_list(WEB, ["sorftime"], surface="market") == []

    async def run():
        first = asyncio.create_task(fetch(workbench=True))
        task = await claim(env)
        done(env, task)
        assert (await first)["persisted"]
        assert (await report_sources.pipeline_for(WEB).asin_pipeline(ASIN, "US"))[0]
        assert service.overview()["channels"][0]["reused"] == 0

    asyncio.run(run())
    monkeypatch.setattr(desk, "nodes", lambda: [])
    cached = http.get(path, params=query).json()
    assert cached["cached"] and cached["source"] == WEB and cached["data"]["est_sales"] == 356
    assert asyncio.run(fetch(workbench=True))["cached"]
    with pytest.raises(ServiceError, match="离线"):
        asyncio.run(fetch(workbench=True, asin="B0MISS0000"))
    assert len(queue.list_tasks(limit=10)) == 1
    recent = http.get("/api/data-sources/gateway").json()["recent"]
    assert len(recent) == 1 and recent[0]["fresh"] and recent[0]["query"] == ASIN
    assert not ({"revision", "data", "actor"} & recent[0].keys())
    assert http.post("/api/data-sources/members/" + WEB, json={"enabled": False}).status_code == 200
    assert not service.catalog()["recent"]
    assert http.get(path, params=query).status_code == 404


LX = routing.LX
SHOP = "Demo CA"
ITEM = {"source": LX, "asin": ASIN, "site": "US", "shop": SHOP}
LX_FIELDS = {"msku": "ABC-101", "units_30d": 12, "fba_available": 0, "price": 3.29}


def test_store_visible_grid():
    row = {"ASIN": ASIN, "店铺": "Demo", "站点": "美国站", "MSKU": "BOX", "近30天销量": "30", "FBA可售": "0"}
    other = {**row, "站点": "CA"}
    records = products.items([row, other, {**other, "MSKU": "BOX2"}, {**row, "站点": ""},
                              {**row, "店铺": "Other", "FBA可售": "--"}, {**row, "Site": "CA"},
                              {**row, "店铺": "Other2", "MSKU": "a@b"}, {**row, "站点": None}])
    assert len(records) == 2
    assert records[0] == {"asin": ASIN, "shop": "Demo", "site": "US", "msku": "BOX",
                          "units_30d": 30, "fba_available": 0}
    assert records[1]["shop"] == "Other" and "fba_available" not in records[1]


def test_store_consumes_warehouse_and_revocation(http, monkeypatch):
    path = "/api/data-sources/lingxing-products"
    calls = []
    def read(session, check):
        check()
        calls.append(session)
        rows = [{"asin": ASIN, "site": "US", "shop": SHOP, **LX_FIELDS}]
        rows.extend({**rows[0], "shop": f"Demo{i}"} for i in range(15))
        return (rows, 2), "updated"

    monkeypatch.setattr(products, "read_listing", read)
    assert not http.get(path).json()["account"]["enabled"]
    rev = member.connect_browser(LX, "original", actor="admin", cap=2, on_demand=False, previous="")
    args = {"revision": rev, "approved": True}
    assert not http.get(path).json()["rows"]
    for change in ({"approved": False}, {"approved": "true"}, {"revision": "f"*16}, {"url": "/"}):
        assert http.post(path, json={**args, **change}).status_code >= 400
    assert http.post("/api/data/lingxing_item",json={**ITEM,"revision":"f"*16}).status_code == 409
    assert not calls
    result = http.post(path, json=args)
    assert result.status_code == 200, result.text
    assert result.json()["imported"] == 16 and result.json()["skipped"] == 2
    assert http.post(path, json=args).status_code == 429
    loaded = http.get(path)
    assert "no-store" in loaded.headers["cache-control"]
    assert "original" not in loaded.text and "updated" not in loaded.text and "actor" not in loaded.text
    assert loaded.json()["account"]["today"] == 1 and len(loaded.json()["rows"]) == 16
    item = http.get("/api/data/lingxing_item", params=ITEM).json()
    assert item["cached"] and item["data"]["msku"] == "ABC-101"
    with monkeypatch.context() as local:
        local.setattr(products.time, "time", lambda now=time.time(): now + 86500)
        assert not products.snapshot()["rows"]
    monkeypatch.setattr(warehouse, "enabled", lambda: False)
    assert not http.get(path).json()["rows"] and http.post(path, json=args).status_code == 409
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    member.connect_browser(LX, "other", actor="admin", cap=2, on_demand=False, previous=rev)
    assert not http.get(path).json()["rows"]
    assert http.post(path, json=args).status_code == 409
    member.configure(LX, enabled=False, node="", approved=False, cap=10, actor="admin")
    assert not http.get(path).json()["rows"]
    assert calls == ["original"]


@pytest.mark.parametrize("failure", ["logout", "revoke", "columns"])
def test_store_no_result_on_failed_read(http, monkeypatch, failure):
    def interrupt(session, check):
        if failure == "columns":
            raise member.UnavailableGrid(409, "请使用单品查询")
        if failure == "logout":
            raise ServiceError(409, "登录失效")
        member.configure(LX, enabled=False, node="", approved=False, cap=1, actor="admin")
        return ([{"asin": ASIN, "site":"US", "shop":SHOP, **LX_FIELDS}], 0), "invalidated"

    monkeypatch.setattr(products, "read_listing", interrupt)
    rev = member.connect_browser(LX, "sample", actor="admin", cap=1, on_demand=False, previous="")
    with pytest.raises(ServiceError):
        asyncio.run(products.sync(rev, "admin"))
    current = products.snapshot()
    assert not current["rows"] and current["account"]["enabled"] == (failure == "columns")
    assert not store.get(cache.address(LX, rev, routing.SHOP, ASIN, "US", SHOP)[0])


def test_lingxing_shop_website_is_private_and_exact(env, http):
    desk.hello(env.node, {"types": ["member.lingxing"], "member_scopes": ["lingxing:asin:US", "lingxing:keyword:US"]})
    assert desk.nodes()[0]["member_scopes"] == ["lingxing:asin:US"]
    enable(env, source=LX)
    assert not http.get("/api/data-sources").json()["member_views"]
    assert http.post("/api/desk/tasks", json={"type": "member.lingxing", "params": {}}).status_code == 403
    with pytest.raises(ValueError):
        report_sources.pipeline_for(LX)
    with pytest.raises(ServiceError):
        asins.list_watch(LX)
    with pytest.raises(ServiceError):
        asyncio.run(fetch(source=LX))
    path = "/api/data/lingxing_item"
    assert http.get(path, params=ITEM).status_code == 404
    for change in ({"shop": ""}, {"source": WEB}, {"workbench": True}, {"shop": "abc@host.com"},
                   {"shop": "a\nb"}, {"keyword": "x"}, {"upload": True}, {"source": "auto"}):
        assert http.post(path, json={**ITEM, **change}).status_code >= 400
    assert queue.list_tasks(limit=10) == []

    async def run():
        result = asyncio.create_task(service.lookup(routing.SHOP, **ITEM, actor="admin"))
        task = await claim(env)
        assert task["type"] == "member.lingxing" and task["params"]["shop"] == SHOP
        done(env, task, channel="visible-grid", shop=SHOP, values=LX_FIELDS)
        card = await result
        assert card["data"] == {**LX_FIELDS, "site": "US", "asin": ASIN, "shop": SHOP}
        assert not card["cached"] and card["saved"] == 0 and card["persisted"]
    asyncio.run(run())
    assert http.get(path, params=ITEM).json()["cached"]
    assert http.get("/api/data-sources/lingxing-products").json()["rows"][0]["msku"] == "ABC-101"
    assert http.get(path, params={**ITEM, "source": "stored"}).json()["source"] == LX
    for field, val in (("shop", "Other"), ("site", "CA"), ("asin", "B0ABC01233")):
        assert http.get(path, params={**ITEM, field: val}).status_code == 404
    assert http.get("/api/data/monthly_sales", params={"asin": ASIN, "source": "stored"}).status_code == 404
    assert service.catalog()["recent"][0]["shop"] == SHOP
    assert len(queue.list_tasks(limit=10)) == 1


@pytest.mark.parametrize("over", [{"channel": "page-json"}, {"shop": "other"}, {"values": {"price": 4}},
    {"values": {**LX_FIELDS, "units_30d": True}}, {"values": {**LX_FIELDS, "raw": "no"}},
    {"values": {**LX_FIELDS, "fba_available": -1}}, {"values": {**LX_FIELDS, "msku": " "}}])
def test_lingxing_inconsistent_web_response_stays_out(over):
    obj = {"site": "US", "kind": "asin", "query": ASIN, "provider": "lingxing", "channel": "visible-grid",
           "revision": 1, "shop": SHOP, "values": LX_FIELDS, **over}
    with pytest.raises(ServiceError):
        member.sanitize(LX, "asin", ASIN, "US", obj, SHOP)


def test_one_real_custom_http_call_cache_and_revoke(http, env):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from urllib.parse import parse_qs, urlparse
    from app.services.data_gateway import state

    calls = []
    class Local(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            request = urlparse(self.path)
            params = {key: values[0] for key, values in parse_qs(request.query).items()}
            calls.append((request.path, self.headers.get("Authorization"), params))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            import json
            body = {**LX_FIELDS, **params, "internal": "never-store-this"}
            if params.get("shop") == "Other":
                body["shop"] = SHOP
            self.wfile.write(json.dumps({"data": body}).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Local)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    cfg = "/api/data-sources/shop-bridge"
    path = "/api/data/lingxing_item"
    params = {**ITEM, "source": routing.BRIDGE}
    url = "http://127.0.0.1:" + str(server.server_port) + "/v1/item"
    key = "local-test-readonly"
    payload = {"enabled": True, "endpoint": url, "token": key}
    try:
        assert http.post(cfg, json=payload).json() == {"enabled": True, "endpoint": url, "has_token": True}
        assert not calls and key not in http.get("/api/data-sources/members").text
        assert key.encode() not in state.path().read_bytes()
        assert http.get(path, params=params).status_code == 404 and not calls
        assert http.get(path, params={**params, "source": "auto"}).status_code == 422 and not calls
        first = http.post(path, json=params)
        assert first.status_code == 200 and not first.json()["cached"]
        assert key not in first.text and "never-store-this" not in first.text
        assert first.json()["data"]["fba_available"] == 0 and first.json()["source"] == routing.BRIDGE
        assert http.post(path, json=params).json()["cached"] and http.get(path, params=params).json()["cached"]
        assert calls == [("/v1/item", "Bearer " + key, {"shop": SHOP, "site": "US", "asin": ASIN})]
        assert http.post(path, json={**params, "shop": "Other"}).status_code == 422
        assert http.get(path, params={**params, "shop": "Other"}).status_code == 404
        assert len(calls) == 2
        assert http.post(cfg, json=payload).status_code == 200
        assert http.get(path, params=params).status_code == 404
        assert not service.catalog()["recent"]
        assert http.post(cfg, json={"enabled": False}).status_code == 200
        assert http.post(path, json=params).status_code == 409 and len(calls) == 2
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)


@pytest.mark.parametrize("endpoint", ["http://api.example.org/x", "https://me:pw@example.org/records",
        "https://api.example.org/?k=any", "file:///tmp/record", "https://api.example.org/#frag"])
def test_shop_rejects_unsafe_urls(http, endpoint):
    r = http.post("/api/data-sources/shop-bridge", json={"enabled": True, "endpoint": endpoint, "token": "test"})
    assert r.status_code == 422


def test_stored_cards_keep_real_timestamp_and_hide_after_revoke(env, monkeypatch, tmp_path):
    from app.services.watchlist import store as monitoring
    monkeypatch.setattr(monitoring, "db_path", lambda: str(tmp_path / "watchlist.db"))
    source = "web:helium10"
    enable(env, source=source)
    grant = member.permission(source)
    ts = time.time() - 3600
    monkeypatch.setattr(time, "time", lambda: ts)
    for method, q, data in [(routing.ASIN, ASIN, {"est_sales": 1}), (routing.KEYWORD, "My Bag", {"monthly_search_volume": 505})]:
        key = cache.address(source, grant["rev"], method, q, "US")
        card = providers.card(source, method, q, "US", data)
        cache.remember(key, {"channel": "visible-grid", "data": card, "warnings": []}, ts)
    monkeypatch.setattr(time, "time", lambda: ts + 3600)
    asins.add_watch(ASIN, source_value=source)
    keywords.add_keyword("my bag", source_value=source)
    assert asyncio.run(asins.pulse(ASIN, "US", source))["current"]["est_sales"] == 1
    assert asyncio.run(keywords.keyword_pulse("my bag", "US", source))["detail"]["searchVolume"] == 505
    assert asins.watch_snapshots(source)[0]["ts"] == int(ts * 1000)
    row = keywords.list_keywords(source)[0]
    assert row["data_ts"] == int(ts * 1000) and row["data"]["detail"]["searchVolume"] == 505
    assert not queue.list_tasks(limit=1)
    member.configure(source, enabled=False, node="", cap=10, approved=False, actor="admin")
    assert not asins.watch_snapshots(source)[0]["metrics"]
    assert not keywords.list_keywords(source)[0]["data"]
    assert not service.catalog()["recent"]


def test_workbench_browser_consent_actor_reuse_and_revocation(http, monkeypatch):
    from contextlib import contextmanager

    from app.services.data_gateway import signin, site_browser, state

    @contextmanager
    def window(source, **kw):
        assert source == WEB
        yield SimpleNamespace(goto=lambda url, **args: None)

    calls = []

    def lookup(source, session, kind, query, site, shop, check):
        check()
        calls.append((source, session))
        return {"provider": "sellersprite", "site": site, "kind": kind, "query": query,
                "channel": "visible-grid", "revision": 1, "values": {"est_sales": 13}}, "renewed-example"

    monkeypatch.setattr(site_browser, "window", window)
    monkeypatch.setattr(site_browser, "view", lambda *args: {"ready": True})
    monkeypatch.setattr(site_browser, "authorize", lambda *args: "example-session")
    monkeypatch.setattr(site_browser, "lookup", lookup)
    path = "/api/data-sources/members/" + WEB
    origin = "https://testserver"

    def post(**kw):
        return http.post(path + "/login", json=kw, headers={"origin": origin})

    for bad in ("http://testserver", "https://other.example", ""):
        assert http.post(path + "/login", json={"action": "start"}, headers={"origin": bad}).status_code == 403
    assert http.post(path, json={"enabled": True, "node": member.BUILTIN, "approved": True}).status_code >= 400
    opened = post(action="start")
    assert opened.status_code == 200 and "no-store" in opened.headers["cache-control"]
    key = opened.json()["id"]
    assert post(action="start").status_code == 409
    for name, domain in (("another", origin), ("admin", "https://example.test")):
        with pytest.raises(ServiceError, match="已失效"):
            signin.command(WEB, name, domain, {"id": key, "action": "approve", "approved": True})
    for invalid in ({"approved": 1}, {"cap": True}, {"on_demand": "yes"}):
        assert post(action="approve", id=key, **{"approved": True, **invalid}).status_code == 422
    assert post(action="view", id=key, events=[["goto", "private-test"]]).status_code == 422
    assert "private-test" not in post(action="view", id=key, events=[["bad", "private-test"]]).text
    assert not member.configured() and not calls
    assert post(action="cancel", id=key).status_code == 200
    assert post(action="approve", id=key, approved=True).status_code == 410
    key = post(action="start").json()["id"]
    assert post(action="approve", id=key, approved=True).json()["connected"]
    assert member.permission(WEB)["node"] == member.BUILTIN and not calls
    assert b"example-session" not in state.path().read_bytes()
    assert "example-session" not in http.get("/api/data-sources/members").text
    first = asyncio.run(fetch())
    assert not first["cached"] and first["data"]["monthly_sales"] == 13
    assert asyncio.run(fetch())["cached"] and asyncio.run(fetch(source="stored"))["cached"]
    assert calls == [(WEB, "example-session")] and b"renewed-example" not in state.path().read_bytes()
    pending = post(action="start").json()["id"]
    assert http.post(path, json={"enabled": False}).status_code == 200
    assert post(action="approve", id=pending, approved=True).status_code == 409
    assert not member.configured() and not service.catalog()["recent"]
    with state.db() as c:
        assert not c.execute("SELECT 1 FROM browser_grants").fetchone()


def test_builtin_guard_failure_forgets_login(monkeypatch):
    from app.services.data_gateway import site_browser, state

    member.connect_browser(WEB, "dummy", cap=2, actor="admin", on_demand=True, previous="")

    def stopped(*args):
        raise ServiceError(409, "需要重新登录")

    monkeypatch.setattr(site_browser, "lookup", stopped)
    with pytest.raises(ServiceError, match="重新登录"):
        asyncio.run(fetch())
    assert not member.configured() and not service.catalog()["recent"]
    with state.db() as c:
        assert not c.execute("SELECT 1 FROM browser_grants").fetchone()
    assert member.overview()["channels"][0]["today"] == 1


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
@pytest.mark.timeout(25)
def test_login_socket_does_not_block_or_connect():
    from app.services.data_gateway import site_browser

    with site_browser.window("web:lingxing") as page:
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="""
          <input type="password">
          <script>
            const ws = new WebSocket('wss://example.invalid/ws');
            ws.onopen = () => { document.body.dataset.routed = 'yes'; };
          </script>"""))
        page.goto(site_browser.LOGIN["web:lingxing"])
        # .invalid 没有对应服务器。只有本地拦截的连接能触发 open。
        page.wait_for_selector("body[data-routed=yes]")
        frame = site_browser.view(page, "web:lingxing", False, [])
        if frame.get("pending"):
            page.wait_for_timeout(300)
            frame = site_browser.view(page, "web:lingxing", False, [])
        assert frame["image"] and not frame["ready"]
        page.set_content('<a href="/logout">退出登录</a>')
        assert site_browser.view(page, "web:lingxing", False, [])["ready"]


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1",
                    reason="需显式启用本机 Chromium 验收，所有网页均由测试拦截")
@pytest.mark.parametrize("source,columns,values", [
    (WEB, ["ASIN", "月销量"], [ASIN, "321"]),
    ("web:helium10", ["ASIN", "Child Monthly Sales"], [ASIN, "321"]),
    ("web:lingxing", ["店铺", "站点", "ASIN", "MSKU", "FBA可售"], ["Demo", "CA", ASIN, "Demo-1", "0"]),
])
def test_builtin_offline_real_browser(source, columns, values, monkeypatch):
    """只用本地页面实际输入和提交。验证同一个授权复用、站点切换、表格口径及撤销。"""
    from contextlib import contextmanager
    import json
    from urllib.parse import urlsplit

    from app.core import secrets
    from app.services.data_gateway import signin, site_browser, state

    launch = site_browser.window
    visits = []
    show_listing = False
    login = site_browser.LOGIN[source]
    markup = "<table><tr>" + "".join(f"<th>{k}</th>" for k in columns) + "</tr><tr>"
    markup += "".join(f"<td>{v}</td>" for v in values) + "</tr></table>"

    def offline(route):
        url = route.request.url
        path = urlsplit(url).path
        if url == login:
            body = """<input type=password style="width:140px;height:44px">
            <button style="display:block;width:140px;height:44px" onclick="
              if(document.querySelector('input').value==='sample'){
                localStorage.setItem('session','example-only');
                localStorage.setItem('password','exclude-me');
                location.href='/workspace';
              }">登录</button>"""
        elif path == "/workspace":
            body = '<a href="/logout">退出登录</a><a href="/listing">Listing</a>'
        else:
            visits.append(path)
            body = """<select><option>US</option><option>CA</option></select><input placeholder="ASIN">
              <button onclick="if(localStorage.session==='example-only' && document.querySelector('input').value
              && document.querySelector('select').value==='CA')document.getElementById('r').innerHTML='""" + markup + """'">查询</button>
              <div id="r"></div>"""
            if show_listing and path == "/listing":
                header, cells = markup.split("</tr><tr>")
                body = ('<div class="el-table"><div class="el-table__header-wrapper">' + header +
                        '</tr></table></div><div class="el-table__body-wrapper"><table><tr>' + cells +
                        '</div></div>')
        route.fulfill(content_type="text/html; charset=utf-8", body=body)

    @contextmanager
    def isolated(*args, **kwargs):
        with launch(*args, **kwargs) as page:
            page.route("**/*", offline)
            yield page

    monkeypatch.setattr(site_browser, "window", isolated)

    def send(action, **payload):
        return signin.command(source, "admin", "https://demo.invalid", {"action": action, **payload})

    start = send("start", mobile=True)
    assert not start["ready"] and start["image"] and not member.configured()
    key = start["id"]
    try:
        result = send("view", id=key, events=[["click", [35, 24]], ["text", "sample"], ["click", [38, 85]]])
        for _ in range(10):
            if result["ready"]:
                break
            time.sleep(.2)
            result = send("view", id=key)
        assert result["ready"] and "image" not in result and not visits
        approved = send("approve", id=key, approved=True)
        assert approved["connected"]
    finally:
        if key in signin._active:
            send("cancel", id=key)
    with state.db() as c:
        grant = secrets.decrypt(c.execute("SELECT session FROM browser_grants").fetchone()[0])
        assert "example-only" in grant and "exclude-me" not in grant and json.loads(grant)["tools"]["asin"]
    shop = source == "web:lingxing"

    def run():
        return asyncio.run(service.lookup("lingxing_item" if shop else "monthly_sales", source=source, asin=ASIN,
                                          site="CA", shop="Demo" if shop else "", actor="admin"))

    first = run()
    assert first["data"]["fba_available" if shop else "monthly_sales"] == (0 if shop else 321)
    assert run()["cached"] and len(visits) == 1
    if shop:
        assert products.snapshot()["rows"][0]["site"] == "CA"
        show_listing = True
        with state.db(True) as c:
            c.execute("UPDATE permissions SET next=0")
        data = asyncio.run(products.sync(approved["revision"], "admin"))
        assert data["imported"] == 1 and not data["skipped"] and data["rows"][0]["fba_available"] == 0
        assert run()["cached"] and len(visits) == 2
    member.configure(source, enabled=False, node="", approved=False, cap=10, actor="admin")
    assert not service.catalog()["recent"]


@pytest.mark.parametrize("reason", ["grid", "timeout", "network"])
def test_unavailable_read_preserves_grant_and_can_retry_without_relogin(reason, monkeypatch, caplog):
    from playwright.sync_api import Error
    from app.services.data_gateway import site_browser, state, web_query

    rev = member.connect_browser(WEB, "session-test", cap=2, actor="admin", on_demand=True, previous="")
    calls = []

    def lookup(source, session, kind, query, site, shop, check):
        calls.append(session)
        check()
        if len(calls) == 1:
            if reason == "grid":
                raise web_query.ReadUnavailable(409, "无法核对月销量")
            if reason == "network":
                raise Error("net::ERR_CONNECTION_RESET private-test")
            raise asyncio.TimeoutError("private-test")
        return {"provider": "sellersprite", "site": site, "kind": kind, "query": query,
                "channel": "visible-grid", "revision": 1, "values": {"est_sales": 0}}, "next-session"

    monkeypatch.setattr(site_browser, "lookup", lookup)
    with pytest.raises(ServiceError) as error:
        asyncio.run(fetch())
    assert "private-test" not in str(error.value) + caplog.text
    assert not service.catalog()["recent"] and member.permission(WEB)["rev"] == rev
    assert member.permission(WEB)["on_demand"] and calls == ["session-test"]
    with state.db(True) as c:
        assert c.execute("SELECT status FROM dispatch").fetchall()[0][0] == "failed"
        c.execute("UPDATE permissions SET next=0")
    assert asyncio.run(fetch())["data"]["monthly_sales"] == 0
    assert asyncio.run(fetch())["cached"]
    assert calls == ["session-test", "session-test"] and member.overview()["channels"][0]["today"] == 2
    with pytest.raises(ServiceError, match="秒后查询") as limited:
        asyncio.run(fetch(asin="B0ABC01235"))
    assert limited.value.status_code == 429 and len(calls) == 2


@pytest.mark.parametrize("capture_error", [False, True])
def test_navigation_while_rendering_login_frame_does_not_replay_input(monkeypatch, capture_error):
    from playwright.sync_api import Error, TimeoutError
    from app.services.data_gateway import site_browser

    actions = []

    def wait(**kw):
        if capture_error:
            raise Error("Page.screenshot: Protocol error (Page.captureScreenshot): Unable to capture screenshot")
        raise TimeoutError("private-test")

    p = SimpleNamespace(is_closed=lambda: False, url=site_browser.LOGIN[WEB], screenshot=wait,
                        keyboard=SimpleNamespace(press=actions.append))
    monkeypatch.setattr(site_browser, "logged_in", lambda *_: False)
    frame = site_browser.view(p, WEB, False, [("key", "Enter")])
    assert frame == {"pending": True, "native": False, "domain": "www.sellersprite.com", "ready": False}
    monkeypatch.setattr(site_browser, "logged_in", lambda *_: True)
    assert site_browser.view(p, WEB, False, [])["ready"] and actions == ["Enter"]
    p.url = "https://example.invalid/"
    with pytest.raises(ServiceError):
        site_browser.view(p, WEB, False, [])


@pytest.mark.parametrize("fields,expected", [
    ({"月销量/增长率": "1,234\n+23%", "月销售额": "5,678"}, 1234),
    ({"月销量": "2,468", "子体月销量": "0"}, 0),
    ({"月销量": "2,468", "子体月销量": "--"}, None),
    ({"月销量": "1,234", "月销量/增长率": "29\n0%"}, None),
    ({"月销量/增长率": "12%\n3%"}, None),
    ({"月销量": "1,234", "站点": "日本"}, None),
    ({"月销售额": "5,678"}, None),
    ({"月销量": "990", "ASIN": "B0TEST0002"}, None),
    ({"月销量": "990", "产品信息": "B0TEST0002\n" + ASIN}, None),
    ({"月销量": "990", "产品信息": "父体ASIN：" + ASIN}, None),
])
def test_sprite_compound_fields_do_not_confuse_sales_and_revenue(fields, expected):
    from ivyea_agent.desk.member import mapping
    from app.services.data_gateway import web_tables

    rows = web_tables.sprite_matches([{"产品信息": "Demo\nASIN: " + ASIN, **fields}], "asin", ASIN, "US")
    item = mapping.match("sellersprite", "asin", ASIN, "US", rows)
    assert (item or {}).get("est_sales") == expected


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_web_tools_wait_for_account_then_read_compound_table():
    from app.services.data_gateway import site_browser, web_query, web_tables

    with site_browser.window(WEB) as p:
        url = "https://www.sellersprite.com/v3/competitor-lookup"
        p.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body="""
          <button class="profile-trigger">未登录</button>
          <div class="el-loading-mask is-fullscreen" style="position:fixed;inset:0"></div>
          <select><option>US</option><option>CA</option></select>
          <input placeholder="父(子)体ASIN或产品链接" disabled><button id="submit">立即查询</button>
          <div id="results"></div>
          <script>
            window.clicks=0;
            setTimeout(()=>{
              document.querySelector('.profile-trigger').textContent='Member';
              document.querySelector('.el-loading-mask').remove();
            },400);
            setTimeout(()=>document.querySelector('input').disabled=false,1000);
            document.querySelector('#submit').onclick=()=>{
              clicks++;
              if(document.querySelector('select').value!=='CA')return;
              document.querySelector('#results').innerHTML=`
                <div class="el-table">
                  <div class="el-table__header-wrapper"><table><tr>
                    <th>产品信息</th><th>月销量<br>增长率</th><th>月销售额</th>
                  </tr></table></div>
                  <div class="el-table__body-wrapper"><table>
                    <tr><td>Demo<br>${document.querySelector('input').value}</td><td>2,135<br>-30%</td><td>89000</td></tr>
                    <tr><td>Demo<br>B0TEST0002</td><td>345<br>10%</td><td>6789</td></tr>
                  </table></div>
                </div>`;
            };
          </script>"""))
        tool = site_browser._QueryPage(p, "CA", "sellersprite", lambda: None)
        values, channel = web_query.sprite_lookup(tool, "asin", ASIN, "CA", url, lambda: None)
        assert values == {"est_sales": 2135} and channel == "visible-grid" and p.evaluate("clicks") == 1
        p.set_content("""<table><tr><th>店铺</th><th>国家</th><th>MSKU / FNSKU</th><th>ASIN</th>
           <th>FBA 可售</th><th>近 30 天销量</th><th>价格</th></tr>
           <tr><td>Demo</td><td>美国</td><td>Demo-1<br>X0TEST0012</td><td>B0TEST0001</td>
           <td>0</td><td>308</td><td>$19.99</td></tr></table>""")
        rows = web_tables.listing_rows(p, (*products.SHOP_COLUMNS, *products.SITE_COLUMNS), 100)
        assert products.items(rows) == [{"asin":"B0TEST0001","site":"US","shop":"Demo","msku":"Demo-1",
                                        "fba_available":0,"units_30d":308,"price":19.99}]


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
@pytest.mark.parametrize("mode", ["link", "same", "button"])
def test_store_redirect_to_home_uses_only_verified_listing_link(monkeypatch, mode):
    from contextlib import contextmanager
    import json
    from urllib.parse import urlsplit
    from app.services.data_gateway import site_browser

    target = "https://erp.lingxing.com/erp/sc/listing"
    actual = target if mode == "same" else "https://erp.lingxing.com/erp/sales/listing"
    visited = []
    launch = site_browser.window

    def respond(route):
        path = urlsplit(route.request.url).path
        visited.append(path)
        if path == "/erp/sc/listing" and len(visited) == 1:
            # SPA 用前端导航恢复到首页。HTTP 302 的后续请求不再触发 Playwright 路由。
            return route.fulfill(content_type="text/html", body="<script>location.replace('/erp/home')</script>")
        if path == "/erp/home":
            body = """<nav><div>首页</div><div id="sales">销售</div><div>FBA</div><div>采购</div></nav>
                <a href="https://example.invalid/listing">Listing</a>
                <a href="/erp/sales/edit">编辑</a><button onclick="location.href='/edit'">Listing</button>"""
            if mode == "button":
                body += """<div role="menu" hidden><div role="menuitem"
                    onclick="location.href='/erp/sales/listing?temporary=private-test'">Listing</div></div>
                    <script>sales.onmouseenter=()=>setTimeout(()=>document.querySelector('[role=menu]').hidden=false,700)</script>"""
            else:
                body += f'<a href="{actual}?temporary=private-test" hidden>Listing</a>'
        else:
            body = """<table><tr><th>店铺</th><th>国家</th><th>ASIN</th><th>MSKU/FNSKU</th><th>价格</th></tr>
              <tr><td>Demo</td><td>美国</td><td>B0TEST0001</td><td>Demo-1<br>X0TEST0012</td><td>$19.90</td></tr>
              <tr><td>Demo</td><td>美国</td><td>B0TEST0002</td><td>X0TEST0022</td><td>$0.99</td></tr></table>"""
        route.fulfill(content_type="text/html; charset=utf-8", body=body)

    @contextmanager
    def mock(*args, **kwargs):
        with launch(*args, **kwargs) as page:
            page.route("**/*", respond)
            yield page

    monkeypatch.setattr(site_browser, "window", mock)
    storage = {"cookies": [], "origins": [{"origin":"https://erp.lingxing.com",
                "localStorage":[{"name":"session","value":"demo"}]}]}
    session = json.dumps({"storage": storage, "tools": {"asin": target}})
    (rows, skipped), renewed = products.read_listing(session, lambda: None)
    assert rows == [{"asin":"B0TEST0001","site":"US","shop":"Demo","msku":"Demo-1","price":19.9}]
    assert skipped == 1 and json.loads(renewed)["tools"]["asin"] == actual
    assert "private-test" not in renewed and visited == ["/erp/sc/listing", "/erp/home", urlsplit(actual).path]


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_listing_navigation_ignores_ambiguous_menus_and_actions():
    from app.services.data_gateway import site_browser

    with site_browser.window("web:lingxing") as p:
        for html in (
            '<nav><button>Listing</button><button>商品列表</button></nav>',
            '<form><nav><button>Listing</button></nav></form>',
            '<div role="menu"><a role="menuitem" href="https://example.invalid/">Listing</a></div>',
            '<nav><button>编辑 Listing</button></nav>',
            '<div role="menu"><button role="menuitem" hidden>Listing</button></div>',
        ):
            p.set_content(html)
            assert products._listing_button(p) is None


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_web_sprite_keyword_waits_for_button_and_checks_signed_out_response():
    from ivyea_agent.desk.member import browser
    from app.services.data_gateway import site_browser, web_query

    hits = []
    url = "https://www.sellersprite.com/v3/keyword-miner"

    def serve(route):
        if route.request.url == url:
            route.fulfill(content_type="text/html; charset=utf-8", body="""
             <select><option>US</option></select>
             <input placeholder="输入关键词" oninput="document.querySelector('button').disabled=false">
             <div class="word"><span class="name">in</span></div>
             <button disabled onclick="history.replaceState(null,'','/v3/keyword-miner/');fetch('/api/keyword/search')">立即查询</button>""")
        else:
            hits.append(1)
            if len(hits) == 2:
                route.fulfill(status=401, json={"error": "private-test"})
            else:
                route.fulfill(json={"data": {"rows": [
                    {"site":"CA","keyword":"sample","searchVolume":123},
                    {"site":"US","keyword":"sample","searchVolume":789},
                ]}})

    with site_browser.window(WEB) as page:
        page.route("**/*", serve)
        tool = site_browser._QueryPage(page, "US", "sellersprite", lambda: None)

        def query():
            return web_query.sprite_lookup(tool, "keyword", "sample", "US", url, lambda: None)

        assert query() == ({"monthly_search_volume":789}, "page-json")
        with pytest.raises(browser.Halt, match="登录失效"):
            query()
        assert len(hits) == 2
        page.evaluate("""()=>document.body.insertAdjacentHTML('beforeend','<span>CA</span>')""")
        with pytest.raises(browser.Halt, match="站点"):
            web_query._sprite_guard(tool,url,"US")
        page.locator("body > span").evaluate("e=>e.remove()")
        page.locator(".word > .name").evaluate("e=>e.innerText='安全验证'")
        with pytest.raises(browser.Halt, match="验证码"):
            web_query._sprite_guard(tool,url,"US")


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_erp_approve_keeps_the_same_window_until_confirmed(monkeypatch, http):
    from contextlib import contextmanager
    from app.services.data_gateway import signin, site_browser, state

    launch = site_browser.window
    opens = []

    @contextmanager
    def isolated(*args, **kwargs):
        with launch(*args, **kwargs) as p:
            opens.append(1)
            p.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body="""
              <script>history.replaceState({},'', '/erp/home?next=/login');</script>
              <div class="ak-sidebar-item">销售</div><div class="ak-sidebar-item">采购</div>
              <button style="position:absolute;left:0;top:0;width:120px;height:48px"
                onclick="localStorage.setItem('app','demo');document.querySelector('aside').remove()">完成验证</button>
              """))
            yield p

    original = site_browser.authorize
    checks = []

    def verify(p, source):
        checks.append(1)
        if len(checks) == 1:
            p.evaluate("""document.body.insertAdjacentHTML('beforeend','<aside>安全验证</aside>')""")
        return original(p, source)

    monkeypatch.setattr(site_browser, "window", isolated)
    monkeypatch.setattr(site_browser, "authorize", verify)

    def send(action, **kw):
        return http.post("/api/data-sources/members/web:lingxing/login",
                         json={"action": action, **kw}, headers={"origin": "https://testserver"})

    opened = send("start").json()
    key = opened["id"]
    try:
        assert opened["ready"]
        until = signin._active[key].until
        resume = send("approve", id=key, approved=True)
        assert resume.status_code == 409 and resume.json()["resume"] and "revision" not in resume.json()
        assert "no-store" in resume.headers["cache-control"] and signin._active[key].until == until
        assert send("approve", id=key, approved=True).status_code == 409 and len(checks) == 1
        frame = send("view", id=key).json()
        assert frame["id"] == key and not frame["ready"] and frame["image"]
        assert send("view", id=key, events=[["click", [20, 20]]]).json()["ready"]
        with state.db() as c:
            assert not c.execute("SELECT 1 FROM browser_grants").fetchone()
            assert not c.execute("SELECT 1 FROM dispatch").fetchone()
        grant = send("approve", id=key, approved=True)
        assert grant.json()["connected"] and grant.json()["revision"] == member.shop_status()["rev"]
        assert len(opens) == 1 and len(checks) == 2
    finally:
        if key in signin._active:
            send("cancel", id=key)


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_erp_auth_waits_for_navigation_and_storage_without_trusting_blank_home():
    import json
    from app.services.data_gateway import site_browser

    source = "web:lingxing"
    with site_browser.window(source) as p:
        p.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8",
                                           body='<a href="/logout" hidden>退出登录</a>'))
        p.goto("https://erp.lingxing.com/erp/home")
        assert not site_browser.logged_in(p, "lingxing")
        p.set_content("<div>首页 销售 FBA 仓库</div>")
        with pytest.raises(site_browser.LoginPending) as err:
            site_browser.authorize(p, source, timeout=0)
        assert err.value.reason == "storage"
        p.evaluate("""()=>{
          document.body.innerHTML='';
          setTimeout(()=>document.body.innerHTML='<div>首页 销售 FBA 仓库</div>',250);
          setTimeout(()=>localStorage.setItem('app','example-only'),1150);
        }""")
        data = json.loads(site_browser.authorize(p, source))
        assert data["storage"]["origins"][0]["localStorage"] == [{"name":"app","value":"example-only"}]
        p.set_content('<div>首页 销售 FBA 仓库</div><input type="password">')
        with pytest.raises(site_browser.LoginPending) as err:
            site_browser.authorize(p, source)
        assert err.value.reason == "form"
        p.goto("https://example.invalid/erp/home")
        with pytest.raises(ServiceError, match="离开原网站"):
            site_browser.authorize(p, source)


@pytest.mark.parametrize("first,amount,recent,expected", [
    ("1,234", "$3,456.78", True, 1234), ("0", "0", True, 0), ("100", "€345", False, None),
    ("--", "889", True, None), ("", "889", True, None), ("9%", "35", True, None),
    ("900", "30%", True, None), ("345", "", True, None), ("345", "5\n10", True, None),
])
def test_sprite_child_units_require_recent_period_and_separate_amount(first, amount, recent, expected):
    from ivyea_agent.desk.member import mapping
    from app.services.data_gateway import web_tables

    row = {"产品信息": "Demo\n" + ASIN, "月销量": "9999", "销量(父)/增长率": "9999\n30%",
           "子体销量/子体销售额": f"{first}\n{amount}"}
    rows = web_tables.sprite_matches([row], "asin", ASIN, "US", recent=recent)
    item = mapping.match("sellersprite", "asin", ASIN, "US", rows)
    assert (item or {}).get("est_sales") == expected


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_sprite_current_headers_and_date_selector():
    from app.services.data_gateway import site_browser, web_query, web_tables
    from ivyea_agent.desk.member import mapping

    url = "https://www.sellersprite.com/v3/competitor-lookup"
    with site_browser.window(WEB) as page:
        page.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body="""
          <select><option>US</option></select>
          <div class="el-select date-select">最近30天
            <ul hidden><li class="el-select-dropdown__item selected"><span> 最近30天 </span></li></ul>
          </div>
          <input placeholder="父(子)体ASIN或产品链接"><button id="submit">立即查询</button>
          <div class="el-table"><div class="el-table__header-wrapper"><table><thead><tr>
            <th class="table-info"><span>产品信息</span> &nbsp; <span> 数据解释 </span></th>
            <th>销量(父)<br>增长率</th><th>销售额</th><th> 子体销量 <br> 子体销售额 </th>
          </tr></thead></table></div><div class="el-table__body-wrapper"><table><tbody></tbody></table></div></div>
          <script>
            window.submits=0;
            document.querySelector('#submit').onclick=()=>{
              submits++;
              fetch('/product/search');
              setTimeout(()=>document.querySelector('tbody').innerHTML=
                '<tr><td>Demo<br>B0ABC01234<br>DemoBrand</td><td>9,999<br>15%</td><td>$988,000</td><td>123<br>$5,699</td></tr>',800);
            };
          </script>"""))
        page.route("**/product/search", lambda r: r.fulfill(json={
            "data": [{"asin": ASIN, "site": "US", "monthlySales": 9999}]
        }))
        tool = site_browser._QueryPage(page, "US", "sellersprite", lambda: None)
        result = web_query.sprite_lookup(tool, "asin", ASIN, "US", url, lambda: None)
        assert result == ({"est_sales": 123, "parent_units_30d": 9999, "parent_revenue_30d": 988000,
                           "child_revenue_30d": 5699, "parent_growth_pct": 15}, "visible-grid")
        assert page.evaluate("submits") == 1
        page.evaluate("document.querySelector('.selected').innerText='2026-02'")
        rows = web_tables.sprite_rows(page, "asin", ASIN, "US")
        assert rows and not mapping.match("sellersprite", "asin", ASIN, "US", rows)
        page.set_content("""<table><tr><th>关键词&nbsp; 数据解释</th><th>月搜索量<br>增长率</th></tr>
            <tr><td>desk lamp</td><td>2,345<br>15%</td></tr></table>""")
        rows = web_tables.sprite_rows(page, "keyword", "desk lamp", "US")
        assert mapping.match("sellersprite", "keyword", "desk lamp", "US", rows) == {"monthly_search_volume":2345}
        page.set_content("""<table><tr><th>关键词&nbsp; 数据解释</th><th>月搜索量<br><br>增长率</th>
          <th>标题<br>密度</th><th>广告<br>竞品数</th><th>PPC竞价<br>精准</th></tr>
          <tr><td><div class="cell"><div class="info"><span class="title"><span class="el-tooltip">desk lamp</span>
          推荐</span></div><div>台灯</div></div></td><td>12,345<br><br>-1.2%</td>
          <td>22</td><td>91</td><td>$1.23<br>$1.15<br>$2.35</td></tr></table>""")
        rows = web_tables.sprite_rows(page, "keyword", "desk lamp", "US")
        assert mapping.match("sellersprite", "keyword", "desk lamp", "US", rows) == {"monthly_search_volume":12345}
        assert (rows[0]["title_density"], rows[0]["ad_products"], rows[0]["ppc_bid"]) == (22,91,1.23)
        assert not web_tables.sprite_rows(page,"keyword","desk","US")


@pytest.mark.parametrize("shown,amount,minimum", [
    ("8K+", "$82K+", 8000), ("1.5K+", "€15K+", 1500), ("300+", "$11K+", 300),
    ("1,000+", "$20,000+", 1000), ("N/A", "$12K+", None), ("8K", "$82K+", None),
    ("$8K+", "$82K+", None), ("8K+", "18%", None), ("8K+", "", None), ("0+", "N/A", None),
])
def test_sprite_badge_and_parent_id_with_lower_bound(shown, amount, minimum):
    from app.services.data_gateway import web_tables

    row = {"产品信息": "Demo\nASIN: " + ASIN + " 畅 销\n父ASIN：B0TEST0002\n品牌: Demo",
           "子体销量/子体销售额": f"{shown}\n{amount}", "月销量": "98765"}
    item, = web_tables.sprite_matches([row], "asin", ASIN, "US", recent=True)
    assert item.get("est_sales_min") == minimum
    assert not web_tables.sprite_matches([row], "asin", "B0TEST0002", "US", recent=True)
    assert not web_tables.sprite_matches([row], "asin", ASIN, "US")[0].get("est_sales_min")


@pytest.mark.parametrize("label", ["父ASIN：", "父体 ASIN", "父 ASIN: "])
def test_wrapped_parent_id_never_identifies_child(label):
    from app.services.data_gateway import web_tables

    row = {"产品信息": f"Demo\n{label}\n{ASIN}", "子体销量": "123"}
    stats = {}
    assert not web_tables.sprite_matches([row], "asin", ASIN, "US", recent=True, stats=stats)
    assert stats == {"parent": True, "identified": 0}
    row["产品信息"] = "子 ASIN:\nB0TEST0002 畅销\n" + row["产品信息"]
    assert not web_tables.sprite_matches([row], "asin", ASIN, "US", recent=True, stats=stats)
    assert stats == {"parent": True, "identified": 1}
    assert web_tables.sprite_matches([row], "asin", "B0TEST0002", "US", recent=True)[0]["monthlySales"] == "123"


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_sprite_minimum_reaches_warehouse_and_stays_separate_from_estimate(monkeypatch):
    from contextlib import contextmanager
    import json
    from app.services.data_gateway import site_browser

    launch = site_browser.window
    visits = []

    @contextmanager
    def isolated(*args, **kwargs):
        with launch(*args, **kwargs) as page:
            visits.append(1)
            page.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body="""
              <select><option>US</option></select>
              <div class="el-select date-select">最近30天<ul hidden>
                <li class="el-select-dropdown__item selected">最近30天</li></ul></div>
              <input placeholder="父(子)体ASIN或产品链接">
              <button onclick="document.querySelector('tbody').hidden=false">立即查询</button>
              <table><thead><tr><th>产品信息&nbsp; 数据解释</th><th>销量(父)<br>增长率</th>
                <th>子体销量<br>子体销售额</th></tr></thead>
                <tbody hidden>
                <tr><td>Demo<br>ASIN: B0TEST0002<br>父ASIN：B0ABC01234</td><td>9,876</td><td>1K+<br>$9K+</td></tr>
                <tr><td>Demo<br>ASIN: B0ABC01234<span>畅 销</span><br>父ASIN：B0TEST0003</td>
                <td>9,876<br>12%</td><td>8K+<br>$82K+</td></tr>
              </tbody></table>"""))
            yield page

    monkeypatch.setattr(site_browser, "window", isolated)
    saved = {"tools":{"asin":"https://www.sellersprite.com/v3/competitor-lookup"},
             "storage":{"cookies":[], "origins":[{"origin":"https://www.sellersprite.com",
                         "localStorage":[{"name":"app","value":"sample"}]}]}}
    member.connect_browser(WEB, json.dumps(saved), cap=1, actor="admin", on_demand=False, previous="")
    response = asyncio.run(fetch())
    assert response["data"] == {"asin": ASIN, "monthly_sales_min": 8000, "title": "Demo",
                                "parent_asin": "B0TEST0003", "parent_units_30d": 9876,
                                "child_revenue_min": 82000, "parent_growth_pct": 12}
    assert response["persisted"] and "下限" in response["definition"]
    again = asyncio.run(fetch(source="stored"))
    assert again["cached"] and again["data"] == response["data"]
    card = asyncio.run(service.lookup("product_detail", source=WEB, asin=ASIN, cache_only=True))["data"]
    assert card["est_sales_min"] == 8000 and card.get("est_sales") is None and len(visits) == 1


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="仅使用隔离的 Chromium")
def test_lingxing_fixed_columns_join_by_id_and_30day():
    from app.services.data_gateway import site_browser, web_tables

    def grid(side, headings, rows):
        cols = "".join(f'<th colid="c{i}">{label}</th>' for i, label in enumerate(headings))
        cells = "".join('<tr rowid="'+key+'">' + "".join(f'<td colid="c{i}">{s}</td>' for i,s in enumerate(rec)) +
                        "</tr>" for key,rec in rows)
        return (f'<div class="vxe-table--{side}-wrapper"><table class="vxe-table--header"><tr>{cols}</tr></table>'
                f'<table class="vxe-table--body">{cells}</table></div>')

    with site_browser.window(LX) as p:
        main = grid("main", ["FBA可售", "价格", "7|14|30天销量"], [
            ("b", ["7", "$\u200b19.99", "1 | 2 | 3"]), ("a", ["0", "$ 45.67", "5 | 10 | 22"])])
        left = grid("fixed-left", ["MSKU/FNSKU", "ASIN", "店铺/国家"], [
            ("a", ["BLUE<br>F1", ASIN, "Demo<br>美国"]), ("b", ["RED<br>F2", ASIN, "Demo<br>美国"])])
        p.set_content('<div class="vxe-table">'+main+left+'</div>')
        def read():
            return web_tables.listing_rows(p, (*products.SHOP_COLUMNS, *products.SITE_COLUMNS), 100)
        rows = read()
        assert not products.items(rows)
        assert [(r["msku"], r["price"], r["units_30d"], r["fba_available"]) for r in products.items(rows, by_sku=True)] == [
            ("RED",19.99,3,7), ("BLUE",45.67,22,0)]
        p.evaluate("""()=>document.querySelector('.vxe-table--fixed-left-wrapper tr[rowid]').setAttribute('rowid','b')""")
        assert not read()


def test_manual_refresh_and_daily_plan_share_current_grant(http, monkeypatch):
    from app.services.data_gateway import refresh, site_browser, state
    rev = member.connect_browser(WEB, "example", cap=4, actor="admin", on_demand=False, previous="")
    calls = []

    def lookup(source, session, kind, query, site, shop, check):
        check()
        calls.append(query)
        return ({"provider":"sellersprite","kind":kind,"query":query,"site":site,"channel":"visible-grid",
                 "revision":1, "values":{"est_sales":len(calls), "price":31.99}}, "example")
    monkeypatch.setattr(site_browser,"lookup",lookup)
    assert member.views()[0]["direct"]
    assert asyncio.run(fetch(workbench=True))["data"]["monthly_sales"] == 1
    assert asyncio.run(fetch(workbench=True))["cached"]
    with state.db(True) as c:
        c.execute("UPDATE permissions SET next=0")
    assert asyncio.run(fetch(force=True,workbench=True))["data"]["monthly_sales"] == 2
    assert asyncio.run(fetch(source="stored"))["data"]["monthly_sales"] == 2
    path = "/api/data-sources/refresh"
    args = {"scope":"competitor", "site":"US","revision":rev}
    url=path+"?scope=competitor&site=US"
    assert not http.get(url).json()["enabled"] and len(calls) == 2
    for bad in ({"clock":"24:00"}, {"zone":"../../etc/passwd"}, {"scope":"listing"}, {"action":"other"},
                {"revision":"c"*16}, {"script":"denied"}):
        assert http.post(path,json={**args,"action":"enable",**bad}).status_code >= 400
    asins.add_watch(ASIN, "US", WEB)
    asins.add_watch("B0TEST0002", "CA", WEB)
    asins.add_watch("B0TEST0003", "US", WEB, kind="own")
    plan=http.post(path,json={**args,"action":"enable","clock":"07:15","zone":"Asia/Shanghai"}).json()
    assert plan["enabled"] and plan["due"] > time.time() and plan["zone"]=="Asia/Shanghai"
    assert not refresh._claim(WEB,time.time())
    due = refresh._claim(WEB,plan["due"])
    assert due and not refresh._claim(WEB,plan["due"])
    with state.db(True) as c:
        c.execute("UPDATE permissions SET next=0")
    asyncio.run(refresh.run(due))
    assert not refresh._claim(WEB,plan["due"])
    result=http.get(url).json()
    assert result["status"]=="done" and result["done"]==1 and result["due"]>plan["due"]
    assert calls == [ASIN]*3
    assert http.post(path,json={**args,"action":"run"}).json()["status"] == "queued"
    assert http.post(path,json={**args,"action":"run"}).status_code==409
    assert http.post(path,json={**args,"action":"stop"}).json()["status"]=="stopped"
    assert not http.post(path,json={**args,"action":"disable"}).json()["enabled"]
    cap_url=f"/api/data-sources/members/{WEB}/cap"
    assert http.post(cap_url,json={"cap":19,"revision":rev}).status_code == 410
    with state.db(True) as c:
        c.execute("UPDATE permissions SET cap=1,next=0")
    assert member.overview()["channels"][0]["cap"] is None
    assert asyncio.run(fetch(force=True,workbench=True))["data"]["monthly_sales"]==4
    assert member.permission(WEB)["rev"] == rev and asyncio.run(fetch())["cached"]
    member.connect_browser(WEB,"changed",cap=2,actor="admin",on_demand=False,previous=rev)
    assert http.post(cap_url,json={"cap":25,"revision":rev}).status_code==410
    assert http.get(url).json()["status"]=="idle" and not refresh._claim(WEB,plan["due"]+86500)


def test_daily_store_multiple_skus_no_single_fallback(http,monkeypatch):
    from app.services.data_gateway import refresh

    rev=member.connect_browser(LX,"example",actor="admin",cap=2,on_demand=False,previous="")
    item={"asin":ASIN,"site":"US","shop":SHOP,**LX_FIELDS}
    def read(session,check):
        return ([item,{**item,"msku":"BOX2","fba_available":8}],0),"renewed"
    monkeypatch.setattr(products,"read_listing",read)
    plan=refresh.change("listing","",rev,"enable","08:30","UTC")
    job=refresh._claim(LX,plan["due"])
    asyncio.run(refresh.run(job))
    assert refresh.get("listing","")["status"]=="done"
    assert sorted(r["fba_available"] for r in products.snapshot()["rows"]) == [0,8]
    assert http.get("/api/data/lingxing_item",params=ITEM).status_code==409
    assert not refresh._claim(LX,plan["due"])


def test_selection_web_source_listed_once_with_both_registries():
    from app.services.selection import source_choice, sources

    assert WEB in source_choice.keyword_sources.SOURCES and sources.REGISTRY[WEB].explicit
    before, = [o for o in source_choice.options() if o["id"] == WEB]
    assert not before["ready"]
    member.connect_browser(WEB, "example", actor="admin", cap=None, on_demand=False, previous="")
    rows = source_choice.options()
    assert len(rows) == len({o["id"] for o in rows})
    web, = [o for o in rows if o["id"] == WEB]
    assert web["ready"] and web["note"] == "直接查已授权网页"
    assert source_choice.pick(WEB) == WEB and sources.primary() != WEB


def test_selection_direct_reuses_verified_sample_and_deduplicates_parents(monkeypatch):
    from app.services.data_gateway import sprite_research
    from app.services.selection import service as selection, source_warehouse, source_choice, sources
    rev=member.connect_browser(WEB,"example",actor="admin",cap=10,on_demand=False,previous="")
    calls=[]
    async def research(grant,q,site):
        calls.append(q)
        assert grant["rev"]==rev
        return [{"asin":a,"parent_asin":p,"price":35.5,"parent_units_30d":u,"review_count":53,"rating":4.4,
                 "parent_revenue_30d":v, "est_sales_min":100,"title":"Example"}
                for a,p,u,v in [(ASIN,"B0TEST1000",250,5000),("B0TEST1001","B0TEST1000",250,5000),
                                ("B0TEST2001","B0TEST2000",900,25000)]]
    monkeypatch.setattr(sprite_research,"research",research)
    monkeypatch.setattr(source_choice.keyword_sources,"SOURCES",{})
    assert source_choice.pick(WEB)==WEB and sources.primary()!=WEB
    out=asyncio.run(selection.discover(selection.DiscoverReq(source=WEB,site="US",query="desk lamp")))
    row,=out["items"]
    assert row["top100_units"]==1150 and row["sample"]==2 and row["top100_revenue"]==30000
    async def verify():
        async with sources.open_session(WEB) as s:
            report,_ = await s.market(row["node_id"],"US")
            assert report["report"]["top100_units"]==1150 and len((await s.competitors(row["node_id"],"US"))[0])==2
            with pytest.raises(ServiceError):
                await s.market(row["node_id"],"CA")
            member.connect_browser(WEB,"other",actor="admin",cap=10,on_demand=False,previous=rev)
            with pytest.raises(ServiceError):
                await s.market(row["node_id"],"US")
    asyncio.run(verify())
    assert calls==["desk lamp"] and source_warehouse.configured()


def test_warehouse_category_id_reuses_only_the_matching_live_sample(monkeypatch):
    from app.services.data_gateway import sprite_research
    from app.services.selection.source_warehouse import WarehouseSelection

    rev = member.connect_browser(WEB, "test", actor="admin", cap=None, on_demand=False, previous="")

    async def research(grant, query, site):
        assert grant["rev"] == rev and query == "desk lamp"
        return [{"asin": ASIN, "parent_asin": "B0TEST1000", "parent_units_30d": 150}]

    monkeypatch.setattr(sprite_research, "research", research)

    async def verify():
        reader = WarehouseSelection()
        assert (await reader.top_node_id(" ", "US"))[1]
        rows, _ = await reader.discover("name", "desk lamp", "US", {})
        node, error = await reader.top_node_id(" desk lamp ", "US")
        assert not error and node == rows[0]["node_id"] and reader.spent() == 1
        other, error = await reader.top_node_id("desk lamp", "CA")
        assert not error and other != node and reader.spent() == 2
        assert (await reader.candidate_for(other, "desk lamp", "CA"))["sample"] == 1
        member.connect_browser(WEB, "new", actor="admin", cap=None, on_demand=False, previous=rev)
        with pytest.raises(ServiceError):
            await reader.top_node_id("desk lamp", "CA")

    asyncio.run(verify())


def _test_board(monkeypatch, rev, seen, unit):
    from app.services.data_gateway import sprite_rank

    async def fetch(grant, site, progress, *, query="", path=""):
        assert grant["rev"] == rev
        if query:
            seen.append(query)
        topic = query or seen[-1]
        key = {"mat": "1:22", "lamp": "1:11", "desk lamp": "1:11"}[topic]
        assert not path or path == key
        progress(1, 1, 1)
        return {"items": [{"asin": ASIN, "parent_asin": "B0TEST1000", "parent_units_30d": len(seen)*unit,
                           "path": key, "title": topic, "category_rank": 5, "category_name": topic}],
                "pages": 1, "scanned": 1, "available": 1}
    monkeypatch.setattr(sprite_rank, "fetch", fetch)


def test_market_on_demand_and_daily_use_same_sample(http, monkeypatch):
    from app.services.data_gateway import refresh
    rev = member.connect_browser(WEB, "example", actor="admin", cap=10, on_demand=False, previous="")
    seen = []

    _test_board(monkeypatch, rev, seen, 215)
    path = "/api/data-sources/refresh"
    url = path + "?scope=market&site=US"
    args = {"scope":"market", "revision":rev, "site":"US", "query":"desk lamp", "action":"run"}
    assert http.get(url).json()["status"] == "idle" and seen == []
    assert http.post(path, json={**args, "query": "https://invalid.test"}).status_code == 422
    assert http.post(path, json=args).json()["status"] == "queued"
    assert http.post(path, json={**args,"query":"test"}).status_code == 409
    asyncio.run(refresh.run(refresh._claim(WEB, time.time())))
    assert http.get(url).json()["sample"][0]["units"] == 215
    plan = http.post(path, json={**args, "action":"enable", "zone":"America/Los_Angeles"}).json()
    assert http.post(path, json={**args, "query":"other"}).status_code == 409
    asyncio.run(refresh.run(refresh._claim(WEB, plan["due"])))
    assert http.get(url).json()["sample"][0]["units"] == 430
    assert seen == ["desk lamp"]*2
    member.connect_browser(WEB, "new", actor="admin", cap=10, on_demand=False, previous=rev)
    assert "sample" not in http.get(url).json() and not http.get(url).json()["enabled"]


def test_new_listing_single_uses_same_verified_rows(monkeypatch):
    from app.services.data_gateway import products
    import json
    saved = json.dumps({"tools":{"asin":"https://erp.lingxing.com/#/erp/sc/listing"}})
    item = {"asin":ASIN,"site":"US","shop":"Demo","msku":"Demo-1","fba_available":3}
    rows = [item, {**item, "site":"CA"}]
    monkeypatch.setattr(products,"read_listing",lambda sess, check: ((rows,0), "sample"))
    def lookup():
        return products.lookup("web:lingxing",saved,"asin",ASIN,"US","Demo",lambda:None)
    result, renewed = lookup()
    assert renewed == "sample" and result["values"] == {"msku":"Demo-1","fba_available":3}
    rows.append({**item,"msku":"Demo-2"})
    with pytest.raises(member.UnavailableGrid):
        lookup()


def test_warehouse_selection_report_uses_sample_without_external_calls(monkeypatch):
    from app.services.selection import engine, export, source_warehouse, service as selection, source_choice
    member.connect_browser(WEB, "sample", actor="admin", cap=10, on_demand=False, previous="")
    monkeypatch.setattr(source_choice.keyword_sources, "SOURCES", {})
    monkeypatch.setattr(engine, "_sem", None)

    async def rate(cur):
        return {"rate": 6.70, "currency": cur, "updated": "test", "stale": False}

    async def offline(result, agent):
        return {"text":"", "error":"测试未启用模型"}

    async def keyword(self, text, site):
        return {"search_volume":3800}, [], []

    monkeypatch.setattr(engine.fx,"cny_per",rate)
    monkeypatch.setattr(engine,"_ai",offline)
    monkeypatch.setattr(source_warehouse.WarehouseSelection,"keyword",keyword)

    async def evaluate():
        s = source_warehouse.WarehouseSelection()
        node, _ = s._remember([{"asin":ASIN,"parent_asin":"B0TEST0002","price":29.95,
                                "parent_units_30d":125,"est_sales_min":50}],"lamp","US")
        meta = await selection.create_job(selection.JobReq(source=WEB, node_id=node, site="US", name="lamp", keyword="lamp"))
        await engine._tasks[meta["id"]]
        return engine.get(meta["id"])

    job = asyncio.run(evaluate())
    assert job["status"] == "done", job.get("error")
    r = job["result"]
    assert r["market"]["top100_units"] == 125 and r["market"]["top100_revenue"] is None
    assert r["competition"]["video_share"] is None and r["competition"]["a_plus_share"] is None
    assert "样本父体" in job["report_md"] and "本次约扣" not in job["report_md"]
    assert "样本父体" in export.to_html(r) and export.to_xlsx(r)[:2] == b"PK"


def test_shop_reports_numbers_report_import_and_grant(http):
    from io import BytesIO
    from openpyxl import Workbook
    from app.services.data_gateway import shop_reports, store_fields

    rev = member.connect_browser(LX, "test", actor="admin", cap=None, on_demand=False, previous="")
    root = "/api/data-sources/lingxing-reports/"
    row = {"店铺": "测试", "国家": "美国", "币种": "USD", "ASIN": ASIN, "MSKU": "SKU-X", "销量":"32",
           "销售额":"$1,000.00", "结算毛利润":"$\u200e-12.00", "毛利率":"-1.2%", "促销折扣":"$(3)",
           "广告费":"-$24", "广告销售额":"$120", "广告订单量":"0", "页面备注":"not-saved"}
    shop_reports.save(rev, "settlement", [row], pages=1, period=("2026-03-01","2026-03-03"))
    data = http.get(root+"settlement", params={"revision":rev})
    assert data.headers["cache-control"]=="private, no-store"
    result = data.json()
    assert result["period"]==["2026-03-01","2026-03-03"] and result["skipped"]==0
    assert result["rows"]==[{"shop": "测试","site": "US","currency": "USD","asin": ASIN,"msku": "SKU-X","units": 32,
                                "sales": 1000,"profit": -12,"margin": -.012,"discount": -3,"signed_ads_cost": -24,"ads_cost": 24,"ads_sales": 120,"ads_orders": 0,
                                "acos": .2,"roas": 5,"tacos": .024}]
    assert store_fields.numeric("-$-3","sales") is None
    assert store_fields.numeric("2.5","units") is None and store_fields.numeric("--","sales") is None
    with pytest.raises(ServiceError):
        shop_reports.save(rev,"settlement",[{}])
    assert shop_reports.snapshot(rev,"settlement")["rows"]==result["rows"]

    def send(kind, body, name="list.csv"):
        return http.post(root+kind+"/import", params={"revision":rev}, files={"upload":(name,body)})

    csv = "广告活动名称,广告花费,点击量,广告销售额,币种,备注\n测试广告,37.5,15,150,USD,private\n合计,37.5,15,150,USD,private"
    assert send("campaign",csv.encode("gb18030")).json()["imported"]==1
    assert send("campaign",b"junk","bad.xlsx").status_code==422
    assert send("campaign","广告活动,花费,Spend\n一,1,2").status_code==422
    assert send("campaign","广告活动,花费\n=cmd(),1.25").status_code==409
    assert send("settlement",csv).status_code==422
    imported = shop_reports.snapshot(rev,"campaign")
    assert "private" not in str(imported) and imported["rows"][0]["cpc"]==2.5 and imported["rows"][0]["acos"]==.25
    book = Workbook()
    book.active.append(["优惠券名称","结束时间","折扣率","状态"])
    book.active.append(["测试活动","2026/11/11",0.15,"已结束"])
    stream = BytesIO()
    book.save(stream)
    assert send("promotion",stream.getvalue(),"promo.xlsx").json()["imported"]==1
    assert shop_reports.snapshot(rev,"promotion")["rows"][0]["end"]=="2026-11-11"
    assert http.get(root+"bad",params={"revision":rev}).status_code==422
    new = member.connect_browser(LX,"new",actor="admin",cap=None,on_demand=False,previous=rev)
    assert http.get(root+"campaign",params={"revision":rev}).status_code==409
    assert not shop_reports.snapshot(new,"campaign")["rows"]


def test_store_report_jobs_share_dispatch_and_allow_stop(http,monkeypatch):
    from app.services.data_gateway import refresh, shop_reports
    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    path = "/api/data-sources/refresh"
    args = {"scope":"fba","site":"","revision":rev}
    assert http.post(path,json={**args,"action":"run","site":"US"}).status_code==422
    assert http.post(path,json={**args,"action":"run","scope":"promotion"}).status_code==422
    assert http.post(path,json={**args,"action":"run"}).json()["status"]=="queued"
    plan = refresh.change("settlement","",rev,"enable","08:00","UTC")

    async def sync(revision,kind,progress):
        assert revision==rev
        progress(1,2)
        if kind=="settlement":
            refresh.change(kind,"",rev,"stop")
            progress(2,2)
            pytest.fail("stop did not interrupt")
        assert "1 / 2" in refresh.get("fba","")["detail"]
        return shop_reports.save(rev,kind,[{"仓库":"A","MSKU":"SKU","FBA可售":0,"历史供货天数":"12天"}],pages=2)

    monkeypatch.setattr(shop_reports,"sync",sync)
    job = refresh._claim(LX,time.time())
    assert not refresh._claim(LX,time.time())
    asyncio.run(refresh.run(job))
    assert refresh.get("fba","")["status"]=="done"
    assert shop_reports.snapshot(rev,"fba")["rows"][0]["days"]==12
    asyncio.run(refresh.run(refresh._claim(LX,plan["due"])))
    assert refresh.get("settlement","")["status"]=="stopped"
    assert not refresh._claim(LX,plan["due"]) and member.permission(LX)["rev"]==rev


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_verified_multi_page_report_with_tour():
    from app.services.data_gateway import site_browser, store_grid

    def pane(cls, columns):
        head = "".join(f'<th colid="{key}">{key}</th>' for key in columns)
        row = "".join(f'<td colid="{key}">{value}</td>' for key,value in columns.items())
        return f"""<div class="vxe-table--{cls}-wrapper">
            <table class="vxe-table--header"><tr>{head}</tr></table>
            <table class="vxe-table--body"><tr rowid="1">{row}</tr></table></div>"""

    html = '<input class="el-range-input" value="2026-01-02"><input class="el-range-input" value="2026-01-06">'
    html += '<div class="vxe-table">'+pane("main", {"销售额":"$20", "结算毛利润":"-$1"})
    html += pane("fixed-left", {"MSKU":"demo", "ASIN":ASIN, "店铺":"测试店"})+'</div>'
    html += """<div class="el-dialog__wrapper init-dialog" style="position:fixed;inset:0;z-index:25">
       <div class="el-dialog__header">【结算利润】功能升级指引</div>
       <div class="el-dialog__footer"><button onclick="this.parentElement.parentElement.remove()">下一条 1/2</button></div>
       </div><div class="el-pagination">共 2 条<span class="el-pagination__sizes"><input value="1条/页"></span>
      <li class="number active">1</li><button class="btn-next">下页</button></div>
      <div class="driver-popover" style="position:fixed;inset:0">
        <button class="driver-popover-next-btn" onclick="this.parentElement.remove()">知道了</button></div>
      <script>document.querySelector('.btn-next').onclick=()=>{
        document.querySelector('.number').textContent='2';
        setTimeout(()=>document.querySelector('td[colid=MSKU]').textContent='demo-2',850);
      }</script>"""
    with site_browser.window(LX) as page:
        page.route("**/*",lambda route:route.fulfill(content_type="text/html; charset=utf-8",body=html))
        page.goto(store_grid.ORIGIN+store_grid.PATHS["settlement"])
        rows,pages,period=store_grid.read_pages(page,"settlement",lambda:None)
        assert [r["MSKU"] for r in rows]==["demo","demo-2"] and pages==2 and period==("2026-01-02","2026-01-06")
        page.evaluate("""()=>document.body.insertAdjacentHTML('afterbegin',
          '<div class="el-dialog__wrapper init-dialog"><div class="el-dialog__header">请确认权限</div></div>')""")
        with pytest.raises(ServiceError,match="本人确认"):
            store_grid.dismiss_guide(page)
        page.locator(".number").evaluate("e=>e.textContent='1'")
        page.locator(".btn-next").evaluate("e=>e.disabled=true")
        with pytest.raises(ServiceError,match="下一页"):
            store_grid.read_pages(page,"settlement",lambda:None)


def test_warehouse_store_projections_and_shared_refresh(http, monkeypatch):
    from app.services.data_gateway import refresh, shop_reports
    from app.services import store_insights_service as insights

    def fail_api(*a, **kw):
        pytest.fail("本机看板不得访问 OpenAPI")

    monkeypatch.setattr(insights, "_stores", fail_api)
    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    root = "/api/data-sources/lingxing-boards/"

    def read(kind, **params):
        result = http.get(root+kind, params=dict(revision=rev, **params))
        assert result.status_code == 200 and result.headers["cache-control"] == "private, no-store"
        return result.json()

    def action(kind, cmd="ensure"):
        return http.post("/api/data-sources/refresh", json={"scope": kind, "revision": rev, "action": cmd}).json()

    assert not read("profit")["rows"]
    assert refresh.get("settlement", "")["status"] == "idle"
    queued = action("settlement")
    assert queued["status"] == "queued" and action("settlement")["updated"] == queued["updated"]
    job = refresh._claim(LX, time.time())
    assert action("settlement")["status"] == "running"
    row = {"店铺":"测试","站点":"US","币种":"USD","ASIN":ASIN,"MSKU":"S-1","销售额":125,"毛利":25,
           "广告费":-10,"广告销售额":50,"广告订单":2}
    shop_reports.save(rev, "settlement", [row,{**row,"MSKU":"S-2"},{**row,"ASIN":"-","MSKU":"S-3"},
                                         {**row,"站点":"CA","币种":"CAD","毛利":-1}],period=("2026-03-01","2026-03-07"))
    refresh._record(job, "done", 1, 1, 0, "")
    assert action("settlement")["status"] == "done"
    profit = read("profit")
    assert profit["days"] == 7 and profit["without_asin"] == 1 and profit["summary"] == {"asins": 2, "losing": 1, "stores": 2}
    us = profit["rows"][1]
    card = next(s for s in profit["stores"] if s["sid"] == us["sid"])
    assert (card["sales"], card["ads_cost"], card["profit"], card["without_asin"]) == (375, 30, 75, 1)
    assert us["sales"] == 250 and us["tacos"] == .08 and us["margin"] == .2 and us["sid"] < 0
    ads = read("ads")
    assert len(ads["by_campaign"]) == 4 and ads["totals"]["spend"] is None
    assert ads["report"] == "settlement" and ads["totals"]["clicks"] is None
    single = read("ads",sid=us["sid"])
    assert single["totals"]["spend"] == 30 and single["totals"]["acos"] == .2
    shop_reports.save(rev, "campaign",[{"广告活动":"测试广告","币种":"USD","花费":20,"销售额":50,"点击量":10}])
    assert read("ads")["totals"]["cpc"] == 2
    assert read("ads",report="settlement")["report"] == "settlement"
    assert not read("promo")["items"]
    shop_reports.save(rev, "promotion", [{"活动名称":"夏日","状态":"已结束","结束日期":"2026-05-05"}])
    assert not read("promo")["items"]
    item = read("promo",include_ended=True)["items"][0]
    assert item["end_at"] is None and item["end_local"] == "2026-05-05"
    shop_reports.save(rev,"fba",[{"仓库":"测试仓","ASIN":ASIN,"MSKU":"Z","FBA可售":100,"在途":20,
                                  "可售天数":20,"271-330天库龄":2,"331-365天库龄":4}])
    from app.routers import asin as asin_route
    monkeypatch.setattr(insights, "cached_for_asin", fail_api)
    monkeypatch.setattr(asin_route, "_is_admin", lambda: False)
    assert "store" not in http.get("/api/asin/"+ASIN, params={"store_source":"web"}).json()
    monkeypatch.setattr(asin_route, "_is_admin", lambda: True)
    result = http.get("/api/asin/"+ASIN,params={"store_source":"web"}).json()
    assert result["store"]["profit"]==profit["rows"] and result["store"]["inventory"][0]["msku"]=="Z"
    assert not http.get("/api/asin/B0NOITEM22",params={"store_source":"web"}).json()["store"]["profit"]
    stock = read("inventory",target_days=60,warn_days=25)["rows"][0]
    assert stock["daily_sales"] == 5 and stock["restock"] == 180 and stock["age_181_365"] == 6
    assert stock["status"] == "low" and stock["store"] == "测试仓" and stock["reserved"] is None
    assert read("inventory",target_days=24)["rows"][0]["restock"] == 0
    assert action("fba")["status"] == "idle"
    with monkeypatch.context() as patch:
        # 移动快照读取时间，不改变测试进程时钟。
        get = cache.get

        def yesterday(*args):
            value, stamp = get(*args)
            return value, stamp - 86401

        patch.setattr(cache, "get", yesterday)
        assert action("fba")["status"] == "queued"
        failed = refresh._claim(LX, time.time())
        refresh._record(failed, "failed", 1, 0, 1, "读取失败")
        assert action("fba")["status"] == "failed"
        assert read("inventory")["quality"] == "stale"
        assert read("inventory")["rows"][0]["restock"] is None
        assert action("fba", "run")["status"] == "queued"
    assert action("listing")["status"] == "queued"
    assert action("listing","stop")["status"] == "stopped" and action("listing")["status"] == "stopped"
    assert action("listing","run")["status"] == "queued"
    new = member.connect_browser(LX, "new", actor="admin", cap=None, on_demand=False, previous=rev)
    for kind in ("profit","ads","promo","inventory"):
        assert http.get(root+kind,params={"revision":rev}).status_code == 409
    assert not http.get(root+"inventory",params={"revision":new}).json()["rows"]


def test_campaign_scopes_warehouse_and_refresh(http, monkeypatch):
    from app.services.data_gateway import ads_grid, refresh, shop_reports, site_browser
    from app.services.data_gateway.web_query import ReadUnavailable

    for url in ("http://ads.lingxing.com/home", "https://ads.lingxing.com.fake.test/home",
                "https://ads.lingxing.com:8443/erp/login", "https://x@ads.lingxing.com/home",
                "https://ads.lingxing.com/ad_report/edit"):
        assert not site_browser.ads_path(url)
    assert site_browser.ads_path(site_browser.ADS_ORIGIN + "/erp/login?from=erp") == "/erp/login"
    assert not site_browser._url_allowed("lingxing", site_browser.ADS_ORIGIN + "/home", True)
    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    root = "/api/data-sources/"
    rows = [
        {"币种":"USD","活动编号":"17400000000000001","广告活动":"灯饰","状态":"已启用","店铺":"青屿","站点":"US",
         "广告类型":"SP","投放方式":"自动","服务状态":"投放中","预算":"$30.00","花费":"$2.50","广告销售额":"$10",
         "广告订单":1,"广告销量":2,"直接销售额":7,"直接订单":1,"点击":5,"曝光量":100},
        {"币种":"USD","活动编号":"17400000000000002","广告活动":"灯饰","状态":"已暂停","店铺":"青屿","站点":"US",
         "花费":"--","广告销售额":"--","点击":0,"曝光量":0,"广告订单":0},
    ]
    ads_grid.verify_summary(rows, {"广告销售额":"$10","点击":5})
    with pytest.raises(ReadUnavailable, match="汇总"):
        ads_grid.verify_summary(rows, {"点击":6})
    with pytest.raises(ReadUnavailable, match="店铺"):
        ads_grid.normalize_rows([{"店铺":"其他-US"}], ("青屿-US",))

    def read(**params):
        result = http.get(root+"lingxing-boards/ads", params=dict(revision=rev, **params))
        assert result.status_code == 200
        return result.json()

    scope = "campaign_7d"
    def request(action):
        return http.post(root+"refresh", json={"scope":scope, "revision":rev, "action":action}).json()

    shop_reports.save(rev, "campaign", [{"广告活动":"导入","币种":"USD","花费":15}], origin="import")
    assert read()["origin"] == "import" and not read(report="campaign", days=7)["by_campaign"]
    assert http.get(root+"lingxing-boards/ads", params={"revision":rev,"days":2}).status_code == 422
    assert request("ensure")["status"] == "queued"
    assert refresh.targets(refresh._claim(LX,time.time())) == [None]
    assert request("ensure")["status"] == "running"
    request("stop")

    async def sync(revision, kind, progress):
        assert revision == rev and kind == scope
        progress(1,1)
        return shop_reports.save(rev, scope, rows, period=["2026-01-01","2026-01-07"])
    monkeypatch.setattr(shop_reports, "sync", sync)
    assert request("run")["status"] == "queued"
    asyncio.run(refresh.run(refresh._claim(LX, time.time())))
    assert request("ensure")["status"] == "done"
    result = read(report="campaign", days=7)
    assert result["campaign_count"] == 2 and result["incomplete"] == 1
    assert result["scope"]["days"] == 7 and result["origin"] == "visible-grid"
    a,b = result["by_campaign"]
    assert a["campaign_id"] != b["campaign_id"] and a["targeting_type"] == "自动"
    assert a["direct_orders"] == 1 and a["direct_sales"] == 7 and a["ad_units"] == 2
    assert a["serving_status"] == "投放中" and a["daily_budget"] == 30
    assert b["state"] == "已暂停" and b["spend"] is None and b["orders"] == 0
    assert result["quality"] == "partial" and result["totals"]["acos"] is result["totals"]["cpc"] is None
    assert a["acos"] == .25 and a["cpc"] == .5
    complete = [rows[0], {**rows[1], "花费": 0, "广告销售额": 0}]
    shop_reports.save(rev, scope, complete, period=["2026-01-01", "2026-01-07"])
    result = read(report="campaign", days=7)
    a,b = result["by_campaign"]
    assert b["spend"] == 0 and result["quality"] == "complete" and result["incomplete"] == 0
    assert result["totals"]["acos"] == .25 and result["totals"]["cpc"] == .5
    assert read()["totals"] == result["totals"] and read(report="import")["totals"]["spend"] == 15
    assert not read(report="campaign", days=14)["by_campaign"]
    for bad in ([rows[0],rows[0]], [rows[0],{}]):
        with pytest.raises(ServiceError):
            shop_reports.save(rev, scope, bad)
        assert read()["by_campaign"] == [a,b]
    shop_reports.save(rev, "campaign_30d", [rows[0],{**rows[1],"站点":"CA","币种":"CAD","花费":"25"}])
    assert read(days=30)["totals"]["spend"] is None
    assert read(days=30,sid=a["sid"])["totals"]["spend"] == 2.5
    plan = refresh.change(scope, "", rev, "enable", "08:45", "UTC")
    assert not refresh.get("campaign_1d","")["enabled"] and not refresh.get("settlement","")["enabled"]
    asyncio.run(refresh.run(refresh._claim(LX, plan["due"])))
    assert refresh.get(scope,"")["due"] > plan["due"]
    new = member.connect_browser(LX, "other", actor="admin", cap=None, on_demand=False, previous=rev)
    assert not shop_reports.snapshot(new,scope)["rows"]


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_ad_popup_sso_query_and_slow_pagination():
    from app.services.data_gateway import ads_grid, site_browser, store_fields

    origin = site_browser.ADS_ORIGIN
    path = site_browser.CAMPAIGN_PATH
    landing = f"""<div>店铺管理</div><div class="sideBar-container">
      <button class="el-menu-item" onclick="window.open('{origin}/erp/login')">广告</button></div>"""
    nav = f"""<span class="main-title">广告</span>
    <a class="not-root" hidden href="{path}">全部活动</a>
    <script>document.querySelector("span").onmouseenter=()=>setTimeout(
        ()=>document.querySelector('a').hidden=false, 2700)</script>"""
    grid = """<input class="campaign-report-date" value="2026-01-09 - 2026-01-09">
      <div class="daterangepicker"><div class="ranges"><li
       onclick="document.querySelector('input').value='2026-01-03 - 2026-01-09'">最近7天</li></div></div>
      <select multiple name="country"><option selected>美国</option></select>
      <div class="fs-wrap"><select multiple name="Profile">
        <option selected>青屿-US</option><option>云杉-US</option></select>
        <button class="fs-label-wrap">选择</button>
        <button class="fs-selectAll" onclick="document.querySelector('select[name=Profile]').options[1].selected=true">全选</button>
        <a class="fs-save" href="#">确定</a></div>
      <button class="btn-info" onclick="setTimeout(()=>show(1),900)">查询</button>
      <select name="contentTable_length"><option value="1">1</option></select>
      <div class="dataTables_info">共 2 条</div>
      <div class="dataTables_scrollBody"><table id="contentTable"><thead><tr>
      <th></th><th>广告活动</th><th>店铺</th><th>类型</th><th>有效</th><th>服务状态</th><th>预算</th>
      <th>曝光量</th><th>点击</th><th>花费</th><th>广告销售额</th><th>广告订单</th>
      </tr></thead><tbody></tbody></table></div>
      <div class="dataTables_paginate"><span class="paginate_button active">1</span>
      <li class="next"><a href="#" onclick="document.querySelector('.active').textContent=2;setTimeout(()=>show(2),900)">下页</a></li></div>
      <script>
        function show(n){
          const summary='<tr data-campaign_id="0"><td></td><td>汇总</td>'+ '<td></td>'.repeat(5) +
             '<td>20</td><td>2</td><td>$4</td><td>$40</td><td>2</td></tr>';
          document.querySelector('tbody').innerHTML=summary+'<tr data-campaign_id="'+n+'">'+
            '<td><input type="checkbox" class="native select-item"></td><td><a class="m-r-5">灯饰</a></td>'+
            '<td><span class="m-r-5">'+(n===2?'云杉-US':'青屿-US')+'</span></td><td>SP<br>[手动]</td>'+
            '<td><button class="switch-on" onclick="window.changed=true"></button></td><td>投放中</td>'+
            '<td><span class="bid-panel"><input class="price" value="5" data-val="5"></span></td>'+
            '<td>10</td><td>1</td><td>$2</td><td>$20</td><td>1</td></tr>';
        }
        show(9);
      </script>"""
    pages = {ads_grid.HOME: landing, origin+"/erp/login": '<script>location.replace("/home")</script>',
             origin+"/home": nav, origin+path:grid}
    with site_browser.window(LX, storage={"origins":[],"cookies":[]}, campaign=True) as erp:
        def fixture(route):
            if route.request.url in pages:
                route.fulfill(content_type="text/html; charset=utf-8",body=pages[route.request.url])
            else:
                route.abort()
        erp.context.route("**/*",fixture)
        raw,count,dates = ads_grid.read_pages(erp,7,lambda:None)
        assert dates == ("2026-01-03","2026-01-09") and count == 2
        rows,skipped = store_fields.normalize_batch("campaign",raw,web_campaign=True)
        assert not skipped and [row["campaign_id"] for row in rows] == ["1","2"]
        assert rows[1]["shop"] == "云杉" and rows[0]["targeting"] == "手动" and rows[1]["budget"] == 5
        assert not erp.context.pages[1].evaluate("!!window.changed")


def test_bi_web_routes_and_account_isolation(http, monkeypatch):
    from app.services.bi import sync as bi_sync, warehouse as bi_warehouse
    from app.services.data_gateway import performance, performance_grid, refresh
    from app.services import lingxing_openapi

    monkeypatch.setattr(bi_sync, "currency", lambda: "CNY")
    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    d = "2026-01-10"
    params = {"start":d,"end":d}
    bi_warehouse.replace_day(1, d, "CNY", [{"asin":ASIN, "amount":777}])
    assert http.get("/api/bi/overview", params=params).json()["totals"]["amount"] == 777
    monkeypatch.setattr(lingxing_openapi, "is_configured", lambda:pytest.fail("网页不探测 API"))
    web = dict(params, source="web", revision=rev)

    def get(name, **p):
        r = http.get("/api/bi/"+name, params={**web,**p})
        assert r.status_code == 200
        return r.json()
    assert get("status")["dates"] == []
    assert not get("overview")["stores"]
    raw = {"ASIN":ASIN, "日期":d, "品名":"示例", "店铺":"青屿-US",
           "销量":"3","销售额":"￥100","净销售额":"92","订单量":"2","Sessions-Total":"10",
           "广告花费":"￥12.50","广告销售额":"50","订单毛利润":"-￥10","Buybox赢得率":"95%"}
    row = performance_grid.normalize(raw,d,d)
    with pytest.raises(ServiceError):
        performance_grid.normalize({**raw,"日期":"2026-01-11"}, d,d)
    performance.save(rev,"CNY",d,d,[row,{**row,"shop":"云杉-CA","country":"CA","amount":200}])
    performance.save(rev,"USD",d,d,[{**row,"amount":888}])
    status = get("status")
    assert status["coverage"]["rows"]==2 and status["currency"]=="CNY"
    result = get("overview")
    assert result["totals"]["amount"]==300 and result["complete_days"]==1
    assert "prev" not in result and not get("table")["rows"][0].get("amount_delta")
    assert result["totals"]["gross_profit"] is None and result["totals"]["settled_margin"] is None
    assert result["totals"]["acos"]==.25 and result["totals"]["cvr"]==.2
    assert result["totals"]["buy_box"]==.95 and round(result["totals"]["margin"], 6)==-.066667
    assert result["totals"]["margin"] == -20 / 300
    assert get("overview",sids=next(s["sid"] for s in status["stores"] if s["country"]=="US"))["totals"]["amount"]==100
    assert get("table",dim="store")["total"]==2 and get("table",q="找不到")["total"]==0
    assert get("table",q=ASIN)["rows"][0]["item_name"]=="示例"
    prev="2026-01-09"
    performance.save(rev,"CNY",prev,prev,[{**row,"day":prev,"amount":80}])
    assert get("overview")["prev"]["totals"]["amount"]==80
    csv=http.get("/api/bi/export",params=web).content.decode("utf-8-sig")
    assert "青屿-US" in csv and "云杉-CA" in csv and "777" not in csv and "888" not in csv
    assert http.get("/api/bi/overview",params=params).json()["totals"]["amount"]==777
    assert http.get("/api/bi/status",params={"source":"web"}).status_code==409
    assert http.get("/api/bi/table",params={**web,"source":"api"}).status_code==422
    assert refresh.change("performance","",rev,"ensure",query=d+"/"+d+"/1")["status"]=="idle"
    new=member.connect_browser(LX,"changed",actor="admin",cap=None,on_demand=False,previous=rev)
    for kind in ("status","overview","table","export"):
        assert http.get("/api/bi/"+kind,params=web).status_code==409
    assert get("status",revision=new)["coverage"]["rows"]==0


def test_bi_queue_limits_each_browser_read_not_the_requested_period(http, monkeypatch):
    from app.services.data_gateway import performance, refresh
    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    query="2026-10-01/2026-11-05/1"
    def submit(action,value=query):
        return http.post("/api/data-sources/refresh",json={"revision":rev,"action":action,
            "scope":"performance","query":value})
    assert submit("ensure","2026-10-31/2026-01-01/0").status_code==422
    assert submit("ensure").json()["status"]=="queued"
    assert submit("ensure").json()["status"]=="queued"
    seen=[]
    async def sync(revision,dates,progress):
        assert revision==rev
        progress(1,1)
        batch=list(performance.days(*dates))
        assert 0<len(batch)<=30
        seen.extend(batch)
        return {"pages":1,"imported":len(batch),"skipped":0}
    monkeypatch.setattr(performance,"sync",sync)
    for _ in range(3):
        job=refresh._claim(LX,time.time())
        assert job["scope"]=="performance"
        asyncio.run(refresh.run(job))
    assert len(seen)==len(set(seen))==72
    assert refresh.get("performance","")["status"]=="done"
    plan=submit("enable").json()
    job=refresh._claim(LX,plan["due"])
    assert len(list(performance.days(*job["dates"])))==7
    assert submit("stop").json()["status"]=="stopped"
    assert submit("ensure").json()["status"]=="stopped"
    assert submit("run").json()["status"]=="queued"
    member.connect_browser(LX,"changed",actor="admin",cap=None,on_demand=False,previous=rev)
    assert refresh.get("performance","")["status"]=="idle"


def test_bi_verified_inactive_dates_are_covered_without_inventing_rows(http, monkeypatch):
    from app.services.data_gateway import performance, performance_grid as grid
    from app.services.bi import sync as bi_sync

    monkeypatch.setattr(bi_sync, "currency", lambda: "USD")
    rev = member.connect_browser(LX, "example", actor="admin", cap=None, on_demand=False, previous="")
    start, middle, end = "2026-01-01", "2026-01-02", "2026-01-03"
    fields = ["日期", *grid.FIELDS]
    sample = {"日期": middle, "店铺": "青屿-US", "ASIN": ASIN, "销售额": 14, "销量": 2, "订单量": 1}
    monkeypatch.setattr(grid.report_file, "_rows", lambda *_: [fields, [sample.get(k) for k in fields]])
    totals = {"销售额": "14", "销量": "2", "订单量": "1"}

    async def read(*args, **kwargs):
        return grid.parse(b"test", start, end, 1, totals)

    monkeypatch.setattr(member, "listing_page", read)
    def sync():
        return asyncio.run(performance.sync(rev, (start, end), lambda *_: None))

    assert sync()["imported"] == 1
    saved = performance.snapshot(rev, "USD")
    assert sorted(saved) == [start, middle, end] and saved[start][0] == saved[end][0] == []
    assert not performance.missing(rev, f"{start}/{end}/0", False)
    assert performance.missing(rev, f"{start}/{end}/0", True) == [start, middle, end]
    assert performance.status(rev)["coverage"]["rows"] == 1
    params = {"source":"web", "revision":rev, "start":start, "end":end}
    result = http.get("/api/bi/overview", params=params).json()
    assert result["complete_days"] == 3 and result["totals"]["amount"] == 14
    assert not performance.snapshot(rev, "CNY")
    totals["销量"] = "5"
    with pytest.raises(ServiceError):
        sync()
    with pytest.raises(ServiceError):
        performance.save(rev, "USD", start, end, [])
    assert performance.snapshot(rev, "USD") == saved
    # 旧空记录没有核对标记，按缺报处理，不能阻止按需补采。
    store.put_many([(*cache.address(LX, rev, performance.METHOD, start, "USD"),
                     {"rows": [], "channel": "daily-xlsx"})], performance.TTL)
    assert performance.missing(rev, f"{start}/{end}/0", False) == [start]


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需启用本机 Chromium，下载中心由测试页面模拟")
def test_performance_center_filters_by_creation_date_not_report_date():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from app.services.data_gateway import performance_grid as grid, site_browser

    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    prior = (today - timedelta(days=1)).isoformat()
    # 打开下载中心时仍显示前一天。刷新后出现今天创建的昨天单日报表，旧的同名任务不能复用。
    loaded = []
    def fixture(route):
        if route.request.url != grid.store_grid.ORIGIN + grid.CENTER:
            return route.abort()
        end = today.isoformat() if loaded else prior
        loaded.append(end)
        body = f"""
        <p>销售看板</p>
        <input class="el-range-input" value="{prior}"><input class="el-range-input" value="{end}">
        <div class="el-pagination"><li class="number active">1</li>共 1 条
          <span class="el-pagination__sizes"><input value="20 条/页"></span></div>
        <div class="vxe-table--main-wrapper"><table><tbody>
          <tr class="vxe-body--row"><td>1234567890123</td><td>产品表现ASIN（{prior}~{prior}，全部广告）</td>
          <td>{prior}~{prior}</td><td></td><td></td><td></td><td>已完成</td><td></td><td></td></tr>
        </tbody></table></div>"""
        route.fulfill(content_type="text/html; charset=utf-8", body=body)

    with site_browser.window(LX, storage={"origins": [], "cookies": []}, report_download=True) as page:
        page.context.route("**/*", fixture)
        assert page.evaluate("new Date('2026-07-01T16:10:00Z').getDate()") == 2
        assert page.evaluate("new Date('2026-01-01T16:10:00Z').getTimezoneOffset()") == -480
        grid.center(page, lambda: None, initial=True)
        assert loaded == [prior, today.isoformat()]
        assert grid.last_id(page) == 1234567890123


def test_bi_export_requires_daily_file_and_grid_totals():
    from io import BytesIO
    from openpyxl import Workbook
    from app.services.data_gateway import performance_grid as g, site_browser

    day = "2026-12-21"
    sums = {"销售额":"￥‎1,000.01","订单量":"2","销量":"3"}
    labels = ["日期", *g.FIELDS]
    sample = {"日期":day,"ASIN":ASIN,"父ASIN":"B0TEST0099","店铺":"青屿-US","国家":"美国",
              "销量":3,"订单量":2,"销售额":1000.01,"Buybox赢得率":"90.1%","大类排名":"Kitchen：1,700",
              "FBA可售":7,"订单毛利润":-71.3,"广告花费":40.5}
    def xlsx(cols, data):
        book = Workbook()
        book.active.append([k.replace("FBA可售","FBA-可售").replace("B2B销售额","B2B 销售额") for k in cols])
        for entry in data:
            book.active.append([entry.get(k) for k in cols])
        out = BytesIO()
        book.save(out)
        book.close()
        return out.getvalue()

    full = xlsx(labels, [sample])
    row, = g.parse(full,day,day,1,sums)
    assert row["cate_rank"]==1700 and row["afn_fulfillable_quantity"]==7
    assert row["parent_asin"]=="B0TEST0099" and row["buy_box_percentage"]==.901 and row["spend"]==40.5
    assert row["predict_gross_profit"]==-71.3
    for data,count,control in [(full,1,{**sums,"销售额":"1,002.10"}),(full,2,sums),
            (xlsx(labels[1:],[sample]),1,sums),(xlsx(labels,[sample,sample]),2,sums),
            (xlsx(labels,[{**sample,"销售额":None}]),1,sums)]:
        with pytest.raises(ServiceError):
            g.parse(data,day,day,count,control)
    download = "https://report-dl.lingxing.com/path/产品表现ASIN.xlsx"
    assert site_browser.performance_file(download)
    for url in [download.replace("https:","http:"),download.replace(".com",".com.example.org"),
                download.replace("产品表现","其他"),download+".exe",download.replace("https://","https://a@")]:
        assert not site_browser.performance_file(url)

def test_promotion_calendar_is_automatic_separate_and_rev_scoped(http):
    from app.services.data_gateway import promotion_grid as grid, shop_reports

    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    cmd = {"scope":grid.SCOPE, "revision":rev, "site":"", "action":"ensure"}
    root = "/api/data-sources/"
    assert http.post(root+"refresh",json=cmd).json()["status"] == "queued"
    def board(ended=False):
        return http.get(root+"lingxing-boards/promo", params={"revision":rev, "include_ended":ended}).json()

    period = ("2026-03-01","2026-03-07")
    row = {"shop":"示例-US", "codes":["SAVE", "SAVE", "BONUS"], "asins":[ASIN], "state":"Shipped",
           "time":"2026-03-02 12:01:43", "buyer":"never-return", "address":"never-return"}
    grouped = grid.order_codes([row, row, {**row, "state":"Canceled"}, {**row, "codes":["--"]},
                                {**row, "asins":[ASIN,"B0TEST0002"],"codes":["MIX"]}], period)
    assert len(grouped)==3 and sum(r["orders"] for r in grouped)==5
    assert next(r for r in grouped if r["code"]=="MIX")["asin"]==""
    for change in ({"time":"2026-02-28"}, {"shop":""}, {"codes":["=bad"]}):
        with pytest.raises(ServiceError):
            grid.order_codes([{**row,**change}],period)
    shop_reports.save(rev, grid.SCOPE, {"origin":"order-codes","rows":grouped}, period=period)
    info = board()
    assert not info["items"] and info["calendar"]["codes"] == grouped
    assert "never-return" not in str(info)
    shop_reports.save(rev, "promotion", [{"活动名称":"手动补充","结束日期":"2026-03-12"}], origin="import")
    assert board()["calendar"]["codes"] == grouped
    raw = {"shop":"示例", "name":"活动一", "state":"已结束", "id":"TEST-02",
           "time":"开始：2026-03-02 12:01:43 结束：2026-03-06 23:59:59"}
    rows = grid.activities([raw], "优惠券")
    with pytest.raises(ServiceError):
        grid.activities([{**raw,"time":"日期未知"}], "优惠券")
    shop_reports.save(rev, grid.SCOPE, {"origin":"activities","rows":rows},period=period)
    assert not board()["items"] and board()["calendar"]["codes"]==[]
    assert board(True)["items"][0]["promotion_id"] == "TEST-02"
    assert shop_reports.snapshot(rev,"promotion")["rows"][0]["promotion"]=="手动补充"
    shop_reports.save(rev, grid.SCOPE, {"origin":"activities","rows":[]},period=period)
    empty = board()
    assert empty["freshness"]["known"] and not empty["items"]
    new = member.connect_browser(LX, "other", actor="admin", cap=None, on_demand=False, previous=rev)
    assert not shop_reports.snapshot(new, grid.SCOPE)["fetched"]
    assert http.get(root+"lingxing-boards/promo",params={"revision":rev}).status_code==409


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需启用本机 Chromium，验证促销活动和订单两种授权")
@pytest.mark.parametrize("orders", [True, False])
def test_promotion_calendar_browser(orders):
    from app.services.data_gateway import promotion_grid as grid, site_browser

    def fixture(route):
        page = route.request.url.rsplit("/",1)[-1]
        menu = """<div class="sideBar-container"><button class="el-menu-item">销售</button></div>
                  <p>首页 FBA 仓库 统计 销售看板</p>"""
        if page=="listing":
            menu += ('<div class="submenu-block no-auth"><span class="no-auth-name">促销活动</span></div>'
                     '<div class="submenu-block"><a href="orderList">订单列表</a></div>' if orders else
                     '<div class="submenu-block"><a href="schedule">促销活动</a></div>')
        elif page in ("schedule","orderList"):
            menu += """<input class="el-range-input" value="2026-03-01"><input class="el-range-input" value="2026-03-07">
              <div class="el-pagination"><li class="number active">1</li>共 1 条
              <span class="el-pagination__sizes"><input value="20 条/页"></span></div>"""
            if orders:
                heads = ["买家信息","店铺/国家","促销编码","商品信息","订单状态","下单时间","订单号"]
                values = ["private","测试-US",'<span class="el-popover__reference">SAVE</span>',
                          '<div class="order-product-field"><span class="ak-quinary-text">ASIN</span>'
                          '<span class="oneCopyLine">B0ABC01234</span></div>',"Shipped","2026-03-02 14:40:21","private"]
            else:
                menu += "".join(f'<button role="tab" onclick="document.querySelector(\'td\').textContent=this.innerText+1">{t}</button>' for t in grid.TABS)
                heads = ["促销名称","店铺/国家","促销状态","促销时间","促销ID"]
                values = ["节日专场","示例-CA","即将开始","开始：2026-03-01 结束：2026-03-07","T123"]
            menu += '<div class="vxe-table--main-wrapper"><table><thead><tr>'+''.join(f'<th>{h}</th>' for h in heads)
            menu += '</tr></thead><tbody><tr class="vxe-body--row">'+''.join(f'<td>{v}</td>' for v in values)
            menu += '</tr></tbody></table></div>'
        else:
            return route.abort()
        route.fulfill(content_type="text/html; charset=utf-8", body=menu)

    with site_browser.window(LX,storage={"origins":[],"cookies":[]}) as page:
        page.context.route("**/*",fixture)
        payload, pages, dates = grid.read_pages(page, lambda:None)
        assert dates == ("2026-03-01","2026-03-07") and "private" not in str(payload)
        if orders:
            assert pages == 1 and payload["origin"] == "order-codes"
            assert payload["rows"] == [{"code":"SAVE","shop":"测试-US","asin":ASIN,"day":"2026-03-02","orders":1}]
        else:
            assert pages == 4 and payload["origin"] == "activities"
            assert [r["promo_type"] for r in payload["rows"]]==list(grid.TABS)
            assert len({r["promotion"] for r in payload["rows"]})==4


def test_promotion_end_follows_browser_yesterday(http, monkeypatch):
    from datetime import datetime, timezone
    from app.services.data_gateway import store_boards

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 1, 2, tzinfo=timezone.utc).astimezone(tz)

    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    monkeypatch.setattr(store_boards, "datetime", Fixed)
    def board(zone):
        return http.get("/api/data-sources/lingxing-boards/promo", params={"revision": rev, "zone": zone})

    for zone, last in [("Asia/Shanghai", "2025-12-31"), ("America/Los_Angeles", "2025-12-30")]:
        dates = board(zone).json()["performance"]["dates"]
        assert len(dates) == 30 and dates[-1] == last
    assert board("Zone/Unknown").status_code == 422


def test_shop_detail_promotions_inventory(http, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from app.services.data_gateway import performance, performance_grid, shop_reports
    from app.services.bi import sync

    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    d = (datetime.now(ZoneInfo("America/Los_Angeles")).date() - timedelta(days=1)).isoformat()
    labels = {
        "ASIN": ASIN,
        "日期": d,
        "店铺": "青屿-US",
        "销量": 25,
        "订单量": 16,
        "销售额": 300,
        "促销订单量": 2,
        "促销销售额": 80,
        "促销折扣": -7,
        "促销销量": 3,
    }
    performance.save(rev, "USD", d, d, [performance_grid.normalize(labels, d, d)])
    shop_reports.save(
        rev,
        "promotion",
        [
            {
                "活动名称": "夏日",
                "店铺": "青屿",
                "站点": "US",
                "活动预算": 200,
                "已花费": 90,
                "促销销量": 2,
                "促销销售额": 58,
                "结束日期": d,
            }
        ],
        origin="import",
    )
    root = "/api/data-sources/lingxing-boards/"
    info = http.get(root + "promo", params={"revision": rev}).json()
    r = info["performance"]["rows"][0]
    assert r["promotion_amount"] == 80 and r["promotion_volume"] == 3 and r["promotion_orders"] == 2
    assert info["items"][0]["budget_used_pct"] == 45 and info["items"][0]["sales_volume"] == 2
    shop_reports.save(
        rev,
        "fba",
        [
            {
                "仓库": "东",
                "MSKU": "商品1",
                "FBA可售": 20,
                "品名/SKU": "包\nEX1",
                "0-30天库龄": 9,
                "AWD在库": 25,
                "AWD→FBA实际在途": 5,
                "FBA待调仓": 2,
                "FBA计划入库": 3,
            }
        ],
    )
    entry = http.get(root + "inventory", params={"revision": rev}).json()["rows"][0]
    assert entry["name"] == "包" and entry["inbound"] is None
    assert [entry["detail"][k] for k in ("sku", "age_0", "awd_stock", "awd_to_fba", "pending_transfer", "planned")] == [
        "EX1",
        9,
        25,
        5,
        2,
        3,
    ]


def test_local_ad_review_and_tasks(http, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from app.services.data_gateway import ad_detail_grid, ad_tasks, shop_reports
    from app.services import lingxing_ai, lingxing_service, lingxing_operate, lingxing_data
    from app.services.data_gateway.web_query import ReadUnavailable

    rev = member.connect_browser(LX, "fake", actor="admin", cap=None, on_demand=False, previous="")
    day = datetime.now(ZoneInfo("America/Los_Angeles")).date() - timedelta(days=1)
    period = [(day - timedelta(days=6)).isoformat(), day.isoformat()]
    root = "/api/data-sources/"
    raw = {
        "活动编号": "45678",
        "币种": "USD",
        "归因窗口": "7天",
        "归因状态": "已结清",
        "广告活动": "极光计划",
        "广告类型": "SP",
        "状态": "已启用",
        "店铺": "青屿",
        "站点": "US",
        "预算": 20,
        "花费": 133,
        "广告销售额": 240,
        "广告订单": 7,
        "点击": 102,
        "曝光量": 2810,
    }
    profile = ("16789", "青屿-US", "label")
    word = {
        **raw,
        "word": "天气灯",
        "group_id": "1122",
        "group": "灯饰",
        "profile": "16789",
        "bid": "0.90",
        "id": "1123",
    }
    with pytest.raises(ReadUnavailable):
        ad_detail_grid.normalize({**word, "profile": "999"}, profile, False)
    keyword = ad_detail_grid.normalize(word, profile, False)
    assert keyword["bid"] == 0.9 and keyword["acos"] == round(133 / 240, 6)
    # 品牌广告可能只有广告活动链接。可以展示，但不能据此生成 SP 改价指令。
    brand = {k: v for k, v in word.items() if k not in ("group", "group_id")}
    with pytest.raises(ReadUnavailable):
        ad_detail_grid.normalize(brand, profile, False)
    brand_row = ad_detail_grid.normalize({**brand, "类型": "SB"}, profile, False)
    assert "group_id" not in brand_row and brand_row["ad_type"] == "SB"
    assert ad_detail_grid.normalize({**brand, "类型": "SBV"}, profile, False)["ad_type"] == "SBV"
    assert not ad_tasks.ad_advice.suggest("keywords_7d", brand_row, 30, {})["plan"]
    term = ad_detail_grid.normalize({**word, "id": "一个文本关键词"}, profile, True)
    assert "id" not in term and term["word"] == "天气灯"
    for scope, rows in (("terms_7d", [term]), ("keywords_7d", [keyword]), ("campaign_7d", [raw])):
        shop_reports.save(rev, scope, rows, period=period)
        assert (
            http.post(root + "refresh", json={"revision": rev, "scope": scope, "action": "ensure"}).status_code == 200
        )
        params = {"revision": rev, "scope": scope, "goal": 30}
        data = http.get(root + "ad-advice", params=params).json()
        assert (
            data["items"][0]["plan"].get("op")
            == {"terms_7d": None, "keywords_7d": "keyword_bid", "campaign_7d": "campaign_budget"}[scope]
        )
    base = dict(**params, fingerprint=data["fingerprint"])
    ids = [data["items"][0]["id"]]
    command = dict(**base, ids=ids, ai=True)
    assert http.post(root + "ad-tasks", json=command).status_code == 409

    async def analyze(provider, prompt):
        assert not any(s in prompt for s in ("极光计划", "青屿", "45678"))
        return '[{"index":0,"priority":"高","advice":"检查归因期","after":700}]'

    async def invalid(provider, prompt):
        return '[{"index":77,"priority":"高","advice":"无效记录"}]'

    monkeypatch.setattr(lingxing_ai, "_review_generate", invalid)
    assert http.post(root + "ad-advice", json=base).status_code == 502
    assert http.post(root + "ad-advice", json={**base, "shop": "其它店"}).status_code == 409
    monkeypatch.setattr(lingxing_ai, "_review_generate", analyze)
    reviewed = http.post(root + "ad-advice", json={**base, "shop": "青屿"}).json()["items"][0]
    assert reviewed["plan"]["after"] == 17 and "after" not in reviewed["ai"]
    assert http.post(root + "ad-tasks", json={**command, "ids": ["unknown"]}).status_code == 409
    assert http.post(root + "ad-tasks", json={**command, "sid": 1}).status_code == 422
    tid = http.post(root + "ad-tasks", json=command).json()["ids"][0]
    assert http.post(root + "ad-tasks", json=command).json()["ids"] == [tid]
    monkeypatch.setattr(lingxing_service, "is_operate_active", lambda: False)
    monkeypatch.setattr(lingxing_service, "is_master_enabled", lambda: True)
    endpoint = root + "ad-tasks/" + tid

    def update(action="review", note=""):
        return http.post(endpoint, json={"revision": rev, "action": action, "note": note})

    assert update().status_code == 403 and update("done").status_code == 422
    monkeypatch.setattr(lingxing_service, "is_operate_active", lambda: True)
    actual = [21]
    entity = {"currency": "USD"}
    status = {}

    async def fetch(name, args, **kw):
        assert kw["force"]
        if name == "sellers":
            return {"rows": [{"sid": 22, "marketplace_id": "ATVPDKIKX0DER", "name": "青屿", "has_ads_setting": 1}]}
        return {"rows": [{"campaign_id": 45678, "name": "极光计划", "state": "enabled",
                          "daily_budget": actual[0], **entity}], **status}

    async def transfer(payload, source):
        assert payload["sid"] == 22 and payload["target_id"] == "45678" and payload["new_value"] == 17
        assert source == "warehouse:" + tid
        return {"id": "verified-test"}

    saved_get = ad_tasks.hub_settings.get
    monkeypatch.setattr(
        ad_tasks.hub_settings, "get", lambda key: "22" if key == "lingxing_scope_stores" else saved_get(key)
    )
    monkeypatch.setattr(lingxing_data, "fetch_dataset", fetch)
    monkeypatch.setattr(lingxing_operate, "create_manual_ticket", transfer)
    assert update().status_code == 409
    actual[0] = 20
    for entity, status in (({}, {}), ({"currency": "EUR"}, {}), ({"currency": "USD", "sid": 23}, {}),
                           ({"currency": "USD"}, {"partial": True}), ({"currency": "USD"}, {"total": 2})):
        assert update().status_code == 409
    entity, status = {"currency": "USD"}, {}
    assert update().json()["native"] == "verified-test"
    assert update().status_code == 409
    shop_reports.save(rev, "campaign_7d", [raw], period=period)
    assert http.post(root + "ad-tasks", json=command).status_code == 409
    other = member.connect_browser(LX, "other", actor="admin", cap=None, on_demand=False, previous=rev)
    assert not http.get(root + "ad-tasks", params={"revision": other}).json()["items"]
    assert http.get(root + "ad-tasks", params={"revision": rev}).status_code == 409


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_ad_detail_pages_and_empty_shop():
    from app.services.data_gateway import ad_detail_grid as grid, site_browser

    content = """<div class="select-shop-contaign"><div class="shop-name">青屿-US美国</div></div>
      <div class="shop-list"><a data-profile_id="191">青屿-US<span>美国</span></a></div>
      <input class="campaign-report-date" value="2026-01-03 - 2026-01-09">
      <div class="dataTables_info">共 2 条</div><select name="contentTable_length"><option>1</option></select>
      <div class="dataTables_paginate"><span class="paginate_button active">1</span>
        <li class="next"><a onclick="show(2)">下页</a></li></div>
      <div class="dataTables_scrollBody"><table id="contentTable"><thead><tr>
      <th>用户搜索词</th><th>曝光量</th><th>点击</th><th>花费</th><th>广告销售额</th><th>广告订单</th><th>币种</th>
      </tr></thead><tbody></tbody></table></div>
      <script>function show(number){
       document.querySelector(".active").innerText=number;
       setTimeout(()=>{document.querySelector("tbody").innerHTML=
       "<tr><td>--</td><td>6</td><td>2</td><td>$4</td><td>$12</td><td>2</td><td>USD</td></tr>"+
       "<tr data-id='keyword"+number+"'><td><div class='twoLine'>灯"+number+"</div></td>"+
       "<td>3</td><td>1</td><td>$2</td><td>$6</td><td>1</td><td>USD</td></tr>"},520);
      }show(1)</script>"""
    path = site_browser.TERM_PATH
    with site_browser.window(LX, storage={"origins": [], "cookies": []}, campaign=True) as p:
        p.context.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=content))
        p.goto(site_browser.ADS_ORIGIN + path)
        p.locator("tbody tr").first.wait_for()
        profile = grid.profiles(p)[0]
        dates = grid.period(p)
        rows, pages = grid.read_shop(p, True, profile, path, dates, lambda: None)
        assert pages == 2 and [r["word"] for r in rows] == ["灯1", "灯2"]
        assert rows[0]["acos"] == round(2 / 6, 6) and "campaign_id" not in rows[0]
        p.evaluate("""()=>{document.querySelector(".dataTables_info").innerText='';
                     document.querySelector("tbody").innerHTML='<tr><td class="dataTables_empty">没有匹配结果</td></tr>'}""")
        assert grid.read_shop(p, True, profile, path, dates, lambda: None) == ([], 1)


def test_board_ensure_only_missing_per_site_and_scope(monkeypatch):
    from app.services.data_gateway import refresh, site_browser, state
    rev = member.connect_browser(WEB, "example", cap=5, actor="admin", on_demand=False, previous="")
    seen = []

    def lookup(source, session, kind, query, site, shop, check):
        check()
        seen.append((kind, query, site))
        values = {"est_sales": 8} if kind == "asin" else {"monthly_search_volume": 15}
        return ({"provider": "sellersprite", "kind": kind, "query": query, "site": site, "channel": "visible-grid",
                     "revision": 1, "values": values}, "example")

    monkeypatch.setattr(site_browser, "lookup", lookup)
    asins.add_watch(ASIN, "US", WEB)
    asins.add_watch("B0TEST0002", "CA", WEB)
    asins.add_watch("B0TEST0003", "US", WEB, kind="own")
    asins.add_watch("B0TEST0004", "US", WEB)
    keywords.add_keyword("lamp", "US", WEB)
    asyncio.run(fetch(workbench=True))

    def drain():
        with state.db(True) as c:
            c.execute("UPDATE permissions SET next=0")
        job = refresh._claim(WEB, time.time())
        assert job and not refresh._claim(WEB, time.time())
        asyncio.run(refresh.run(job))

    for scope in ["competitor", "keyword"]:
        for _ in range(2):
            assert refresh.change(scope, "US", rev, "ensure")["status"] == "queued"
        drain()
        result = refresh.change(scope, "US", rev, "ensure")
        assert result["complete"] and result["status"] == "done" and result["total"] == 1
        assert not refresh._claim(WEB, time.time())
    assert seen == [("asin", ASIN, "US"), ("asin", "B0TEST0004", "US"), ("keyword", "lamp", "US")]
    # 仅让第一条超过 ASIN 有效期，另一条保留。复读不得把旧观测日期写成今天。
    addr = cache.address(WEB, rev, routing.ASIN, ASIN, "US")
    item, stamp, _ = store.get(addr[0])
    store.put(*addr, item, 90 * 86400, fetched_at=stamp - (cache.schedule()[routing.ASIN]+1)*86400)
    assert refresh.change("competitor", "US", rev, "ensure")["status"] == "queued"
    drain()
    assert seen[3:] == [("asin", ASIN, "US")]
    refresh.change("own", "US", rev, "ensure")
    refresh.change("own", "US", rev, "stop")
    assert refresh.change("own", "US", rev, "ensure")["status"] == "stopped"
    assert not refresh._claim(WEB, time.time())
    with pytest.raises(ServiceError):
        refresh.change("competitor", "US", "0"*16, "ensure")


def test_market_terms_independent_history_no_change_to_daily_plan(monkeypatch):
    from app.services.data_gateway import refresh, site_browser, state
    from app.services.watchlist import market
    rev = member.connect_browser(WEB, "example", cap=5, actor="admin", on_demand=False, previous="")
    seen = []

    def lookup(source, session, kind, query, site, shop, check):
        return ({"provider": "sellersprite", "kind": kind, "query": query, "site": site, "channel": "visible-grid",
                     "revision": 1, "values": {"monthly_search_volume": 21}}, "example")

    monkeypatch.setattr(site_browser, "lookup", lookup)
    _test_board(monkeypatch, rev, seen, 10)

    def change(query, action="ensure"):
        return refresh.change("market", "US", rev, action, query=query)

    def drain(now):
        with state.db(True) as c:
            c.execute("UPDATE permissions SET next=0")
        asyncio.run(refresh.run(refresh._claim(WEB, now)))

    for i, term in enumerate(["lamp", "mat"]):
        asyncio.run(market.add_market_watch(term, "US", WEB))
        assert change(term)["status"] == "queued"
        assert change("other")["job_query"] == term
        drain(time.time())
        r = change(term)
        assert r["complete"] and r["sample"][0]["units"] == (i+1)*10
        assert r["points"][0]["search_volume"] == 21
        if not i:
            plan = change(term, "enable")
    assert change("lamp")["sample"][0]["units"] == 10
    assert not refresh._claim(WEB, time.time())
    drain(plan["due"])
    assert seen == ["lamp", "mat", "lamp"]
    assert change("mat")["sample"][0]["units"] == 20
    assert change("lamp")["points"][0]["total_sales"] == 30
    assert store.clear(WEB) > 0
    assert not refresh.get("market", "US", "lamp").get("sample")
    assert not refresh.get("market", "US", "lamp")["points"]
    with state.db(True) as c:
        c.execute("UPDATE web_refresh SET due=? WHERE scope='market'", (time.time() - 10,))
    assert change("mat")["status"] == "queued"
    drain(time.time())
    next_job = refresh._claim(WEB, time.time())
    assert next_job["query"] == "lamp" and not next_job.get("missing_only")
    assert not refresh.get("market", "CA", "lamp")["points"]
    member.connect_browser(WEB, "new", cap=5, actor="admin", on_demand=False, previous=rev)
    assert not refresh.get("market", "US", "lamp")["points"]


def test_dashboard_uses_parent_means_and_category_snapshot(monkeypatch):
    """本机和 API 大盘共用数据形状，历史、对比组及价格带都要有可核对的数。"""
    from app.services.data_gateway import refresh
    from app.services.data_gateway import market_board
    from app.services.watchlist import market

    rev = member.connect_browser(WEB, "example", cap=5, actor="admin", on_demand=False, previous="")
    term = "desk lamp"
    asyncio.run(market.add_market_watch(term, "US", WEB))
    now = time.time()

    def watch(idx, parent, sales, kind="competitor", site="US"):
        asin = f"B0DEMO{idx:04d}"
        asins.add_watch(asin, site, WEB, kind=kind)
        data = {"asin": asin, "parent_asin": parent, "est_sales_min": 999}
        if sales is not None:
            data["parent_units_30d"] = sales
        assert cache.remember(cache.address(WEB, rev, routing.ASIN, asin, site), {"data": data}, now)

    watch(1, "A", 240, "own")
    watch(2, "B", 400)
    watch(3, "B", 400)
    watch(4, "C", 100)
    watch(5, "D", None)
    watch(6, "E", 312)
    watch(7, "E", 313)
    watch(8, "F", 333, site="CA")
    node = "10:255"
    for day in (1, 0):
        rows = [{"asin": p, "parent_asin": p, "units": 20-i, "price": 10+i, "rank": i+1, "path": node}
                for i, p in enumerate("BCDEFG" if day else "GBCDEH")]
        current = {"rows": rows, "path": node, "choices": [{"path": node, "name": "Lamps", "count": 6}]}
        assert cache.remember(market_board.address(rev, "US", term), current, now-day*86400)
        assert cache.remember(market_board.address(rev, "US", node, True), current, now-day*86400)

    r = refresh.get("market", "US", term)
    assert len(r["points"]) == 2 and r["points"][-1]["total_sales"] == 105
    assert r["own"] == []  # A 不在有效范围
    assert [p["value"] for p in r["competitor"]] == [18.5, 17.5]  # B、C、D、E 各一次，使用本榜销量
    cat = r["category"]
    assert cat["summary"] == {"count": 6, "avg_price": 12.5, "total_sales": 105}
    assert sum(b["count"] for b in cat["bands"]) == 6 and sum(b["sales"] or 0 for b in cat["bands"]) == 105
    assert cat["changes"]["new_entrants"] == ["H"]
    assert cat["changes"]["movers"] == [{"asin": "G", "from": 6, "to": 1, "diff": -5}]
    asins.add_watch("B0DEMO0009", "US", WEB)
    pending = refresh.targets({"scope": "market", "query": term, "site": "US", "rev": rev, "missing_only": True})
    assert pending == [("volume", term), ("asin", "B0DEMO0009")]
    member.connect_browser(WEB, "another", cap=5, actor="admin", on_demand=False, previous=rev)
    other = refresh.get("market", "US", term)
    assert not other["own"] and not other["competitor"] and "category" not in other


def test_market_rank_scope_ignores_fuzzy_cache_and_separates_anchors(http):
    from app.services.data_gateway import market_board, market_ranks, refresh, state
    from app.services.selection.source_warehouse import SAMPLE, sample_address

    rev = member.connect_browser(WEB, "test", actor="admin", cap=None, on_demand=False, previous="")
    term = "desk lamp"
    stamp = time.time()
    old = cache.address(WEB, rev, SAMPLE, "legacy", "US")
    assert cache.remember(old, {"data": [{"rank": 1, "units": 999}]}, stamp,
                          related=[(*sample_address(rev, term, "US"), {"node": "legacy", "units": 999})])
    with state.db(True) as c:
        c.execute("INSERT INTO web_market VALUES(?,?,?,?,?)", ("US", rev, term, "legacy", stamp))
    initial = refresh.get("market", "US", term)
    assert "sample" not in initial and initial["points"] == []

    def row(i, title, units, node="50:55", rank=12, **extras):
        return {"asin": f"B0TEST{i:04d}", "parent_asin": f"P0TEST{i:04d}", "title": title, "price": 20+i,
                "parent_units_30d": units, "category_name": "Desk Lamps" if node == "50:55" else "Cables",
                "path": node, "category_rank": rank, **extras}

    items = [
        row(1, "Desk Lamp white", 100), row(2, "Desk Lamp black", 50, rank=1),
        row(3, "Cable for desk lamp", 400, node="50:60", rank=2),
        row(4, "Kitchen lamp", 900, node="70:71"), row(5, "desk lamp twin", 100, parent_asin="P0TEST0001"),
        row(6, "desk lamp", 900, rank=9), row(7, "Desk Lamp", 110, parent_asin="P0TEST0006", rank=9),
        row(8, "desk lamp", None, est_sales_min=1000), row(9, "Desk Lamp", 80, rank=12),
    ]
    batch = {"items": items, "pages": 2, "scanned": 9, "available": 9}
    exact = market_ranks.precise(batch, term)
    assert exact["path"] == "50:55" and len(exact["rows"]) == 4
    assert cache.remember(market_board.address(rev, "US", term), exact, stamp)
    anchor = market_ranks.ranked({**batch, "items": items+[row(10, "Reading light", 500, rank=102)]}, "50:55")
    assert anchor["positions"] == 2
    assert cache.remember(market_board.address(rev, "US", "50:55", True), anchor, stamp)
    data = refresh.get("market", "US", term)
    assert [r["rank"] for r in data["sample"]] == [1, 12, 12]
    assert [r["units"] for r in data["exact"]["sample"]] == [100, 80, 50]
    assert data["points"][0]["total_sales"] == 230
    assert data["category"]["summary"]["total_sales"] == 230
    assert abs(sum(p["share"] for p in data["sample"]) - 100) < .01
    assert [p["units"] for p in data["exact"]["related"]] == [400]
    assert cache.get(old, 3600)[0]["data"][0]["units"] == 999
    for q in ("empty", "unknown"):
        assert not refresh.get("market", "US", q).get("sample")
    assert not refresh.get("market", "DE", term).get("sample")
    args = {"scope": "market", "revision": rev, "site": "US", "query": term, "action": "ensure"}
    url = "/api/data-sources/refresh"
    assert http.post(url, json={**args, "category_path": "10:11"}).status_code == 409
    assert http.post(url, json={**args, "category_path": "50:60", "action": "run"}).status_code == 422
    other = http.post(url, json={**args, "category_path": "50:60"}).json()
    assert other["node_id"] == "60" and other["status"] == "queued"
    assert not other.get("sample") and other["exact"]["category"]["summary"]["total_sales"] == 400


def test_rank_path_and_keyword_ambiguity():
    from app.services.data_gateway import market_ranks, sprite_rank

    meta = {"paths": [["10", "Office"], ["10:11", "Home Light"]],
            "ranks": [["10", "5", "Office"], ["11", "1,010", "Desk Lamps"]]}
    assert sprite_rank.detail(meta, "US") == {"path": "10:11", "category_name": "Desk Lamps", "category_rank": 1010}
    assert "category_rank" not in sprite_rank.detail({**meta, "ranks": meta["ranks"][:1]}, "US")
    assert not sprite_rank.detail({**meta, "paths": [["10:11?url=X", "Unknown"]]}, "US")
    rows = [{"title": "Desk Lamp", "asin": f"B0TEST{i:04d}", "parent_asin": f"P0TEST{i:04d}",
             "parent_units_30d": 90, "path": p, "category_rank": 8, "category_name": "Lighting"}
            for i, p in enumerate(("10:11", "10:12"))]
    assert not market_ranks.precise({"items": rows}, "desk lamp")["path"]
    with pytest.raises(ServiceError):
        market_ranks.precise({"items": rows}, "desk chair")
    with pytest.raises(ServiceError):
        market_ranks.ranked({"items": rows}, "10:13")


def test_same_category_accessories_keep_real_rank_and_do_not_affect_shares():
    from app.services.data_gateway import market_board, market_ranks

    node = "1:2"
    rows = [
        {"title": title, "category_name": "Outdoor Cameras", "path": node, "rank": rank, "bsr": rank,
         "asin": f"B0DEMO{rank:04d}", "parent_asin": f"P0DEMO{rank:04d}", "units": sales, "price": price}
        for rank, title, sales, price in [
            (1, "Outdoor Camera with Solar Panel", 100, 20),
            (2, "Tree Mount for Outdoor Camera", 900, 2),
            (4, "Camera Mount", 400, 10),
            (5, "Outdoor Camera", 300, None),
            (6, "SD Card Reader", 300, 10),
        ]
    ]
    panel = market_board._panel([({"path": node, "rows": rows}, time.time())],
                                {"own": {"B0DEMO0002"}, "competitor": {"P0DEMO0005"}}, {}, node)
    assert [r["rank"] for r in panel["sample"]] == [1, 5]
    assert [r["share"] for r in panel["sample"]] == [25, 75]
    assert not panel["own"] and panel["competitor"][0]["value"] == 300
    assert [r["bsr"] for r in panel["related"]] == [2, 4, 6]
    assert [r["sales"] for r in panel["category"]["bands"]] == [100, 300]
    assert panel["category"]["bands"][1]["label"] == "未标价"
    assert panel["category"]["summary"]["avg_price"] == 20
    assert [r["rank"] for r in market_ranks.split({"rows": rows}, node)[0]] == [1, 2]
    assert not market_ranks._accessory({"category_name": "Camera Mounts", "title": "Tree Mount for Camera"})


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="需显式启用本机 Chromium 验收")
def test_rank_detail_is_bound_to_its_product_and_site():
    from app.services.data_gateway import site_browser, sprite_rank, sprite_research

    with site_browser.window(WEB) as page:
        page.set_content("""
          <table><thead><tr><th>产品信息</th><th>销量(父)</th></tr></thead>
          <tbody>
            <tr><td>Desk Lamp<br>ASIN: B0TEST0001<br>父ASIN: P0TEST0001</td><td>131</td></tr>
            <tr><td colspan="2">
              <a href="https://www.sellersprite.com/v3/product-research?market=US&amp;nodeIdPaths=%5B%2210%3A12%22%5D&amp;monthName=bsr_sales_nearly">Lighting</a>
              <div class="product-rank">
                <div>#3 in Lighting<a href="https://www.amazon.com/gp/bestsellers/home/10"> </a></div>
                <div>#19 in Desk Lamps<a href="https://www.amazon.com/gp/bestsellers/home/12"> </a></div>
                <div>#1 in Desk Lamps<a href="https://www.amazon.ca/gp/bestsellers/home/12"> </a></div>
              </div>
            </td></tr>
            <tr><td>Desk Lamp 2<br>ASIN: B0TEST0002<br>父ASIN: P0TEST0002</td><td>999</td></tr>
          </tbody></table>""")
        raw = sprite_research._raw(page, sprite_rank._GRID, site="US", domain="amazon.com")
        a, b = sprite_research._items(raw, "US", sprite_rank.detail)
        assert a["path"] == "10:12" and a["category_rank"] == 19
        assert a["parent_units_30d"] == 131 and "path" not in b
        assert all("__detail" not in r for r in sprite_research._raw(page))
        page.locator("tr:nth-child(2) .product-rank").evaluate("e=>e.parentNode.parentNode.remove()")
        rows = sprite_research._raw(page, sprite_rank._GRID, site="US", domain="amazon.com")
        assert not any(r.get("__detail") for r in rows)

def test_verified_login_continuity_and_no_cross_account_reads(http, monkeypatch):
    import json
    from app.services.data_gateway import performance, state, store_scope
    from app.services.bi import sync
    monkeypatch.setattr(sync, "currency", lambda: "CNY")

    def login(user, rev, nonce):
        jar = [{"domain": "erp.lingxing.com", "name": name, "value": value} for name, value in
               [("uid", user), ("company_id", "9"), ("token", nonce)]]
        return member.connect_browser(LX, json.dumps({"storage": {"cookies": jar}}), actor="admin",
                                      cap=None, on_demand=False, previous=rev)
    first = login("1", "", "alpha")
    d = "2026-01-04"
    performance.save(first, "CNY", d, d, [{"country": "US", "shop": "test-US", "day": d, "asin": ASIN, "amount": 83}])
    with state.db(True) as c:
        c.execute("INSERT INTO web_bi_days VALUES(?,?)", (first, d))
        c.execute("INSERT INTO web_refresh(scope,site,source,rev,enabled) VALUES('performance','',?,?,1)", (LX, first))
    from app.services.data_gateway import refresh
    with state.db(True) as c:
        c.execute("UPDATE permissions SET enabled=0 WHERE source=?", (LX,))
        c.execute("UPDATE web_refresh SET status='queued' WHERE rev=?", (first,))
    assert refresh._claim(LX, time.time()) is None
    assert login("1", first, "beta") == first
    result = store_scope.bi({"source": "web", "start": d, "end": d})
    assert result["totals"]["amount"] == 83
    second = login("2", first, "gamma")
    assert second != first and not performance.snapshot(second, "CNY")
    with state.db() as c:
        assert not c.execute("SELECT 1 FROM web_refresh").fetchone()
    assert login("1", second, "delta") == first
    with state.db() as c:
        assert c.execute("SELECT enabled FROM web_refresh WHERE rev=?", (first,)).fetchone()[0]
        assert c.execute("SELECT day FROM web_bi_days WHERE rev=?", (first,)).fetchone()[0] == d
    for invalid in ("not-one", "2", "1,-5"):
        with pytest.raises(ServiceError):
            store_scope.resolve({"source": "web", "sids": invalid})


def test_store_preference_shared_with_tools(http):
    from app.services.data_gateway import store_scope
    path = "/api/data-sources/store-preference"
    for source in ("web", "api"):
        assert http.post(path, json={"source": source}).json() == {"source": source}
        result = http.get(path)
        assert result.json()["source"] == source == store_scope.preferred({"email": "admin"})
        assert "no-store" in result.headers["cache-control"]
    assert http.post(path, json={"source": "other"}).status_code == 422


def test_profit_cards_include_unassigned_costs_once_per_shop_and_currency():
    from app.services.data_gateway import store_boards

    base = {"shop": "示例", "site": "US", "currency": "USD", "sales": 0, "ads_cost": 0}
    profit = store_boards._profit({"fetched": 1, "rows": [
        {**base, "asin": ASIN, "sales": 100, "ads_cost": 10, "profit": 20},
        {**base, "msku": "A", "profit": -12.34},
        {**base, "msku": "B", "asin": "", "sales": 100, "ads_cost": 15, "profit": -9.66},
        {**base, "currency": "CAD", "msku": "C", "profit": -3.25},
        {**base, "shop": "示例二", "sales": None, "profit": -1},
    ]})
    usd, cad, other = profit["stores"]
    assert (usd["profit"], usd["margin"], usd["tacos"], usd["without_asin"]) == (-2, -.01, .125, 2)
    assert (cad["asins"], cad["profit"], cad["margin"], cad["tacos"]) == (0, -3.25, None, None)
    assert other["sales"] is None and other["profit"] == -1
    assert profit["summary"] == {"asins": 1, "losing": 0, "stores": 3}
    assert profit["without_asin"] == 4 and profit["rows"][0]["profit"] == 20


@pytest.mark.parametrize("phase", ["queued", "running", "locked", "replaced"])
def test_paired_task_stop_rechecked_before_poll_and_finish(env, http, phase):
    from app.services.data_gateway import refresh

    member.configure(WEB, enabled=True, node=env.node["id"], cap=None, approved=True, actor="admin", on_demand=True)
    key = {"scope": "paired_asin", "site": "US", "revision": member.permission(WEB)["rev"]}
    submit = {**key, "action": "paired_batch", "items": [ASIN]}
    assert http.post("/api/data-sources/refresh", json=submit).json()["status"] == "queued"

    async def run():
        runner = asyncio.create_task(refresh.run(refresh._claim(WEB, time.time())))
        for _ in range(100):
            tasks = queue.list_tasks(limit=1)
            if tasks:
                break
            await asyncio.sleep(.01)
        task, = tasks
        if phase != "queued":
            claimed = desk._claim(env.node)
            assert set(claimed["params"]) == {"site", "kind", "query", "expires"}
            desk.report(env.node, task["id"], "start", {})
        if phase == "locked":
            for locked in (True, False):
                desk.hello(env.node, {"types": ["member.sellersprite"], "member_scopes": ["sellersprite:asin:US"],
                                      "locked": locked})
        else:
            refresh.change(**key, action="stop")
            if phase == "replaced":
                refresh.change(**submit, actor="admin")
        if phase == "queued":
            assert desk._claim(env.node) is None
        else:
            done(env, task)
        assert desk.detail(task["id"])["status"] == "cancelled"
        assert desk.detail(task["id"])["result"] is None
        await asyncio.wait_for(runner, 3)
        assert not store.get(cache.address(WEB, key["revision"], routing.ASIN, ASIN, "US")[0])
        assert member.permission(WEB)["enabled"]

    asyncio.run(run())


def test_paired_stop_after_reservation_prevents_enqueue(env, http, monkeypatch):
    from app.services.data_gateway import refresh

    member.configure(WEB, enabled=True, node=env.node["id"], cap=None, approved=True, actor="admin", on_demand=True)
    key = {"scope": "paired_asin", "site": "US", "revision": member.permission(WEB)["rev"]}
    body = {**key, "action": "paired_batch", "items": [ASIN]}
    assert http.post("/api/data-sources/refresh", json=body).json()["status"] == "queued"
    reserve = member._reserve

    def interrupt(*args):
        claim_id = reserve(*args)
        refresh.change(**key, action="stop")
        return claim_id

    monkeypatch.setattr(member, "_reserve", interrupt)
    asyncio.run(refresh.run(refresh._claim(WEB, time.time())))
    assert refresh.get("paired_asin", "US")["status"] == "stopped"
    assert not queue.list_tasks(limit=1)
    assert member.permission(WEB)["enabled"]


def test_paired_assignment_expires_with_batch_and_requires_dispatch(env, http, monkeypatch):
    from app.services.data_gateway import refresh, sprite_batch, state

    member.configure(WEB, enabled=True, node=env.node["id"], cap=None, approved=True, actor="admin", on_demand=True)
    rev = member.permission(WEB)["rev"]
    body = {"scope": "paired_asin", "site": "US", "revision": rev, "action": "paired_batch", "items": [ASIN]}
    monkeypatch.setattr(sprite_batch, "LIFETIME", 30)
    assert http.post("/api/data-sources/refresh", json=body).json()["status"] == "queued"

    async def run():
        job = refresh._claim(WEB, time.time())
        runner = asyncio.create_task(refresh.run(job))
        for _ in range(100):
            tasks = queue.list_tasks(limit=1)
            if tasks:
                break
            await asyncio.sleep(.01)
        task, = tasks
        assert task["params"]["expires"] == int(job["batch"]["start"] + 30)
        with state.db(True) as c:
            c.execute("UPDATE dispatch SET status='cancelled' WHERE task=?", (task["id"],))
        assert desk._claim(env.node) is None
        assert desk.detail(task["id"])["status"] == "cancelled"
        await asyncio.wait_for(runner, 3)
        assert not store.get(cache.address(WEB, rev, routing.ASIN, ASIN, "US")[0])

    asyncio.run(run())


@pytest.mark.parametrize("kind,query", [("reverse", ASIN), ("mining", "bag"), ("rivals", "bag"), ("category", "11:22")])
def test_paired_table_protocol(env, http, kind, query, monkeypatch):
    from app.services.data_gateway import refresh

    scope = "paired_" + kind
    key = {"scope": scope, "site": "US"}
    member.configure(WEB, enabled=True, node=env.node["id"], cap=None, approved=True, actor="admin", on_demand=True)
    body = {**key, "revision": member.permission(WEB)["rev"], "action": "paired_batch", "items": [query]}
    url = "/api/data-sources/refresh"
    assert http.post(url, json=body).status_code in {409, 422}  # original single-item scopes
    desk.hello(env.node, {"types": ["member.sellersprite"], "member_scopes": [f"sellersprite:{kind}:US"]})
    assert http.post(url, json={**body, "items": [query, query]}).status_code == 422
    assert http.post(url, json=body).json()["status"] == "queued"
    rows = ([{"keyword": "bag", "search_volume": 0}, {"keyword": "bags", "search_volume": None}]
            if kind in ("reverse", "mining") else
            [{"asin": ASIN, "parent_asin": "B0TEST0001", "parent_units_30d": 35, "path": "11:22", "category_rank": 2}])
    result = {"provider": "sellersprite", "kind": kind, "site": "US", "query": query, "revision": 1,
              "count": len(rows), "scanned": len(rows), "available": len(rows), "pages": 1}

    async def run():
        worker = asyncio.create_task(refresh.run(refresh._claim(WEB, time.time())))
        task = await claim(env)
        tid = task["id"]
        assert task["params"]["kind"] == kind
        assert task["params"]["expires"] > time.time() + 600
        def page(offset, values):
            return desk.report(env.node, tid, "sprite_rows", {"offset": offset, "rows": values})

        with pytest.raises(desk.DeskError):
            page(0, rows)
        desk.report(env.node, tid, "sprite_progress", {"scanned": len(rows), "available": len(rows)})
        with pytest.raises(desk.DeskError):
            desk.report(env.node, tid, "sprite_progress", {"scanned": len(rows), "available": len(rows)+1})
        for invalid in ({"cookie": "discard"}, {**rows[0], "unknown": 42}):
            with pytest.raises(desk.DeskError):
                page(0, [invalid])
        assert page(0, rows)["accepted"] == len(rows)
        with pytest.raises(desk.DeskError):
            page(0, rows)
        with pytest.raises(desk.DeskError):
            page(len(rows), rows)
        for bad in (dict(result, site="CA"), dict(result, count=500), dict(result, scanned=True)):
            with pytest.raises(desk.DeskError):
                desk.finish(env.node, tid, True, bad)
        assert desk.finish(env.node, tid, True, result)["status"] == "done"
        await worker
        assert "rows" not in desk.detail(tid)["result"]

    asyncio.run(run())
    plan = http.get(url, params=key).json()
    assert plan["status"] == "done" and plan["job_query"] == query and "snapshot" not in plan
    saved = http.get(url, params={**key, "query": query}).json()["snapshot"]
    assert saved["rows"] == rows and saved["count"] == len(rows)
    member.configure(WEB, enabled=False, node=env.node["id"], cap=None, approved=False, actor="admin")
    assert http.get(url, params={**key, "query": query}).status_code in {403, 409}


@pytest.mark.parametrize("stop", [False, True])
def test_paired_sprite_companion_roundtrip(http, monkeypatch, stop):
    """真实节点 HTTP 与电脑端执行程序；只替换 Windows 锁屏及会员网页读取。"""
    import sprite_node
    from app.services.data_gateway import refresh, sprite_wire

    url = "/api/data-sources/refresh"
    issued = queue.add_node("synthetic paired table")
    sent = []

    def post(path, body):
        sent.append(body)
        response = http.post("/api/desk-node/" + path, json=body,
                             headers={"Authorization": "Bearer " + issued["token"]})
        assert response.is_success, response.status_code
        return response.json()

    post("hello", {"types": ["member.sellersprite"], "locked": False, "member_scopes": ["sellersprite:reverse:US"]})
    member.configure(WEB, enabled=True, node=issued["node"]["id"], cap=None,
                     approved=True, actor="admin", on_demand=True)
    fields = {"site": "US", "scope": "paired_reverse"}
    key = {**fields, "revision": member.permission(WEB)["rev"]}
    assert http.post(url, json={**key, "action": "paired_batch", "items": [ASIN]}).json()["status"] == "queued"
    storage = {"cookies": ["synthetic_not_for_transmission"]}

    def collect(local_storage, params, check, progress):
        assert local_storage is storage
        check()
        progress(100, 800)
        assert "100 / 800" in http.get(url, params=fields).json()["detail"]
        if stop:
            assert http.post(url, json={**key, "action": "stop"}).json()["status"] == "stopped"
        if not stop:
            for i in range(2, 9):
                progress(i * 100, 800)
        return [{"keyword": "bag " + str(i), "search_volume": i, "raw": storage} for i in range(800)], 800, 800, 8

    monkeypatch.setattr(sprite_node, "collect", collect)
    monkeypatch.setattr(sprite_node, "unlocked", lambda: True)
    monkeypatch.setattr(sprite_node.psutil, "virtual_memory", lambda: SimpleNamespace(available=2**30))

    async def run():
        worker = asyncio.create_task(refresh.run(refresh._claim(WEB, time.time())))
        await asyncio.sleep(0)
        task = post("poll?wait=0", {})["task"]
        if stop:
            with pytest.raises(ServiceError):
                sprite_node.execute(post, task, "US", storage, lambda _: "YES")
        else:
            sprite_node.execute(post, task, "US", storage, lambda _: "YES")
        await worker
        assert task["id"] not in sprite_wire._pending and task["id"] not in sprite_wire._coverage
        assert "synthetic_not_for_transmission" not in str(sent)
        assert member.permission(WEB)["enabled"]

    asyncio.run(run())
    response = http.get(url, params={**fields, "query": ASIN})
    if stop:
        assert response.status_code == 404
    else:
        assert sum(p.get("kind") == "sprite_rows" for p in sent) == 25
        snapshot = response.json()["snapshot"]
        assert len(snapshot["rows"]) == 800 and snapshot["pages"] == 8 and snapshot["complete"]
        assert snapshot["rows"][-1] == {"keyword": "bag 799", "search_volume": 799}


def test_paired_node_native_login_pumps_browser(monkeypatch):
    import sprite_node

    waits = []
    page = SimpleNamespace(goto=lambda *a, **kw: None, wait_for_timeout=waits.append)
    monkeypatch.setattr(sprite_node, "unlocked", lambda: True)
    monkeypatch.setattr(member.site_browser, "view", lambda *a: {"ready": len(waits) > 1})
    monkeypatch.setattr(member.site_browser, "authorize", lambda *a: '{"storage":{"cookies":[]}}')
    assert sprite_node.login(page) == {"cookies": []} and len(waits) == 2
    monkeypatch.setattr(sprite_node, "unlocked", lambda: False)
    with pytest.raises(ServiceError):
        sprite_node.login(page)


@pytest.mark.parametrize("interrupted", [False, True])
def test_paired_mining_requires_all_pages(monkeypatch, interrupted):
    from contextlib import nullcontext
    from app.services.data_gateway import sprite_terms
    import sprite_node

    class Page:
        index = 0

        def goto(self, *a, **kw):
            pass

        def fill(self, value):
            assert value == "bag"

        def input_value(self, **kw):
            return "bag"

        def click(self):
            self.index += 1

        def wait_for_timeout(self, ms):
            pass

        def evaluate(self, script):
            i = self.index
            if i:
                return {"bounds": [i, i, 2], "rows": [{"term": "bag" if i == 1 else "bags", "volume": str(i)}]}

        def locator(self, selector):
            return self

        def count(self):
            return 0 if interrupted else 1

        def request_gc(self):
            pass

    page = Page()
    page.first = page
    monkeypatch.setattr(member.site_browser, "window", lambda *a, **kw: nullcontext(page))
    monkeypatch.setattr(member.site_browser, "_QueryPage", lambda *a: page)
    monkeypatch.setattr(member.site_browser, "check_page_capacity", lambda: None)
    monkeypatch.setattr(sprite_terms.web_query, "_controls", lambda *a: (page, page))
    monkeypatch.setattr(sprite_terms.web_query, "_sprite_guard", lambda *a, **kw: False)
    monkeypatch.setattr(sprite_terms.web_query, "wait_for_sprite", lambda *a: None)
    args = ({}, {"kind": "mining", "query": "bag", "site": "US"}, lambda: None, lambda *a: None)
    if interrupted:
        with pytest.raises(ServiceError):
            sprite_node.collect(*args)
    else:
        rows, scanned, available, pages = sprite_node.collect(*args)
        assert scanned == available == pages == 2 and [row["search_volume"] for row in rows] == [1, 2]


def test_paired_table_restart_rejects_orphaned_node(env, http):
    from app.services.data_gateway import refresh, sprite_wire

    desk.hello(env.node, {"types": ["member.sellersprite"], "member_scopes": ["sellersprite:reverse:US"]})
    member.configure(WEB, enabled=True, node=env.node["id"], cap=None, approved=True, actor="admin", on_demand=True)
    key = {"scope": "paired_reverse", "site": "US", "revision": member.permission(WEB)["rev"]}
    body = {**key, "action": "paired_batch", "items": [ASIN]}
    assert http.post("/api/data-sources/refresh", json=body).json()["status"] == "queued"

    async def run():
        worker = asyncio.create_task(refresh.run(refresh._claim(WEB, time.time())))
        task = await claim(env)
        tid = task["id"]
        desk.report(env.node, tid, "sprite_progress", {"scanned": 1, "available": 2})
        sprite_wire.discard(tid)  # 模拟重启丢失分片
        assert desk.report(env.node, tid, "sprite_progress", {"scanned": 2, "available": 2})["cancel"]
        await worker
        assert not sprite_wire.registered(tid) and desk.detail(tid)["status"] == "cancelled"
        assert not store.get(cache.address(WEB, key["revision"], key["scope"], ASIN, "US")[0])

    asyncio.run(run())
