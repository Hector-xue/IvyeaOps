"""固定流程集成。临时真实 SQLite、项目、工作单、日报和票据，截断所有模型、通知和平台请求。"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import closing
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core import hub_settings as config
from app.core.config import settings
from app.core.errors import ServiceError
from app.services import lingxing_operate as op, lingxing_service as gw
from app.services.bots import personas, roster, service as bots, store
from app.services.commerce import ad_history as hist, channels, ledger, startup
from app.services.desk import service as desk, store as nodes
from app.services.digital import daily, evidence, flow, launch, production
from app.services.insight import jobs as insight, kinds
from app.services.listing import common, projects, publishing as pub
from app.services.warehouse import store as wh
from app.services.watchlist import store as watch

OWNER = "admin"
PRINCIPAL = {"role": "admin", "email": OWNER}
JOB = "abcd12345678"
BODY = {"request_id": "launch-example-1234", "report_id": JOB}
SITE = {
    "sid": "7",
    "seller_id": "ABC",
    "ads_profile_id": "212",
    "country": "US",
    "region": "na",
    "marketplace_id": "ATVPDKIKX0DER",
    "name": "West",
}
DRAFT = {
    "sid": "7",
    "sku": "A-SKU",
    "brand": "Own",
    "name": "Our product",
    "price": "24.99",
    "product_type": "LAMP",
    "stock": 2,
    "bullets": ["New"],
    "images": [0],
    "gtin_type": "upc",
    "gtin": "036000291452",
    "reviewed": True,
}
AD = {
    "sid": "7",
    "site": "US",
    "price": "24.99",
    "daily": 30,
    "target_acos_pct": 25,
    "conversion_pct": 10,
    "brand": "Own",
    "keywords": ["desk lamp"],
    "sku": "A-SKU",
}
IDS = ("141", "142", "143", "144")


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    try:
        assert not asyncio.get_event_loop().is_closed()
    except (AssertionError, RuntimeError):
        asyncio.set_event_loop(asyncio.new_event_loop())
    kinds.load()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(common, "DB_PATH", tmp_path / "listing.sqlite3")
    monkeypatch.setattr(common, "IMAGES_DIR", tmp_path / "photos")
    monkeypatch.setattr(projects, "IMAGES_DIR", common.IMAGES_DIR)
    monkeypatch.setenv("IVYEA_OPS_PUBLIC_URL", "https://ops.example.net")
    cfg = {
        "lingxing_enabled": True,
        "lingxing_operate_enabled": True,
        "lingxing_operate_expires_at": "",
        "lingxing_scope_stores": "7",
        "lingxing_operate_require_human": True,
    }
    monkeypatch.setattr(config, "get", cfg.get)
    monkeypatch.setattr(config, "load", cfg.copy)
    gw.init_db()
    with closing(common._db()) as c:
        for field in ("copy_result", "creative_sets"):
            c.execute("ALTER TABLE listing_projects ADD COLUMN " + field + " TEXT")
    root = tmp_path / "insight" / JOB
    root.mkdir(parents=True)
    meta = {
        "id": JOB,
        "kind": "deep_spec",
        "status": "done",
        "created_at": "2026-04-02",
        "title": "Lamp",
        "params": {"site": "US", "query": "reading lamp"},
        "spent": 38,
    }
    insight._write_json(root / "meta.json", meta)
    insight._write_json(
        root / "result.json",
        {
            "definition": {"specs": [{"name": "power", "value": "5", "unit": "W"}], "risks": ["check claims"]},
            "listing_handoff": {"asin": "B012345678", "marketplace": "US", "selling_points": "unsafe claim"},
        },
    )
    monkeypatch.setattr(channels.bridge, "amazon_operations_ready", lambda: True)
    monkeypatch.setattr(
        channels.bridge,
        "amazon_status",
        lambda: {"configured": True, "ads_configured": True, "region": "na", "marketplaces": [SITE]},
    )
    calls = []

    def gateway(kind, target, params, **kw):
        calls.append((kind, params))
        if kind == "listing.definition":
            data = {"version": "1", "required": ["item_name", "brand"], "fields": []}
        elif kind == "listing.preview":
            data = {"preview": "xyz", "status": "VALID"}
        elif kind == "listing.submit":
            data = {"status": "ACCEPTED", "submission_id": "ack"}
        elif kind == "listing.status":
            data = {
                "exists": True,
                "summary": {"asin": "B0NEW00001", "status": ["BUYABLE", "DISCOVERABLE"]},
                "attributes": next(p["attributes"] for k, p in calls if k == "listing.submit"),
            }
        elif kind == "ads.start":
            i = sum(k == kind for k, p in calls)
            data = {"complete": True, "receipts": [{"resource": "campaigns", "id": IDS[i - 1], "index": 0}]}
        else:
            pytest.fail("意外外部访问 " + kind)
        return {"ok": True, "data": data}

    async def offline(*a, **kw):
        pass

    monkeypatch.setattr(channels.bridge, "amazon_operation", gateway)
    monkeypatch.setattr(op, "_process_ticket", offline)
    monkeypatch.setattr(insight, "create", lambda *a: pytest.fail("不应消耗点数"))
    monkeypatch.setattr(production, "start", lambda *a: pytest.fail("不应调用模型"))
    return calls


@pytest.fixture
def http():
    from app.main import app
    from app.core.security import require_admin, require_user, require_user_info

    saved = app.dependency_overrides.copy()
    app.dependency_overrides.update(
        {require_admin: lambda: OWNER, require_user: lambda: OWNER, require_user_info: lambda: PRINCIPAL}
    )
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)


def _wf(mid):
    return store.load(mid)["workflow"]


async def act(mid, action, **kw):
    b = launch.Action(action=action, confirmed=True, version=_wf(mid)["version"], **kw)
    await launch.act(mid, OWNER, b)
    return _wf(mid)


async def spec():
    daily.install()
    mid = (await launch.create(OWNER, launch.Launch(**BODY)))["id"]
    assert _wf(mid)["phase"] == "spec"
    w = await act(mid, "spec", choice="8 W, USB")
    assert w["phase"] == "supply"
    return mid, w["project"]


def material(pid):
    path = common.IMAGES_DIR / pid / "own.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    main = Image.new("RGB", (1600, 1600), "white")
    main.paste("blue", (400, 100, 1200, 1500))
    main.save(path)
    info = json.loads(projects.get_project(pid)["scrape_data"])
    info["uploaded_images"] = [str(path)]
    common.update_project(pid, scrape_data=json.dumps(info))


def gallery(pid):
    img = {"final_url": f"/api/listing/images/{pid}/own.png", "human_reviewed": True, "render_qa": {"ready": True}}
    return json.dumps({"gallery": {"images": [img], "set_qa": {"ready": True}}})


async def prepared():
    mid, pid = await spec()
    material(pid)
    common.update_project(
        pid, copy_result=json.dumps({"titles": ["Our product"], "bullets_a": ["True"]}), creative_sets=gallery(pid)
    )
    w = await act(mid, "supply")
    assert w["phase"] == "publish", w
    order = pub.preview(pid, pub.Draft(**DRAFT), OWNER)
    assert order["status"] == "preview", order
    await launch.tick()
    assert _wf(mid)["phase"] == "publish"
    order = pub.submit(pid, order["id"], OWNER, AD["sku"])
    assert order["status"] == "accepted"
    await launch.tick()
    assert _wf(mid)["phase"] == "verify"
    return mid, pid, order


def test_routes_owner_version_and_non_skippable_steps(http):
    first = http.get("/api/digital").json()
    team = first["employees"]
    assert not first["scheduled"] and not personas._path().exists()
    assert len({p["id"] for p in team}) == 4
    assert http.post("/api/digital/launch", json=BODY).status_code == 200
    assert len(team) == 4 and all(p["enabled"] for p in team)
    assert http.post("/api/digital/team").json()["employees"] == team
    assert http.post("/api/digital/check").status_code == 200
    data = http.get("/api/digital").json()
    assert data["reports"][0]["id"] == JOB
    assert all("未完成" not in p["last"]["summary"] for p in data["employees"]), data
    mid = http.post("/api/digital/launch", json=BODY).json()["id"]
    assert http.post("/api/digital/launch", json=BODY).json()["id"] == mid
    assert http.post("/api/digital/launch", json={**BODY, "query": "other"}).status_code == 409
    assert len(list(store.all_missions())) == 1
    assert bots.inbox_items(OWNER, True)
    with pytest.raises(ServiceError):
        flow.get(mid, "other")
    with pytest.raises(ServiceError):
        bots._get(mid, PRINCIPAL)
    view = http.get("/api/bots/missions/" + mid).json()
    assert view["workflow"]["phase"] == "spec" and len(view["cards"]) == 10
    url = "/api/digital/launch/" + mid
    body = {"version": _wf(mid)["version"], "action": "spec", "choice": "8 W"}
    assert http.post(url, json=body).status_code == 409
    body["confirmed"] = True
    assert http.post(url, json={**body, "action": "propose"}).status_code == 409
    assert http.post(url, json=body).status_code == 200
    assert http.post(url, json=body).status_code == 409
    assert len(projects.list_projects()) == 1
    project = projects.get_project(_wf(mid)["project"])
    assert "unsafe claim" not in str(project)
    assert project["asin"] == "B012345678" and "8 W" in project["scrape_data"]


@pytest.mark.asyncio
async def test_pause_resume_missing_material_and_cancel():
    mid, pid = await spec()
    before = _wf(mid)
    await launch.tick()
    assert before == _wf(mid)
    with pytest.raises(ServiceError, match="实拍"):
        await act(mid, "supply", mode="generate")
    await act(mid, "pause")
    assert not bots.inbox_items(OWNER, True)
    with pytest.raises(ServiceError):
        await act(mid, "supply")
    await launch.tick()
    assert store.load(mid)["status"] == "paused"
    await act(mid, "resume")
    await act(mid, "supply")
    assert _wf(mid)["phase"] == "content"
    await act(mid, "cancel")
    assert not bots.inbox_items(OWNER, True)
    await launch.tick()
    assert store.load(mid)["status"] == "cancelled"
    assert projects.get_project(pid)
    with pytest.raises(ServiceError):
        await act(mid, "resume")


@pytest.mark.asyncio
async def test_real_jobs_and_journal_recovery(monkeypatch):
    mid, pid = await spec()
    material(pid)
    created = []

    # 只替换模型 runner，保留真实作业入库、并发与完成流程。
    async def start(w, kind):
        assert _wf(mid)["jobs"][kind] == ""
        created.append(kind)

        async def finish(handle):
            if kind == "copy":
                common.update_project(pid, copy_result=json.dumps({"titles": ["Our product"], "bullets_a": ["True"]}))
            if kind == "plan":
                common.update_project(pid, creative_sets=json.dumps({"gallery": {"images": [{"slot": "main"}]}}))
            if kind == "render_set":
                common.update_project(pid, creative_sets=gallery(pid))
            return {"ok": True}

        return production.jobs.start_job(kind, pid, {}, finish)

    monkeypatch.setattr(production, "start", start)
    await act(mid, "supply", mode="generate")
    for _ in range(4):
        await asyncio.sleep(0)
        await asyncio.gather(launch.tick(), launch.tick())
    assert created == ["copy", "plan", "render_set"]
    assert _wf(mid)["phase"] == "publish", _wf(mid)


@pytest.mark.asyncio
async def test_uncertain_jobs_never_repeat(monkeypatch):
    mid, pid = await spec()
    material(pid)

    def lost(*a):
        raise TimeoutError

    monkeypatch.setattr(production, "start", lost)
    w = await act(mid, "supply", mode="generate")
    assert w["jobs"] == {"copy": ""}
    monkeypatch.setattr(production, "start", lambda *a: pytest.fail("重复发起"))
    await launch.tick()
    await act(mid, "refresh")
    assert not _wf(mid)["generate"]


@pytest.mark.asyncio
async def test_publish_ads_30_days_and_duplicate_protection(env, monkeypatch):
    mid, pid, order = await prepared()
    draft = {**AD, "project": pid, "listing_order": order["id"]}
    with pytest.raises(ServiceError, match="可售"):
        startup.preview(startup.Launch(**draft), OWNER)
    assert pub.check(pid, order["id"])["status"] == "verified"
    await launch.tick()
    assert _wf(mid)["phase"] == "ads" and _wf(mid)["product"]["asin"] == "B0NEW00001"
    for override in ({"brand": "Other"}, {"sku": "different"}, {"site": "JP"}, {"price": 50}, {"sid": "8"}):
        with pytest.raises(ServiceError):
            startup.preview(startup.Launch(**{**draft, **override}), OWNER)
    with pytest.raises(ServiceError):
        startup.preview(startup.Launch(**draft), "other")
    orders = startup.preview(startup.Launch(**draft), OWNER)["orders"]
    assert len(orders) == 4
    for i, o in enumerate(orders):
        assert _wf(mid)["phase"] == "ads"
        assert startup.submit("7", o["id"], OWNER, AD["sku"])["status"] == "paused"
        if i == 0:
            with pytest.raises(ServiceError, match="预算"):
                startup.preview(startup.Launch(**{**draft, "daily": 55}), OWNER)
            with pytest.raises(ServiceError, match="预算"):
                startup.preview(startup.Launch(**{**draft, "target_acos_pct": 50, "conversion_pct": 5}), OWNER)
        await launch.tick()
        assert len(_wf(mid)["campaigns"]) == i + 1
    assert _wf(mid)["phase"] == "activate"
    assert not op.list_tickets()
    with pytest.raises(ServiceError):
        await act(mid, "propose", confirmation="other")
    for _ in range(2):
        await act(mid, "propose", confirmation=AD["sku"])
    proposals = op.list_tickets()
    assert len(proposals) == 4 and all(t["status"] == "reviewing" for t in proposals)
    assert all(t["intent"]["change"] == {"state": "enabled"} for t in proposals)
    assert {t["intent"]["target_id"] for t in proposals} == set(IDS)
    assert sorted(t["intent"]["launch_budget"] for t in proposals) == [3, 6, 9, 12]
    assert all(t["intent"]["launch_currency"] == "USD" for t in proposals)
    rejected = proposals[0]
    await op.reject_ticket(rejected["id"])
    assert hist.settings("7")["active"] is False
    hist.configure("7", active=True, permitted=False, locks=[])
    # 含同一家店其他活动、迟到的一天和缺失的一条，不得混算。
    now = hist.today()
    start = now + timedelta(days=2)

    def report(n):
        stats = {"campaign_budget": {i: {"clicks": 10, "orders": 1, "cost": 5, "sales": 20} for i in IDS}}
        if n == 4:
            del stats["campaign_budget"][IDS[1]]
        if n < 0:
            stats["campaign_budget"] = {}
        stats["campaign_budget"]["other"] = {"clicks": 99, "orders": 99, "cost": 999, "sales": 999}
        with hist.db(True) as c:
            c.execute(
                "INSERT INTO ad_reports VALUES(?,?,?,?)",
                ("7", str(start + timedelta(days=n)), "{}", ledger.dump(stats)),
            )

    report(-1)
    monkeypatch.setattr(hist, "today", lambda: start)
    await launch.tick()
    assert _wf(mid)["phase"] == "activate"
    for n in range(30):
        if n != 3:
            report(n)
    for age, phase in ((13, "day14"), (14, "day30"), (29, "day30"), (30, "done")):
        monkeypatch.setattr(hist, "today", lambda: start + timedelta(days=age))
        await launch.tick()
        w = _wf(mid)
        assert w["phase"] == phase, w
        assert w["tickets"][rejected["intent"]["target_id"]]["status"] == "rejected"
        if age == 14:
            r = w["recaps"]["14"]
            assert r["rows"] == 51 and r["metrics"]["orders"] == 51 and r["partial"]
            assert len(r["absent"]) == len(r["incomplete"]) == 1
            report(3)
    assert w["recaps"]["14"]["rows"] == 55
    r = w["recaps"]["30"]
    assert r["rows"] == 119 and r["metrics"] == {
        "cost": 595,
        "sales": 2380,
        "orders": 119,
        "clicks": 1190,
        "acos": 25,
        "conversion": 10,
    }
    assert w["start_day"] == str(start)
    assert store.load(mid)["report"]["partial"] and all(c["reviews"] for c in store.load(mid)["cards"])
    assert r["targets"] == {"currency": "USD", "target_acos_pct": 25, "conversion_pct": 10}
    assert r["details"][1]["campaign"] == IDS[1] and r["details"][1]["rows"] == 29
    assert r["details"][1]["incomplete"] == [str(start + timedelta(days=4))]
    assert r["details"][1]["metrics"]["sales"] == 580
    closed = store.load(mid)["finished_at"]
    with hist.db(True) as c:
        c.execute("DELETE FROM ad_reports WHERE sid='7' AND day=?", (str(start + timedelta(days=4)),))
    w = await act(mid, "refresh")
    assert w["recaps"]["30"]["rows"] == 119
    with hist.db(True) as c:
        data = {"campaign_budget": {i: {"cost": 0, "sales": 0, "clicks": 0, "orders": 0} for i in IDS}}
        c.execute("INSERT INTO ad_reports VALUES(?,?,?,?)", ("7", str(start + timedelta(days=4)), "{}", ledger.dump(data)))
    w = await act(mid, "refresh")
    assert w["phase"] == "done" and not store.load(mid)["report"]["partial"]
    assert store.load(mid)["finished_at"] == closed
    assert not w["recaps"]["14"]["partial"] and w["recaps"]["30"]["rows"] == 120
    with pytest.raises(ServiceError, match="结束"):
        await act(mid, "propose", confirmation=AD["sku"])
    assert [k for k, p in env].count("listing.submit") == 1
    assert [k for k, p in env].count("ads.start") == 4
    assert all(k != "ads.change" for k, p in env)


@pytest.mark.asyncio
async def test_recover_partial_launch_after_history_has_moved_on(env):
    mid, pid, order = await prepared()
    pub.check(pid, order["id"])
    await launch.tick()
    draft = startup.Launch(**AD, project=pid, listing_order=order["id"])
    first = startup.preview(draft, OWNER)["orders"]
    startup.submit("7", first[0]["id"], OWNER, AD["sku"])
    for i in range(13):
        ledger.save("listing", pid, OWNER, str(i), {}, False)
        ledger.save("ads.start", "7", OWNER, str(i), {}, False)
    assert pub.options(pid, order["id"])["history"][0]["id"] == order["id"]
    saved = startup.options("7", order["id"])["history"]
    assert [o["id"] for o in saved] == [first[0]["id"]]
    resumed = startup.preview(startup.Launch.model_validate(saved[0]["payload"]["draft"]), OWNER)["orders"]
    assert [o["status"] for o in resumed] == ["paused", "preview", "preview", "preview"]
    assert resumed[0]["id"] == first[0]["id"] and not any(o["id"] == p["id"] for o, p in zip(resumed[1:], first[1:]))
    with pytest.raises(ServiceError, match="已处理"):
        startup.submit("7", first[1]["id"], OWNER, AD["sku"])
    for item in resumed[1:]:
        startup.submit("7", item["id"], OWNER, AD["sku"])
    await launch.tick()
    assert _wf(mid)["phase"] == "activate"
    assert [k for k, p in env].count("ads.start") == 4


def test_builtin_staff_ready_with_full_roster_and_independent_checks(http, monkeypatch):
    custom = personas.create("广告员", "自选角色")
    for i in range(personas.MAX_PERSONAS - 1):
        personas.create(f"自建{i}")
    first = daily.active()
    assert len(first) == 4 and custom["id"] not in first.values()
    assert len({r["name"] for r in personas.available()}) == personas.MAX_PERSONAS + 4
    assert personas.get(first["ads"])["name"] != "广告员"
    personas.update(first["ads"], name="广告帮手", engine="example")
    roster.set_pref(first["listing"], enabled=False)
    assert not daily.scheduled() and "listing" not in daily.active()
    daily.run()
    assert not daily._read()
    assert len([p for p in http.post("/api/digital/check").json()["employees"] if p["last"]]) == 3
    assert not daily.scheduled()
    assert http.post("/api/digital/schedule", json={"enabled": True}).json()["scheduled"]
    assert not http.post("/api/digital/schedule", json={"enabled": False}).json()["scheduled"]
    assert http.post("/api/digital/launch", json=BODY).status_code == 409
    assert personas.get(first["ads"])["engine"] == "example"


def test_roles_collision_engine_preservation_and_daily(tmp_path, monkeypatch):
    clash = personas.create("广告员", "自选角色", "自己设置")
    with pytest.raises(ServiceError, match="改名"):
        daily.install()
    assert len(personas.all_personas()) == 1
    personas.update(clash["id"], name="个人广告助手")
    daily.install()
    crew = daily.active()
    personas.update(crew["scout"], engine="ivyea")
    roster.set_pref(crew["data"], enabled=False)
    daily.install()
    assert "data" not in daily.active()
    assert personas.get(crew["scout"])["engine"] == "ivyea"
    with closing(watch.connect()) as c:
        c.execute("INSERT INTO home_market_watch VALUES('a','Lamp','US','sorftime','lamp',1)")
        for i, n in enumerate([120, 100]):
            c.execute(
                "INSERT INTO home_market_snapshot VALUES(?,?,?,?,?,?,?,?)",
                ("lamp", "US", "sorftime", str(date.fromisoformat(watch.today_key()) - timedelta(days=i)), 1, n, 2, 5),
            )
    wh.put("k", "sorftime", "read", "{}", {"x": 1}, 60)
    wh.put("stale", "sorftime", "read", "{}", {"x": 0}, 60)
    with closing(wh._connect()) as c:
        c.execute("UPDATE entries SET fetched_at=? WHERE k='stale'", (time.time() - wh.KEEP_AFTER_EXPIRE - 100,))
        c.commit()
    node = nodes.add_node("desk-one")["node"]
    desk.hello(node, {"script_health": {"active": 12, "pending": 1, "failed": 3, "invalid": -2, "private": "SECRET"}})
    assert desk.nodes()[0]["script_health"] == {"active": 12, "pending": 1, "failed": 3}
    daily.run()
    assert wh.get("stale")
    first = daily.overview()["employees"]
    assert first[3]["last"] is None
    assert "20%" in first[0]["last"]["notes"][0]
    assert len(daily.inbox_items()) == 1 and "关注市场" in daily.inbox_items()[0]["title"]
    roster.set_pref(crew["data"], enabled=True)
    monkeypatch.setattr(daily.source_health, "status", lambda _: {"configured": True, "problems": ["SECRET"]})
    monkeypatch.setattr(gw, "status", lambda: {
        "master_enabled": True, "openapi_configured": True, "connection": {"ok": False, "error": "SECRET"}
    })
    daily.run()
    assert not wh.get("stale") and wh.get("k")
    last = daily.overview()["employees"]
    assert first[:3] == last[:3]
    assert "上次失败 3" in last[3]["last"]["notes"][0]
    assert "1 项数据接口异常" in str(last) and "上次连接失败" in str(last)
    assert len(daily.inbox_items()) == 2 and "剧本" in daily.inbox_items()[1]["title"]
    assert "SECRET" not in str(last)
    daily.run()
    assert last == daily.overview()["employees"]
    roster.set_pref(crew["data"], enabled=False)
    assert len(daily.inbox_items()) == 1
    with ledger.db(True) as c:
        c.execute("UPDATE staff_checks SET checked=0")
    assert not daily.inbox_items()


@pytest.mark.asyncio
async def test_gated_new_analysis_and_retry_deduplication(monkeypatch):
    daily.install()
    req = {"request_id": "fresh-analysis-xyz", "site": "US", "query": "desk lamp", "sample": 30}
    with pytest.raises(ServiceError, match="确认"):
        await launch.create(OWNER, launch.Launch(**req))
    req.update(confirmed=True, estimate=123000)
    with pytest.raises(ServiceError, match="估算"):
        await launch.create(OWNER, launch.Launch(**req))
    kind = insight.KINDS["deep_spec"]
    req["estimate"] = kind.estimate(insight.clean_params(kind, req))
    monkeypatch.setattr(insight, "ready_for", lambda *a: (True, ""))
    calls = []

    def create(kind, params):
        calls.append((kind, params))
        meta = {"id": "123456789abc", "status": "running", "kind": kind, "params": params}
        (insight.root_dir() / meta["id"]).mkdir()
        insight._write_json(insight.root_dir() / meta["id"] / "meta.json", meta)
        return meta

    monkeypatch.setattr(insight, "create", create)
    starts = await asyncio.gather(*(launch.create(OWNER, launch.Launch(**req)) for _ in range(3)))
    assert starts[0] == starts[1] == starts[2] and len(calls) == 1
    mid = starts[0]["id"]
    assert _wf(mid)["phase"] == "selection" and not _wf(mid)["reused"]
    report = insight.root_dir() / "123456789abc"
    meta = insight.get(report.name)
    insight._write_json(report / "meta.json", {**meta, "status": "done"})
    insight._write_json(report / "result.json", insight.get(JOB)["result"])
    await launch.tick()
    assert _wf(mid)["phase"] == "spec"
    roster.set_pref(daily.active()["listing"], enabled=False)
    with pytest.raises(ServiceError, match="停用"):
        await act(mid, "spec", choice="5 W")
    assert not projects.list_projects()


@pytest.mark.asyncio
async def test_actual_desktop_reconciliation_and_source_identity(env, monkeypatch):
    from app.services.commerce import forms

    mid, pid = await spec()
    material(pid)
    common.update_project(
        pid, copy_result=json.dumps({"titles": ["Desk"], "bullets_a": ["True"]}), creative_sets=gallery(pid)
    )
    assert (await act(mid, "supply"))["phase"] == "publish"
    monkeypatch.setattr(channels.bridge, "amazon_status", lambda: {"configured": False})
    node = nodes.add_node("paired")["node"]
    desk.hello(node, {"types": ["desk.form"], "apps": ["seller_central", "ads_console"]})
    settings = {"node_id": node["id"], "shop": "West"}

    def desktop(order):
        task = desk._claim(node)
        assert task["id"] == order["receipt"]["task_id"]
        desk.report(node, task["id"], "start", {})
        desk.finish(node, task["id"], True, {"submitted": True})
        assert forms.check(order)["status"] == "uncertain"

    paper = pub.preview(pid, pub.Draft(**{**DRAFT, **settings, "sid": ""}), OWNER)
    oid = paper["id"]
    desktop(pub.submit(pid, oid, OWNER, AD["sku"]))
    await launch.tick()
    assert _wf(mid)["phase"] == "verify"
    proof = {"confirmation": AD["sku"], "note": "verified at seller central", "asin": "B0NEW00001", "sid": "7"}
    with pytest.raises(ServiceError):
        await act(mid, "verify", **proof)
    pub.reconcile(pid, oid, OWNER, AD["sku"], "已核对提交结果")
    await launch.tick()
    assert _wf(mid)["phase"] == "verify"
    for bad in ({"confirmation": "other"}, {"asin": "B012345678"}, {"note": ""}, {"sid": ""}):
        with pytest.raises(ServiceError):
            await act(mid, "verify", **{**proof, **bad})
    w = await act(mid, "verify", **proof)
    assert w["phase"] == "ads" and w["product"]["verified"] == "manual" and w["product"]["sid"] == "7"
    draft = {**AD, **settings, "project": pid, "listing_order": oid}
    for wrong in ({"sid": "88"}, {"shop": "East"}):
        with pytest.raises(ServiceError):
            startup.preview(startup.Launch(**{**draft, **wrong}), OWNER)
    orders = startup.preview(startup.Launch(**draft), OWNER)["orders"]
    for i, o in enumerate(orders):
        desktop(startup.submit("7", o["id"], OWNER, AD["sku"]))
        await launch.tick()
        assert _wf(mid)["phase"] == "ads"
        startup.reconcile("7", o["id"], OWNER, AD["sku"], "核对为暂停")
        if i:
            with pytest.raises(ServiceError):
                await act(mid, "campaign", oid=o["id"], identity=IDS[0], confirmation=AD["sku"])
        await act(mid, "campaign", oid=o["id"], identity=IDS[i], confirmation=AD["sku"])
    assert _wf(mid)["phase"] == "activate" and not env
    repeats = startup.preview(startup.Launch(**draft), OWNER)["orders"]
    assert [v["id"] for v in repeats] == [v["id"] for v in orders]
    with pytest.raises(ServiceError, match="已处理"):
        startup.submit("7", repeats[1]["id"], OWNER, AD["sku"])
    assert not desk._claim(node)


def test_no_report_is_not_a_zero_day():
    start = hist._day(35)
    campaigns = [{"campaign": i, "name": i, "target_acos_pct": 25, "conversion_pct": 10, "currency": "USD"} for i in IDS]
    row = evidence.recap(start, 30, {}, campaigns)
    assert row["partial"] and row["rows"] == 0 and len(row["absent"]) == 30
    assert all(n is None for n in row["metrics"].values())
    assert all(c["metrics"]["cost"] is None for c in row["details"])
    rows = {start: {IDS[0]: {"cost": 0, "sales": 0, "orders": 0, "clicks": 0}}}
    one = evidence.recap(start, 30, rows, campaigns)
    assert one["details"][0]["metrics"]["cost"] == 0 and one["details"][0]["metrics"]["acos"] is None
    assert one["details"][1]["metrics"]["cost"] is None
