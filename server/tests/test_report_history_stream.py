"""从实际 SSE 路由到历史回读。只替换外部采集、模型和测试身份。"""
from __future__ import annotations

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core.security import require_user
from app.routers import market, playbook
from app.services import ai_synthesis_service, playbook_synthesis_service, sorftime_service


@pytest.mark.parametrize("route,synthesis,action", [
    pytest.param(playbook, playbook_synthesis_service, "/generate", id="playbook"),
    pytest.param(market, ai_synthesis_service, "/research", id="market"),
])
def test_stream_save_refresh_edit_and_delete(route, synthesis, action, monkeypatch, tmp_path):
    async def collect(query, market, progress):
        assert (query, market) == ("desk lamp", "US")
        return {"sample": 12}, []

    async def synthesize(mode, query, market, *args, **kwargs):
        assert args[-1] == {"sample": 12}
        yield "_attempt", "fixture"
        yield "fixture", "# 灯具\n"
        yield "fixture", "合成样本"

    monkeypatch.setattr(sorftime_service, "keyword_pipeline", collect)
    monkeypatch.setattr(synthesis, "synthesize", synthesize)
    monkeypatch.setattr(route.svc, "history_db_path", lambda: str(tmp_path / "events.sqlite3"))
    app = FastAPI()
    prefix = "/api/" + route.__name__.split(".")[-1]
    app.include_router(route.router, prefix=prefix)
    app.dependency_overrides[require_user] = lambda: "fixture"
    history = prefix + "/history"
    args = {"mode": "keyword", "query": "desk lamp", "marketplace": "US", "data_source": "sorftime"}
    if route is playbook:
        args.update(price="35", cost="17")
    with TestClient(app) as c:
        response = c.post(prefix + action, json=args)
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
        stream = [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]
        done = stream[-1]
        assert done["type"] == "done" and done["provider"] == "fixture"
        body = "".join(e["text"] for e in stream if e["type"] == "token")
        assert body == "# 灯具\n合成样本"
        assert c.get(history).json() == []
        post = dict(args, ts=1700000000000, id="1700000000000", report=body,
                    elapsed_s=done["elapsed_s"], provider=done["provider"])
        result = c.post(history, json=post).json()
        assert result["status"] == "created" and result["id"] != post["id"]
        assert c.post(history, json=post).json() == dict(result, status="replayed")
    with TestClient(app) as c:
        row, = c.get(history).json()
        assert (row["id"], row["version"], row["report"]) == (result["id"], result["version"], body)
        changed = dict(post, id=row["id"], report="已修改")
        assert c.post(history, json=changed).status_code == 409
        changed.update(expected_version=row["version"])
        updated = c.post(history, json=changed).json()
        assert updated["status"] == "updated"
        assert c.get(history).json()[0]["report"] == "已修改"
        target = history + "/" + row["id"]
        assert c.delete(target).status_code == 409
        assert c.delete(target, headers={"X-Ops-History": row["version"]}).status_code == 409
        assert c.get(history).json()[0]["report"] == "已修改"
        assert c.delete(target, headers={"X-Ops-History": updated["version"]}).json()["ok"]
        assert c.post(history, json=post).status_code == 409
        assert c.get(history).json() == []
