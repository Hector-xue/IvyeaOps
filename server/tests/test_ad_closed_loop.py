"""广告闭环全程使用临时库。所有外部平台、复核模型和通知均截断。"""
import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core import hub_settings as hs
from app.core.config import settings
from app.core.errors import ServiceError
from app.services import lingxing_operate as op, lingxing_optimizer as opt, lingxing_service as gw
from app.services.commerce import (ad_delivery as delivery, ad_history as hist, ad_policy, ad_rules as rules,
                                   ad_sync, channels, ledger, startup)
from app.services.desk import service as desk, store

MARKET = {"sid": "7", "ads_profile_id": "102", "country": "US", "region": "na",
          "marketplace_id": "ATVPDKIKX0DER", "name": "West"}
DRAFT = {"sid": "7", "site": "US", "price": 20, "daily": 22.03, "target_acos_pct": 25, "conversion_pct": 10,
         "brand": "West", "keywords": [" Lamp ", "lamp", "west", "light"], "sku": "SKU2"}
PAYLOAD = {"sid": 7, "op_type": "keyword_bid", "target_id": "10", "cur_value": 3, "new_value": .9}
VALID = {"current": True, "days": 14, "significant": True, "permitted": True, "promo": False}
VOTES = {"approved": True, "reviews": [{"reviewer": str(n), "approve": True, "risk_score": .2} for n in range(3)]}


@pytest.fixture(autouse=True)
def rig(tmp_path, monkeypatch):
    try:
        assert not asyncio.get_event_loop().is_closed()
    except (AssertionError, RuntimeError):
        asyncio.set_event_loop(asyncio.new_event_loop())
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    cfg = {"lingxing_enabled": True, "lingxing_operate_enabled": True, "lingxing_scope_stores": "7",
           "lingxing_operate_expires_at": "",
           "lingxing_operate_require_human": True, "lingxing_opt_window_days": 2,
           "lingxing_target_acos_override": .3}
    monkeypatch.setattr(hs, "get", cfg.get)
    monkeypatch.setattr(hs, "load", lambda: cfg.copy())
    monkeypatch.setattr(hs, "save", cfg.update)
    gw.init_db()
    f = SimpleNamespace(cfg=cfg, current={"bid": 1., "state": "enabled"}, writes=[], alerts=[], ads=True, erp=False,
                        promo=False, stale=False, error=False)
    monkeypatch.setattr(channels.bridge, "amazon_operations_ready", lambda: True)
    monkeypatch.setattr(channels.bridge, "amazon_status", lambda: {"ads_configured": f.ads, "marketplaces": [MARKET],
                                                                  "region": "na"})
    monkeypatch.setattr(delivery.erp, "is_configured", lambda: f.erp)
    monkeypatch.setattr(delivery.erp, "connection_state", lambda: {"ok": f.erp})

    def api(kind, target, p, **kw):
        assert target["ads_profile_id"] == "102" and target["sid"] == "7"
        if kind == "ads.snapshot":
            return {"ok": True, "data": f.current.copy()}
        f.writes.append((kind, p, kw))
        if f.error:
            return {"ok": True, "data": {"complete": False, "receipts": [{"id": "501"}], "error": "partial"}}
        if p.get("change"):
            f.current.update(p["change"])
        receipts = [{"id": p.get("target_id", "501")}]
        return {"ok": True, "data": {"complete": True, "receipts": receipts}}

    async def review(_):
        return VOTES

    async def alert(msg):
        f.alerts.append(msg)

    async def promotions(*a, **kw):
        return {"scope": {"sids": [7]}, "freshness": {"known": True, "stale": f.stale},
                "items": [{"phase": "running" if f.promo else "upcoming"}], "errors": []}

    async def unexpected(*a, **kw):
        pytest.fail("禁止外部访问")

    monkeypatch.setattr(channels.bridge, "amazon_operation", api)
    monkeypatch.setattr(op, "review_intent", review)
    monkeypatch.setattr(op, "send_alert", alert)
    monkeypatch.setattr(op, "_op_lock", asyncio.Lock())
    monkeypatch.setattr(gw, "call_openapi", unexpected)
    monkeypatch.setattr(ad_sync.lingxing_data, "fetch_dataset", unexpected)
    monkeypatch.setattr(ad_policy.promotions_service, "board", promotions)
    yield f


@pytest.fixture()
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


async def make(payload=None, source="manual"):
    t = await op.create_manual_ticket(payload or PAYLOAD, source)
    pending = [a for a in asyncio.all_tasks() if a.get_name().endswith(t["id"])]
    if pending:
        await asyncio.gather(*pending)
    return op.get_ticket(t["id"])


@pytest.mark.asyncio
async def test_launch_confirmation_keeps_original_budget_during_review_and_approval(rig):
    payload = {"sid": 7, "op_type": "campaign_budget", "target_id": "123",
               "cur_state": "paused", "cur_value": 12, "new_state": "enabled"}
    for state, amount in (("paused", 120), ("enabled", 12), ("paused", None)):
        rig.current = {"state": state, "daily_budget": amount}
        t = await make(payload, "launch:m0123456789")
        assert t["status"] == "guardrail_blocked" and not t["reviews"]
        assert not next(v for v in t["guardrail"]["checks"] if v["name"] == "launch_budget")["ok"]
        assert t["intent"]["launch_budget"] == 12 and not rig.writes
    rig.current = {"state": "paused", "daily_budget": 12}
    t = await make(payload, "launch:m0123456789")
    assert t["status"] == "awaiting_human"
    rig.current["daily_budget"] = 120
    with pytest.raises(gw.LingXingError, match="日预算"):
        await op.confirm_ticket(t["id"])
    assert not rig.writes and op.get_ticket(t["id"])["status"] == "awaiting_human"
    rig.current["daily_budget"] = 12
    assert (await op.confirm_ticket(t["id"]))["status"] == "executed"
    assert rig.writes[0][1]["before"] == {"state": "paused", "daily_budget": 12}
    assert rig.writes[0][1]["change"] == {"state": "enabled"}


@pytest.mark.asyncio
async def test_undo_pause_cannot_enable_changed_budget(rig):
    rig.current = {"state": "enabled", "daily_budget": 12}
    t = await make({"sid": 7, "op_type": "campaign_budget", "target_id": "123", "new_state": "paused"})
    await op.confirm_ticket(t["id"])
    rig.current["daily_budget"] = 24
    with pytest.raises(gw.LingXingError, match="日预算"):
        await op.rollback_ticket(t["id"])
    assert len(rig.writes) == 1
    rig.current["daily_budget"] = 12
    assert (await op.rollback_ticket(t["id"]))["status"] == "rolled_back"
    assert rig.writes[1][1]["before"] == {"state": "paused", "daily_budget": 12}
    assert rig.writes[1][1]["change"] == {"state": "enabled"}


def test_launch_http_requires_scope_and_human_each_campaign(http, rig):
    path = "/api/lingxing/ads/start"
    assert http.get(path + "?sid=7").json()["scope"] == ["7"]
    response = http.post(path + "/preview", json=DRAFT)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["bid"] == .5
    assert [i["budget"] for i in data["campaigns"]] == [8.83, 6.6, 4.4, 2.2]
    assert [i["keywords"] for i in data["campaigns"]] == [[], ["lamp", "light"], ["lamp", "light"], ["West"]]
    assert not rig.writes and all(o["status"] == "preview" for o in data["orders"])
    url = f"{path}/{data['orders'][0]['id']}/submit"
    ok = {"sid": "7", "confirmation": "SKU2"}
    assert http.post(url, json=dict(ok, confirmation="x")).status_code == 400
    rig.cfg["lingxing_scope_stores"] = "8"
    assert http.post(url, json=ok).status_code == 409
    rig.cfg["lingxing_scope_stores"] = "7"
    assert http.post(url, json=ok).json()["status"] == "paused"
    assert http.post(url, json=ok).status_code == 409
    assert len(rig.writes) == 1 and rig.writes[0][1]["state"] == "PAUSED"
    new = http.post(path + "/preview", json=DRAFT).json()["orders"][0]
    assert http.post(path + "/" + new["id"] + "/submit", json=ok).status_code == 409
    assert len(rig.writes) == 1


def test_partial_launch_no_retry_and_requires_note(rig):
    rig.error = True
    orders = startup.preview(startup.Launch(**DRAFT), "me")["orders"]
    oid = orders[0]["id"]
    saved = startup.submit("7", oid, "me", "SKU2")
    assert saved["status"] == "partial" and saved["receipt"]["receipts"] == [{"id": "501"}]
    with pytest.raises(ServiceError):
        startup.reconcile("7", oid, "me", "SKU2", "")
    assert startup.reconcile("7", oid, "me", "SKU2", "已在控制台核对")["status"] == "reconciled"


def test_launch_blocked_without_channel_even_if_erp_is_ready(rig):
    rig.ads, rig.erp = False, True
    orders = startup.preview(startup.Launch(**DRAFT), "me")["orders"]
    assert all(o["status"] == "blocked" and not o["payload"]["route"]["channel"] for o in orders)
    with pytest.raises(ServiceError):
        startup.submit("7", orders[2]["id"], "me", "SKU2")
    assert rig.writes == []


def test_approval_rechecked_on_node_poll(rig):
    rig.ads = False
    node = store.add_node("test")["node"]
    desk.hello(node, {"types": ["desk.form"], "apps": ["ads_console"]})
    d = startup.Launch(**dict(DRAFT, node_id=node["id"], shop="West"))
    first = startup.preview(d, "me")["orders"][0]
    order = startup.submit("7", first["id"], "me", "SKU2")
    assert order["status"] == "queued"
    task = desk._claim(node)
    tid = task["id"]
    assert json.loads(task["params"]["packet"])["sid"] == "7"
    desk.report(node, tid, "start", {})
    cid = desk.report(node, tid, "confirm", {"action": "click"})["confirm_id"]
    rig.cfg["lingxing_operate_enabled"] = False
    with pytest.raises(desk.DeskError):
        desk.decide(cid, True, "me")
    rig.cfg["lingxing_operate_enabled"] = True
    desk.decide(cid, True, "me")
    rig.cfg["lingxing_scope_stores"] = "8"
    assert desk._answer(node, tid, cid) == {"decision": "expired", "cancel": True}


def test_desktop_changes_queued_not_success(rig):
    rig.ads = False
    node = store.add_node("local")["node"]
    desk.hello(node, {"types": ["desk.form"], "apps": ["ads_console"]})
    t = asyncio.run(make(dict(PAYLOAD, cur_value=1, node_id=node["id"], site="US", shop="West")))
    assert t["status"] == "awaiting_human"
    res = asyncio.run(op.confirm_ticket(t["id"]))
    assert res["status"] == "desktop_pending" and not rig.writes
    packet = json.loads(desk._claim(node)["params"]["packet"])
    assert packet["target_id"] == "10" and packet["before"] == {"bid": "1.0"}


def test_official_rechecks_approved_values_and_only_reverses_touched_fields(rig):
    t = asyncio.run(make())
    intent = t["intent"]
    assert intent["delivery"]["channel"] == "ads" and intent["before"]["bid"] == 1
    assert t["status"] == "awaiting_human"
    dry = asyncio.run(op.confirm_ticket(t["id"], dry_run=True))
    assert dry["result"]["dry_run"] and dry["status"] == "awaiting_human" and not rig.writes
    rig.current["bid"] = 1.05
    with pytest.raises(gw.LingXingError, match="原值"):
        asyncio.run(op.confirm_ticket(t["id"]))
    rig.current["bid"] = 1
    res = asyncio.run(op.confirm_ticket(t["id"]))
    assert res["status"] == "executed" and rig.current["bid"] == .9
    assert hist.weekly(7)["rules"][0]["executions"] == 1
    with pytest.raises(gw.LingXingError):
        asyncio.run(op.confirm_ticket(t["id"]))
    with pytest.raises(gw.LingXingError):
        asyncio.run(op.reject_ticket(t["id"]))
    with pytest.raises(gw.LingXingError, match="人确认"):
        asyncio.run(op.rollback_ticket(t["id"], "agent"))
    rig.current["state"] = "paused"
    with pytest.raises(gw.LingXingError, match="状态"):
        asyncio.run(op.rollback_ticket(t["id"]))
    rig.current["state"] = "enabled"
    assert asyncio.run(op.rollback_ticket(t["id"]))["status"] == "rolled_back"
    assert hist.weekly(7)["rules"][0]["rolled_back"] == 1
    assert rig.writes[1][1]["change"] == {"bid": 1} and rig.writes[1][1]["before"] == {"bid": .9}
    assert rig.writes[1][2]["ticket"] == t["id"] + ":undo"
    assert len(rig.alerts) == 2


@pytest.mark.parametrize("kind,match", [("negate_keyword", "negativePhrase"), ("add_keyword", "EXACT")])
def test_new_word_only_undo_receipted_object(rig, kind, match):
    t = asyncio.run(make({"sid": 7, "op_type": kind, "keyword_text": "lamp",
                          "campaign_id": "505", "ad_group_id": "506", "match_type": match}))
    assert t["status"] == "awaiting_human"
    res = asyncio.run(op.confirm_ticket(t["id"]))
    assert res["snapshot"]["target_ids"] == ["501"]
    asyncio.run(op.rollback_ticket(t["id"]))
    assert rig.writes[1][1]["undo_id"] == "501"


def test_erp_shares_guards_live_read_and_rollback(rig, monkeypatch):
    rig.ads, rig.erp = False, True

    async def read(dataset, params, **kwargs):
        assert dataset == "sp_keywords" and kwargs["force"]
        return {"rows": [{"keyword_id": 10, **rig.current}]}

    async def request(route, body, **kwargs):
        assert body["sid"] == 7 and kwargs["allow_write"]
        rig.writes.append(body)
        rig.current["bid"] = body["keywords"][0]["bid"]
        return {"data": {"success": [{"keywordId": 10}]}}

    monkeypatch.setattr(ad_sync.lingxing_data, "fetch_dataset", read)
    monkeypatch.setattr(gw, "call_openapi", request)
    ticket = asyncio.run(make())
    assert ticket["intent"]["delivery"]["channel"] == "erp"
    assert asyncio.run(op.confirm_ticket(ticket["id"]))["status"] == "executed"
    assert asyncio.run(op.rollback_ticket(ticket["id"]))["status"] == "rolled_back"
    assert rig.writes[1]["keywords"] == [{"keywordId": 10, "isBaseValue": 0, "bid": 1.0}]


def test_unverified_and_changed_channels_never_substitute(rig):
    rig.ads = False
    t = asyncio.run(make())
    assert t["status"] == "guardrail_blocked"
    rig.ads = True
    tid = asyncio.run(make())["id"]
    rig.ads, rig.erp = False, True
    with pytest.raises(gw.LingXingError):
        asyncio.run(op.confirm_ticket(tid))
    assert not rig.writes


def test_ambiguous_receipt_disables_write_and_never_retries(rig):
    rig.error = True
    tid = asyncio.run(make())["id"]
    with pytest.raises(gw.LingXingError):
        asyncio.run(op.confirm_ticket(tid))
    t = op.get_ticket(tid)
    assert t["status"] == "uncertain" and t["result"]["receipts"]
    assert not gw.is_operate_active()
    rig.cfg["lingxing_operate_enabled"] = True
    with pytest.raises(gw.LingXingError):
        asyncio.run(op.confirm_ticket(tid))
    assert len(rig.writes) == 1


@pytest.mark.parametrize("who", ["agent", "automation:neg_cleanup", "ad-rule", "other"])
def test_global_auto_does_not_bypass_scope(rig, who):
    rig.cfg["lingxing_operate_require_human"] = False
    t = asyncio.run(make(dict(PAYLOAD, opt={"run_id": "forged"})))
    assert "verified_rule" not in t["intent"]
    with pytest.raises(gw.LingXingError):
        asyncio.run(op.confirm_ticket(t["id"], decided_by=who))
    assert not rig.writes


@pytest.mark.parametrize("n", [0, -.5, 1.16, .84, 9999])
def test_hard_bid_limit_cannot_be_relaxed_by_settings(rig, n):
    rig.cfg["lingxing_max_change_pct"] = 100000
    t = asyncio.run(make(dict(PAYLOAD, new_value=n)))
    assert t["status"] == "guardrail_blocked"


def test_grade_and_allowance_boundaries():
    def scores(n, won):
        return [{"won": i < won} for i in range(n)]
    assert rules.grade("keyword_down", scores(15, 12), **VALID)["tier"] == "auto"
    for bad in ({"days": 13}, {"promo": True}, {"locked": True}, {"permitted": False},
                {"significant": False}, {"current": False}):
        assert rules.grade("keyword_down", scores(30, 30), **{**VALID, **bad})["tier"] == "recommend"
    for n, won in [(14, 14), (15, 11)]:
        assert rules.grade("budget_down", scores(n, won), **VALID)["tier"] == "recommend"
    assert rules.grade("keyword_up", scores(30, 26), **VALID)["tier"] == "recommend"
    assert rules.grade("keyword_up", scores(30, 27), **VALID)["tier"] == "auto"
    for won, pct in [(0, 5), (24, 10), (27, 15), (29, 20)]:
        assert rules.allowance([100]*14, scores(30, won))["cap"] == 100*pct
    assert rules.allowance([100]*13, [])["cap"] == 0
    assert rules.impact({"op_type": "keyword_bid", "change": {"bid": .89}, "before": {"bid": 1}}, 37) == 407
    assert rules.impact({"op_type": "keyword_bid", "change": {"bid": .84}, "before": {"bid": 1}}, 20) is None
    assert rules.impact({"op_type": "campaign_budget", "change": {"daily_budget": 11.05},
                         "before": {"daily_budget": 10}}, 8000) == 105
    assert rules.rule_of({"op_type": "keyword_bid", "change": {"bid": .89, "state": "paused"}, "before": {"bid": 1}}) == ""
    assert not op._parse_review('{"approve":"false","risk_score":0}')["approve"]
    assert not op._parse_review('{"approve":true,"risk_score":-1}')["approve"]


def _evidence(days=14, samples=15):
    hist.configure("7", active=True, permitted=True, locks=[], confirmation="7")
    with hist.db(True) as c:
        for d in range(1, days+1):
            c.execute("INSERT INTO ad_observed VALUES(?,?,?)", ("7", hist._day(d), f"run{d}"))
        for i in range(samples):
            score = ledger.dump({"currency": "USD", "won": True, "saved": 3., "orders_delta": 1})
            c.execute("INSERT INTO ad_reviews VALUES(?,?,?,?,?)", (str(i), "7", "keyword_down", hist._day(1), score))


def reports(monkeypatch, *, bad=False):
    async def get(dataset, params, **kw):
        if dataset == "sp_campaign_report":
            return {"rows": [{"currency": "USD", "campaign_id": "6", "clicks": 200, "orders": 12, "cost": 500, "sales": 2000}]}
        if dataset == "sp_keyword_report":
            if bad:
                raise gw.LingXingError("报表中断")
            return {"rows": [{"currency": "USD", "keyword_id": "10", "campaign_id": "6", "keyword_text": "lamp",
                              "clicks": 20, "orders": 2, "cost": 25, "sales": 20}]}
        if dataset == "sp_keywords":
            return {"rows": [{"currency": "USD", "keyword_id": "10", "bid": 1., "state": "enabled"}]}
        return {"rows": []}
    monkeypatch.setattr(ad_sync.lingxing_data, "fetch_dataset", get)


async def scheduled():
    state = await ad_sync.sync(7, scheduled=True)
    jobs = [t for t in asyncio.all_tasks() if t.get_name().startswith("lingxing-ticket-")]
    if jobs:
        await asyncio.gather(*jobs)
    return state


@pytest.mark.parametrize("days,samples,promo,stale,lock", [
    (13, 30, False, False, False), (14, 14, False, False, False), (14, 15, True, False, False),
    (14, 15, False, True, False), (14, 15, False, False, True)])
def test_advice_only_until_every_gate_passes(rig, monkeypatch, days, samples, promo, stale, lock):
    reports(monkeypatch)
    rig.cfg["lingxing_operate_require_human"] = False
    rig.promo, rig.stale = promo, stale
    _evidence(days, samples)
    if lock:
        hist.configure("7", active=True, permitted=True, locks=["keyword_down"], confirmation="7")
    state = asyncio.run(scheduled())
    assert state["days"] == days and state["count"] == 1
    assert state["rules"][0]["reasons"] and not rig.writes and not op.list_tickets()


def test_scheduled_rule_uses_real_run_approval_and_current_day_quota(rig, monkeypatch):
    reports(monkeypatch)
    rig.cfg.update(lingxing_operate_require_human=False, lingxing_bid_step_pct=55)
    _evidence()
    state = asyncio.run(ad_sync.sync(7))
    assert state["quota"]["cap"] == 2500 and state["days"] == 14 and not rig.writes
    state = asyncio.run(scheduled())
    assert len(rig.writes) == 1, op.list_tickets()
    assert rig.writes[0][1]["change"] == {"bid": .85}
    ticket = op.get_ticket(op.list_tickets()[0]["id"])
    assert ticket["status"] == "executed" and ticket["decided_by"] == "ad-rule"
    assert ticket["intent"]["verified_rule"]["run_id"] == state["run_id"]
    assert ticket["intent"]["reservation"]["impact"] == 2100
    assert hist.overview("7")["quota"]["used"] == 2100
    assert hist.overview("8")["quota"]["used"] == 0
    assert len(rig.alerts) == 1
    assert hist.weekly(7)["rules"][0]["executions"] == 1
    assert hist.weekly(7)["rules"][0]["saved"] == 45
    blocked = hist.configure("7", active=True, permitted=True, locks=["keyword_down"], confirmation="7")
    assert blocked["rules"][0]["tier"] == "recommend"
    assert any("降为只建议" in item["title"] for item in hist.inbox_items())


def test_cannot_backfill_from_one_day_or_wrong_account(http, rig, monkeypatch):
    reports(monkeypatch)
    path = "/api/lingxing/ads/rules/7"
    assert http.get(path).json()["settings"]["active"] is False
    assert http.post(path+"/sync").status_code == 409
    cfg = {"active": True, "permitted": True, "locks": []}
    assert http.post(path, json=dict(cfg, confirmation="8")).status_code == 409
    assert http.post(path, json=dict(cfg, days=56, confirmation="7")).status_code == 422
    assert http.post(path, json=dict(cfg, permitted=False)).status_code == 200
    for _ in range(2):
        data = http.post(path+"/sync").json()
        assert data["days"] == 0 and data["fresh"] and data["run_id"]
    assert http.get(path+"/weekly").json()["rules"][0]["executions"] == 0
    assert http.get(path+"/weekly?weeks_ago=-1").status_code == 422
    with hist.db() as c:
        assert c.execute("SELECT COUNT(*) FROM ad_observed").fetchone()[0] == 1
    assert not rig.writes


def test_broken_report_demotes_and_notifies(rig, monkeypatch):
    _evidence()
    reports(monkeypatch)
    assert asyncio.run(ad_sync.sync(7))["rules"][0]["tier"] == "auto"
    reports(monkeypatch, bad=True)
    with pytest.raises(ServiceError, match="报表中断"):
        asyncio.run(ad_sync.sync(7))
    assert not hist.overview(7)["fresh"]
    assert any("暂停" in i["title"] for i in hist.inbox_items())


def test_atomic_quota_race_and_triple_review(rig, monkeypatch):
    reports(monkeypatch)
    rig.cfg["lingxing_operate_require_human"] = False
    _evidence()
    state = asyncio.run(ad_sync.sync(7))
    with hist.db(True) as c:
        for day in range(1, 8):
            blob = c.execute("SELECT stats FROM ad_reports WHERE day=?", (hist._day(day),)).fetchone()[0]
            data = json.loads(blob)
            data["keyword_bid"]["11"] = data["keyword_bid"]["10"]
            c.execute("UPDATE ad_reports SET stats=? WHERE day=?", (ledger.dump(data), hist._day(day)))
    def attempt(i, votes=VOTES, currency="USD"):
        intent = {"op_type": "keyword_bid", "sid": 7, "target_id": str(i), "before": {"bid": 1},
                  "opt": {"metrics": {"currency": currency} if currency else {}},
                  "change": {"bid": .85}, "delivery": {"channel": "ads"},
                  "verified_rule": {"key": "keyword_down", "run_id": state["run_id"], "at": time.time()}}
        try:
            return hist.reserve({"id": str(i), "intent": intent, "reviews": votes})["impact"]
        except gw.LingXingError:
            return 0
    assert attempt(10, {"approved": True, "reviews": VOTES["reviews"][:2]}) == 0
    assert attempt(10, currency="") == attempt(10, currency="CAD") == 0
    assert hist.overview(7)["quota"]["used"] == 0
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(attempt, [10, 11])) == 2100
    assert hist.overview(7)["quota"]["used"] == 2100


def test_desktop_submitted_requires_reconciliation(rig):
    rig.ads = False
    node = store.add_node("local")["node"]
    desk.hello(node, {"types": ["desk.form"], "apps": ["ads_console"]})
    t = asyncio.run(make(dict(PAYLOAD, cur_value=1, node_id=node["id"], site="US", shop="West")))
    asyncio.run(op.confirm_ticket(t["id"]))
    task = desk._claim(node)
    desk.report(node, task["id"], "start", {})
    desk.finish(node, task["id"], True, {"submitted": True})
    op.refresh_deliveries()
    assert op.get_ticket(t["id"])["status"] == "uncertain"
    with pytest.raises(ServiceError):
        asyncio.run(op.reconcile_ticket(t["id"], "me", "wrong", "checked"))
    res = asyncio.run(op.reconcile_ticket(t["id"], "me", t["id"], "已核对"))
    assert res["status"] == "reconciled" and not hist.weekly(7)["rules"][0]["executions"]


def test_real_window_excludes_execution_day_missing_rows_and_manual_changes(rig):
    def stats(cost, sales, orders=3, clicks=20):
        return {"currency": "USD", "cost": cost, "sales": sales, "orders": orders, "clicks": clicks}
    with hist.db(True) as c:
        for key in ["10", "11", "12", "13", "14"]:
            c.execute("INSERT INTO ad_actions VALUES(?,?,?,?,?,?,?,?,?)",
                      (key, "7", hist._day(8), "keyword_down", key, .3, "human", key != "13", key == "14"))
        for age in range(1, 16):
            if age == 8:
                continue
            row = stats(25 if age > 8 else 12, 55)
            entries = dict.fromkeys(["10", "11", "12", "13", "14"], row)
            if age <= 7:
                entries["11"] = stats(10, 55, 1)
            if age == 2:
                del entries["12"]
            c.execute("INSERT INTO ad_reports VALUES(?,?,?,?)",
                      ("7", hist._day(age), ledger.dump(row), ledger.dump({"keyword_bid": entries})))
        hist._review(c, "7")
        hist._review(c, "7")
    r = hist.weekly(7)["rules"][0]
    assert r["mature"] == 2 and r["rate"] == .5 and r["orders_delta"] == -14 and r["saved"] == 196
    assert hist.weekly(7, 1)["rules"][0]["executions"] == 5
    assert rules.evaluate("keyword_up", stats(25, 55), stats(25, 100, 4), target=.3)["won"]
    assert not rules.evaluate("keyword_up", stats(25, 55), stats(40, 100, 4), target=.3)["won"]
    assert rules.evaluate("keyword_down", stats(10, 0, 0), stats(7, 0, 0))["won"]
    assert rules.evaluate("keyword_up", stats(25, 55, clicks=14), stats(25, 100, 4), target=.3) is None


def test_optimizer_paginates_and_refuses_partial_input(monkeypatch):
    day = hist._day(1)
    monkeypatch.setattr(opt, "_window_dates", lambda: [day])
    offsets = []

    async def get(dataset, params, **kw):
        offsets.append(params["offset"])
        return {"rows": [{"currency": "USD", "keyword_id": str(i), "clicks": 4, "cost": 20, "sales": 30, "orders": 1}
                         for i in range(params["offset"], min(params["offset"] + 300, 311))]}

    monkeypatch.setattr(ad_sync.lingxing_data, "fetch_dataset", get)
    result = asyncio.run(opt._agg(7, "sp_keyword_report", lambda row: row["keyword_id"], (), strict=True))
    assert len(result) == 311 and offsets == [0, 300]
    reports(monkeypatch, bad=True)
    with pytest.raises(gw.LingXingError):
        asyncio.run(opt._agg(7, "sp_keyword_report", lambda row: row["keyword_id"], (), strict=True))


def test_without_manual_target_or_margin_no_actions(rig, monkeypatch):
    reports(monkeypatch)
    assert rig.cfg["lingxing_target_acos_override"] == .3
    rig.cfg["lingxing_target_acos_override"] = 0
    result = asyncio.run(opt.run_store(7))
    assert result["quality"] == "partial" and result["target_acos"] is None
    assert not result["candidates"] and not rig.writes


def test_historical_rows_must_have_single_verified_currency():
    stats = {"currency": "USD", "cost": 2, "sales": 8, "orders": 1, "clicks": 5}
    assert hist._sum_stats([stats, stats])["sales"] == 16
    assert not hist._sum_stats([stats, {**stats, "currency": "EUR"}])
    assert not hist._sum_stats([stats, {**stats, "currency": ""}])


def test_optimizer_rule_payload_uses_exact_target(rig, monkeypatch):
    reports(monkeypatch)
    rig.cfg["lingxing_target_acos_override"] = .280042
    result = asyncio.run(opt.run_store(7, strict=True))
    candidate = result["candidates"][0]
    assert candidate["payload"]["opt"]["target_acos"] == candidate["opt_target"] == .280042


def test_rule_averages_and_savings_keep_exact_currency_until_display(rig):
    assert hist.overview(7)["quota"]["daily_average"] is None
    assert rules.allowance([1.004] * 14, [])["daily_average"] == 1.004
    before = {"cost": 1.004, "orders": 0, "sales": 0, "clicks": 40}
    score = rules.evaluate("keyword_down", before, {**before, "cost": 1})
    assert score["saved"] == .004
    with hist.db(True) as c:
        for i in range(3):
            c.execute("INSERT INTO ad_reviews VALUES(?,?,?,?,?)",
                      (str(i), "7", "keyword_down", hist._day(), ledger.dump({**score, "currency": "USD"})))
    rule = hist.weekly(7)["rules"][0]
    assert rule["saved"] == .012 and rule["currency"] == "USD"
    with hist.db(True) as c:
        c.execute("INSERT INTO ad_reviews VALUES(?,?,?,?,?)",
                  ("4", "7", "keyword_down", hist._day(), ledger.dump({**score, "currency": "CAD"})))
    rule = hist.weekly(7)["rules"][0]
    assert rule["saved"] is None and rule["currency"] is None


@pytest.mark.parametrize("currency", ["", "CAD"])
def test_other_currency_cannot_create_scheduled_ticket(rig, monkeypatch, currency):
    reports(monkeypatch)
    rig.cfg["lingxing_operate_require_human"] = False
    _evidence()
    propose = ad_sync._proposals
    observed = []

    async def other(sid):
        run_id, result = await propose(sid)
        candidate = result["candidates"][0]
        assert candidate["payload"]["opt"]["metrics"]["currency"] == "USD"
        candidate["payload"]["opt"]["metrics"]["currency"] = currency
        return run_id, result

    async def capture(payload, source):
        observed.append(payload)

    monkeypatch.setattr(ad_sync, "_proposals", other)
    monkeypatch.setattr(op, "create_manual_ticket", capture)
    state = asyncio.run(scheduled())
    assert state["quota"]["currency"] == "USD" and state["rules"][0]["tier"] == "auto"
    assert state["quality"] == "partial" and "币种" in state["note"]
    assert not observed and not rig.writes
