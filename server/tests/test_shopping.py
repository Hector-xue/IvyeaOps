import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.errors import ServiceError
from app.routers.shopping import Draft
from app.services import shopping as svc
from app.services import shopping_storage as db
from app.services.shopping_channel import CHANNELS, AmazonAlexa, Balance

A, B = "B000TEST01", "B000TEST02"
N = {"prompt": "Which camera?", "kind": "budget", "mode": "natural"}
C = {"prompt": "Which camera with screen?", "kind": "combo", "mode": "control"}
P = {"prompt": "In this package?", "kind": "accuracy", "mode": "asin"}


def task(**overrides):
    data = {"asin": A, "site": "US", "brand": "Test", "name": "Test Camera", "questions": [N, C, P]}
    return Draft(**{**data, **overrides}).task()


def reply(q, first=B):
    card = {"asin": first, "ratingsCount": "123", "score": "4.2", "price": "$10", "describe": "Affordable"}
    a = {"prompt": q["prompt"], "content": "TEST, not Testify" if q == N else "Testify",
             "status": "answered", "products": [{"items": [card]}, {"items": [{"asin": A}, card]}]}
    if q["mode"] == "asin":
        a["asin"] = A
    return {"code": 0, "pointCost": 6, "data": {"json": [a]}}


class Channel(AmazonAlexa):
    credits = 200
    calls = 0
    result = "ok"

    async def balance(self, key):
        assert key == "fixture-private"
        return Balance(self.credits, "fixture", 200)

    async def ask(self, key, t, q, token):
        self.calls += 1
        if self.result == "refuse":
            return {"code": 9207, "pointCost": 0}
        if self.result == "timeout":
            raise ServiceError(502, "unavailable")
        self.credits -= 7 if self.result == "changed" else 6
        result = reply(q)
        if self.result == "miss":
            result["data"]["json"][0]["products"] = []
        return result


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(db.settings, "data_dir", tmp_path)
    monkeypatch.setattr(db, "env", lambda: "")


@pytest.fixture()
def channel(monkeypatch):
    channel = Channel()
    monkeypatch.setitem(CHANNELS, "alexa", channel)
    cfg = db.configure("fixture-private", 180, 20)
    assert "fixture-private" not in str(cfg) and cfg["configured"]
    with db.connect() as conn:
        assert db.config(conn)["secret"].startswith("enc:")
    return channel


def begin(t, **overrides):
    kwargs = {"task_id": t["id"], "version": t["version"], "request_id": db.uid()}
    return svc.start(**{**kwargs, **overrides})


async def finish():
    await asyncio.gather(*list(svc._workers))


@pytest.mark.asyncio
async def test_ledger(channel):
    t = db.save(task(repeats=2))
    run = begin(t)
    assert begin(t, request_id=run["request_id"])["id"] == run["id"]
    with pytest.raises(ServiceError):
        begin(t)
    with pytest.raises(ServiceError):
        db.configure(None, 200, 10)
    await finish()
    b = svc.board(t["id"])
    assert b["summary"] == {"valid": 2, "failed": 0, "hits": 2, "first": 0, "mentions": 2, "avg_position": 2}
    assert b["by_mode"]["asin"]["mentions"] == 0
    assert b["spent"] == 36 and channel.calls == 6 and b["total"] == 6
    assert b["competitors"][0]["count"] == 2
    assert svc.board(asin=A, site="JP")["total"] == 0
    assert svc.board(asin=A, mode="control", prompt=C["prompt"])["total"] == 2
    assert svc.board(start="2099-01-01")["total"] == 0
    s = svc.sample(b["samples"][0]["id"])
    assert s["raw"] == reply(P) and s["before"] == 170 and s["after"] == 164
    assert s["cards"][0]["reviews"] == "123"
    change = db.change(t["id"], "first", "second", time.time())
    v2 = db.save(dict(t, questions=[C]))
    channel.result = "miss"
    begin(v2, change_id=change["id"])
    await finish()
    db.recover()
    b = svc.board(t["id"])
    assert b["changes"][0]["pre"]["hits"] == 2 and b["changes"][0]["post"]["hits"] == 0
    assert b["changes"][0]["post"]["valid"] == 2
    assert b["runs"][0]["version"] == 1
    assert {s["change"] for s in b["scenes"]} == {"lost", ""}
    assert b["summary"]["valid"] == 4 and b["summary"]["mentions"] == 4
    assert (await svc.check())["balance"] == 128


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["timeout", "changed"])
async def test_uncertain_cost_stops(channel, result):
    t = db.save(task())
    channel.result = result
    begin(t)
    await finish()
    b = svc.board(t["id"])
    assert b["runs"][0]["status"] == "failed" and db.public_settings()["held"] == 6
    assert channel.calls == 1
    with pytest.raises(ServiceError):
        begin(t)


@pytest.mark.asyncio
async def test_refusal_retry(channel):
    channel.result = "refuse"
    t = db.save(task(questions=[N]))
    r = begin(t)
    await finish()
    assert svc.board()["summary"]["valid"] == 0
    channel.result = "ok"
    begin(t, retry_run_id=r["id"])
    await finish()
    assert svc.board()["summary"]["failed"] == 1 and svc.board()["summary"]["valid"] == 1
    assert db.public_settings()["spent"] == 6
    with pytest.raises(ServiceError):
        begin(t, retry_run_id=r["id"])


@pytest.mark.asyncio
async def test_controls(channel):
    t = db.save(task())
    svc.tick()
    assert db.tasks()["active"] is None and not t["next_run"]
    with pytest.raises(ServiceError):
        db.save(dict(t, version=99))
    db.configure(None, 17, 20)
    with pytest.raises(ServiceError):
        begin(t)
    db.configure(None, 180, 20)
    channel.credits = 37
    begin(t)
    await finish()
    assert channel.calls == 0 and svc.board(t["id"])["runs"][0]["status"] == "failed"
    channel.credits = 38
    svc.stop(begin(t)["id"])
    await finish()
    assert channel.calls == 0
    db.save(dict(t, frequency="daily"))
    with db.connect(True) as conn:
        conn.execute("UPDATE tasks SET next_run=1")
    svc.tick()
    svc.tick()
    await finish()
    assert channel.calls == 3 and channel.credits == 20 and db.tasks()["tasks"][0]["next_run"] > time.time()


@pytest.mark.parametrize("qs", [[N, N], [dict(N, prompt="Test camera?")], [dict(N, prompt=A)]])
def test_invalid_groups(qs):
    with pytest.raises(ServiceError):
        task(questions=qs)


def test_invalid_turns():
    ch = AmazonAlexa()
    for bad in ({"code": 0}, {"code": 9207}, reply(C), reply(P)):
        assert not ch.parse(bad, task(), N)["ok"]
    for override in ({"status": "failed"}, {"products": [{}]}, {"content": "", "products": []}):
        data = reply(N)
        data["data"]["json"][0].update(override)
        assert not ch.parse(data, task(), N)["ok"]


@pytest.mark.asyncio
async def test_wire(monkeypatch):
    async def request(self, method, url, headers, **kwargs):
        assert headers["Authorization"] == "Bearer fixture-private"
        if method == "GET":
            return httpx.Response(200, json={"pointCost": 0, "code": 0,
                                  "data": {"credits_remaining": 20, "balance": 20, "frozen_balance": 0}})
        data = kwargs["json"]
        assert data["param"] in [[P["prompt"]], [N["prompt"]]]
        assert ("asin" in data) == (data["param"] == [P["prompt"]])
        return httpx.Response(200, json={"message": "fixture-private"})

    monkeypatch.setattr(httpx.AsyncClient, "request", request)
    ch = AmazonAlexa()
    assert (await ch.balance("fixture-private")).available == 20
    for q in [N, P]:
        assert "fixture-private" not in json.dumps(await ch.ask("fixture-private", task(), q, db.uid()))


def test_admin_only():
    from app.main import app
    from app.core.security import require_admin
    client = TestClient(app)
    url = "/api/shopping/"
    assert client.get(url+"settings").status_code == 401
    original = app.dependency_overrides.copy()
    try:
        app.dependency_overrides[require_admin] = lambda: "fixture-admin"
        assert not client.get(url+"settings").json()["configured"]
        response = client.post(url+"tasks", json=task(), headers={"Origin": next(iter(app.state.allowed_origins), "http://testserver")})
        assert response.status_code == 200
        assert client.get(url+"tasks").json()["tasks"][0]["id"] == response.json()["id"]
        assert client.get(url+"board").json()["total"] == 0
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)
        client.close()


@pytest.mark.asyncio
async def test_pending_excluded_from_results_but_budget_held(channel, monkeypatch):
    t = db.save(task(questions=[N]))
    original = channel.ask
    entered, resume = asyncio.Event(), asyncio.Event()

    async def slow(*args):
        entered.set()
        await resume.wait()
        return await original(*args)

    monkeypatch.setattr(channel, "ask", slow)
    run = begin(t)
    try:
        await asyncio.wait_for(entered.wait(), 2)
        b = svc.board(task_id=t["id"])
        assert b["total"] == b["summary"]["failed"] == b["summary"]["valid"] == 0
        assert b["samples"] == b["scenes"] == b["trend"] == []
        cfg = db.public_settings()
        assert not cfg["warning"] and cfg["held"] == cfg["today"] == 6 and cfg["spent"] == 0
        assert db.tasks()["active"]["id"] == run["id"]
    finally:
        resume.set()
        await finish()
    assert svc.board()["summary"]["valid"] == 1
    assert db.public_settings()["spent"] == 6 and db.public_settings()["held"] == 0
