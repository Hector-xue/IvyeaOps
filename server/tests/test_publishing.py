"""用真实 SQLite 和 FastAPI 路由验证刊登预览、双重确认、隔离和任务回查。"""
from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import settings
from app.core.errors import ServiceError
from app.services.commerce import assets, channels, ledger
from app.services.desk import service as desk, store
from app.services.listing import common, projects, publishing as pub

MID = "ATVPDKIKX0DER"
ROW = {"sid": "7", "seller_id": "AXY", "country": "US", "marketplace_id": MID, "region": "na",
       "name": "West", "ads_profile_id": "108"}
DRAFT = {"sku": "ABC-1", "sid": "7", "name": "My lamp", "brand": "Bright", "price": "29.99",
         "product_type": "LAMP", "stock": 0, "bullets": ["Light"], "images": [0],
         "gtin_type": "upc", "gtin": "036000291452", "reviewed": True}


@pytest.fixture(autouse=True)
def sandbox(monkeypatch, tmp_path):
    try:
        assert not asyncio.get_event_loop().is_closed()
    except (AssertionError, RuntimeError):
        asyncio.set_event_loop(asyncio.new_event_loop())
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(common, "DB_PATH", tmp_path / "projects.sqlite3")
    monkeypatch.setattr(common, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(projects, "IMAGES_DIR", common.IMAGES_DIR)
    monkeypatch.setenv("IVYEA_OPS_PUBLIC_URL", "https://ops.example.net")
    monkeypatch.setattr(channels.bridge, "amazon_operations_ready", lambda: True)
    monkeypatch.setattr(channels.bridge, "amazon_status", lambda: {"configured": True, "ads_configured": True,
                                                                 "region": "na", "marketplaces": [ROW]})
    with common._db() as c:
        for field in ("copy_result", "creative_sets"):
            c.execute("ALTER TABLE listing_projects ADD COLUMN " + field + " TEXT")
        c.execute("INSERT INTO listing_projects(id, asin, marketplace) VALUES('p','B0REFERENCE','US')")
    c.close()
    (common.IMAGES_DIR / "p").mkdir(parents=True)
    main = Image.new("RGB", (1600, 1600), "white")
    main.paste("red", (400, 100, 1200, 1500))
    main.save(common.IMAGES_DIR / "p" / "photo.png")
    common.update_project("p", scrape_data=json.dumps({"title": "Competitor", "manual": {"description": "Own"}}),
                          copy_result=json.dumps({"titles": ["Choice"], "bullets_a": ["One"]}),
                          creative_sets=json.dumps({"gallery": {"images": [
                              {"final_url": "/api/listing/images/p/photo.png", "human_reviewed": True,
                               "render_qa": {"ready": True}}]}}))
    calls = []

    def api(op, target, params, **kw):
        calls.append((op, target, params, kw))
        if op == "listing.definition":
            data = {"version": "1", "required": ["item_name", "brand"], "fields": []}
        elif op == "listing.preview":
            data = {"preview": "abc", "status": "VALID"}
        elif op == "listing.submit":
            data = {"status": "ACCEPTED", "submission_id": "ABC"}
        elif op == "listing.status":
            data = {"exists": True, "summary": {"status": ["BUYABLE", "DISCOVERABLE"]},
                    "attributes": next(x[2]["attributes"] for x in calls if x[0] == "listing.submit")}
        else:
            raise AssertionError(op)
        return {"ok": True, "data": data}
    monkeypatch.setattr(channels.bridge, "amazon_operation", api)
    return calls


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


def test_official_roundtrip_and_temporary_media(http, sandbox):
    uri = "/api/listing/projects/p/publish"
    options = http.get(uri).json()
    assert options["defaults"]["name"] == "Choice" and options["defaults"]["description"] == "Own"
    assert "Competitor" not in str(options)
    res = http.post(uri + "/preview", json=DRAFT)
    assert res.status_code == 200, res.text
    order = res.json()
    assert order["status"] == "preview", order
    p = order["payload"]
    assert p["route"]["channel"] == "sp" and p["params"]["attributes"]["fulfillment_availability"][0]["quantity"] == 0
    link = p["params"]["attributes"]["main_product_image_locator"][0]["media_location"]
    assert link.startswith("https://ops.example.net/api/listing-media/")
    assert http.get(link).content.startswith(b"\x89PNG")
    path = uri + "/" + order["id"]
    assert http.post(path + "/submit", json={"confirmation": "wrong"}).status_code == 400
    confirm = {"confirmation": DRAFT["sku"]}
    accepted = http.post(path + "/submit", json=confirm).json()
    assert accepted["status"] == "accepted"
    assert http.post(path + "/submit", json=confirm).status_code == 409
    assert http.post(path + "/check").json()["status"] == "verified"
    assert [c[0] for c in sandbox].count("listing.submit") == 1
    with ledger.db(True) as c:
        c.execute("UPDATE assets SET expires=0")
    assert http.get(link).status_code == 404


def test_registered_user_cannot_see_orders(monkeypatch):
    from app.main import app
    from app.core import security
    monkeypatch.setattr(security, "_resolve_session_principal", lambda *a: {
        "id": "5", "email": "reader", "role": "user", "modules": ["listing"]})
    client = TestClient(app, cookies={settings.session_cookie_name: "session"})
    assert client.get("/api/listing/projects/p/publish").status_code == 403


def test_simultaneous_claims_cannot_duplicate(sandbox):
    order = pub.preview("p", pub.Draft(**DRAFT), "owner")
    def attempt(i):
        try:
            return pub.submit("p", order["id"], "owner", DRAFT["sku"])["status"]
        except ServiceError as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=5) as pool:
        result = list(pool.map(attempt, range(5)))
    assert result.count("accepted") == 1 and result.count(409) == 4
    assert sum(c[0] == "listing.submit" for c in sandbox) == 1


@pytest.mark.parametrize("scenario", ["identity", "stale", "newer", "expired", "photo"])
def test_approval_bound_to_actor_revision_and_time(scenario, sandbox):
    order = pub.preview("p", pub.Draft(**DRAFT), "owner")
    if scenario == "stale":
        common.update_project("p", copy_result="{}")
    if scenario == "newer":
        pub.preview("p", pub.Draft(**DRAFT), "owner")
    if scenario == "expired":
        with ledger.db(True) as c:
            c.execute("UPDATE orders SET expires=0")
    if scenario == "photo":
        Image.new("RGB", (2, 2)).save(common.IMAGES_DIR / "p" / "photo.png")
    with pytest.raises(ServiceError):
        pub.submit("p", order["id"], "other" if scenario == "identity" else "owner", DRAFT["sku"])
    assert all(c[0] != "listing.submit" for c in sandbox)


def test_block_missing_attributes_and_no_unintended_fields(sandbox):
    bad = pub.preview("p", pub.Draft(**dict(DRAFT, gtin="123", reviewed=False)), "owner")
    assert bad["status"] == "blocked" and not sandbox
    order = pub.preview("p", pub.Draft(**dict(DRAFT, intent="edit", change=["item_name"])), "owner")
    assert set(order["payload"]["params"]["attributes"]) == {"item_name"}
    assert not order["payload"]["images"]
    with pytest.raises(ServiceError):
        assets.issue("p", {"human_reviewed": True, "render_qa": {"ready": True},
                            "final_url": "/api/listing/images/p/../photo.png"}, public=True)


def test_unconfirmed_receipt_and_suppression(sandbox, monkeypatch):
    order = pub.preview("p", pub.Draft(**DRAFT), "owner")
    monkeypatch.setattr(channels.bridge, "amazon_operation", lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    result = pub.submit("p", order["id"], "owner", DRAFT["sku"])
    assert result["status"] == "uncertain"
    monkeypatch.setattr(channels.bridge, "amazon_operation", lambda *a, **k: {
        "ok": True, "data": {"exists": True, "issues": [{"severity": "ERROR", "code": "suppressed"}]}})
    assert pub.check("p", order["id"])["status"] == "issues"
    assert channels.inbox_items()[0]["level"] == "warn"


def test_channel_order_and_health():
    for c in channels.CHANNELS:
        assert c.risk == "R3" and c.gate in {"human", "ticket"}
    assert channels.choose("ads.change", {"ads": "未开通", "erp": "", "desk": ""})["channel"] == "erp"
    assert channels.choose("ads.start", {"ads": "未开通", "erp": "", "desk": ""})["channel"] == "desk"
    for _ in range(3):
        channels.record("ads", "7", error="异常")
    assert channels.health("ads", "7") and not channels.health("ads", "8")
    assert channels.inbox_items()[0]["sticky"]
    channels.record("sp", "7", error="登录失效", risk=True)
    assert channels.health("sp", "7")


def test_no_sp_credentials_desktop_only_downloads_assigned_files(http, monkeypatch):
    monkeypatch.setattr(channels.bridge, "amazon_status", lambda: {"configured": False})
    first, other = store.add_node("first"), store.add_node("other")
    nid = first["node"]["id"]
    desk.hello(first["node"], {"types": ["desk.form"], "apps": ["seller_central"]})
    order = pub.preview("p", pub.Draft(**dict(DRAFT, node_id=nid, shop="West")), "owner")
    assert order["payload"]["route"]["channel"] == "desk"
    sent = pub.submit("p", order["id"], "owner", DRAFT["sku"])
    task_id = sent["receipt"]["task_id"]
    task = desk._claim(first["node"])
    assert task["id"] == task_id and task["type"] == "desk.form"
    token = json.loads(task["params"]["packet"])["images"][0]
    assert http.get("/api/listing-media/" + token).status_code == 404
    url = f"/api/desk-node/tasks/{task_id}/images/0"
    headers = {"Authorization": "Bearer " + first["token"]}
    assert http.get(url, headers=headers).status_code == 409
    desk.report(first["node"], task_id, "start", {})
    assert http.get(url, headers={"Authorization": "Bearer " + other["token"]}).status_code == 404
    assert http.get(url, headers=headers).status_code == 200
    desk.finish(first["node"], task_id, True, {"submitted": True})
    assert http.get(url, headers=headers).status_code == 409
    assert pub.check("p", order["id"])["status"] == "uncertain"
    assert pub.reconcile("p", order["id"], "owner", DRAFT["sku"], "已核对")["status"] == "reconciled"


def test_restore_goes_through_new_preview_and_stops_on_drift(sandbox, monkeypatch):
    old = {"item_name": [{"value": "Original"}]}
    seen = {"item_name": [{"value": DRAFT["name"]}]}
    def api(op, target, params, **kw):
        if op == "listing.preview":
            return {"ok": True, "data": {"preview": "safe", "before": seen if params["attributes"] == old else old}}
        if op == "listing.status":
            return {"ok": True, "data": {"exists": True, "attributes": order["payload"]["params"]["attributes"],
                                          "summary": {"status": ["DISCOVERABLE", "BUYABLE"]}}}
        return {"ok": True, "data": {"status": "ACCEPTED"}}
    monkeypatch.setattr(channels.bridge, "amazon_operation", api)
    order = pub.preview("p", pub.Draft(**dict(DRAFT, intent="edit", change=["item_name"])), "admin")
    pub.submit("p", order["id"], "admin", DRAFT["sku"])
    assert pub.check("p", order["id"])["status"] == "verified"
    with pytest.raises(ServiceError, match="平台内容"):
        pub.restore_preview("p", order["id"], "admin")
    seen = order["payload"]["params"]["attributes"]
    rollback = pub.restore_preview("p", order["id"], "admin")
    assert rollback["status"] == "preview" and rollback["payload"]["params"]["attributes"] == old


@pytest.mark.parametrize("intent", ["create", "edit"])
def test_main_photo_is_rechecked_before_issue(intent, sandbox):
    # 理应沿用历史上传及手审状态，但旧版本允许 5×5 红图作为主图，现行规则必须独立审核实物。
    Image.new("RGB", (5, 5), "red").save(common.IMAGES_DIR / "p" / "photo.png")
    draft = pub.Draft(**dict(DRAFT, intent=intent, change=["main_product_image_locator"]))
    with pytest.raises(ServiceError, match="主图"):
        pub.preview("p", draft, "owner")
    assert not sandbox


def test_reordered_gallery_checks_first_selected_image(sandbox):
    image = Image.new("RGB", (1600, 1600), "white")
    image.paste("red", (400, 100, 1200, 1500))
    image.putpixel((0, 888), (255, 254, 255))
    image.save(common.IMAGES_DIR / "p" / "other.png")
    gallery = {"images": [{"final_url": f"/api/listing/images/p/{name}.png", "human_reviewed": True,
                           "render_qa": {"ready": True}} for name in ("photo", "other")]}
    common.update_project("p", creative_sets=json.dumps({"gallery": gallery}))
    with pytest.raises(ServiceError, match="主图"):
        pub.preview("p", pub.Draft(**dict(DRAFT, images=[1, 0])), "owner")
    assert not sandbox


def test_pre_upgrade_preview_requires_new_media_check(sandbox):
    order = pub.preview("p", pub.Draft(**DRAFT), "owner")
    payload = order["payload"]
    del payload["main_image_check"]
    with ledger.db(True) as c:
        c.execute("UPDATE orders SET payload=? WHERE id=?", (ledger.dump(payload), order["id"]))
    with pytest.raises(ServiceError, match="重新预览"):
        pub.submit("p", order["id"], "owner", DRAFT["sku"])
    assert all(call[0] != "listing.submit" for call in sandbox)
