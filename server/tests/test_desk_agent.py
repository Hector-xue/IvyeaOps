"""可选跨仓库契约测试。IvyeaAgent 与 IvyeaOps 放在同一目录时，真实节点客户端直连 FastAPI。"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def test_agent_round_trip(monkeypatch, tmp_path):
    repo = Path(__file__).resolve().parents[3] / "ivyea-agent"
    if not (repo / "ivyea_agent/desk/node.py").exists():
        pytest.skip("未检出配套的 IvyeaAgent")
    monkeypatch.syspath_prepend(str(repo))
    monkeypatch.setenv("IVYEA_HOME", str(tmp_path / "node"))
    from ivyea_agent.desk import gate, node
    from ivyea_agent.desk.protocol import Window, Element
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    try:
        if asyncio.get_event_loop().is_closed():
            raise RuntimeError
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    from app.main import app
    from app.services.desk import service, store

    class Driver:
        name = "fixture"
        writes = 0

        def available(self):
            return True, ""

        def locked(self):
            return False

        def windows(self):
            return [Window("h", "广告", "chrome.exe", "https://erp.lingxing.com/")]

        def tree(self, win, region=""):
            return Element("doc", "doc", "表单", children=[self.read(win, "b")])

        def read(self, win, ref):
            return Element("b", "button", "提交")

        def act(self, *args, **kwargs):
            self.writes += 1
            return "已提交测试表单"

    issued = store.add_node("测试电脑")
    token = issued["token"]
    driver = Driver()
    client = TestClient(app, base_url="http://testserver/api/desk-node/", headers={"Authorization": "Bearer " + token})
    real_post = client.post

    def post(path, **kwargs):
        resp = real_post(path, **kwargs)
        if resp.is_success and resp.json().get("confirm_id"):
            assert driver.writes == 0
            service.decide(resp.json()["confirm_id"], True, "admin")
        return resp

    monkeypatch.setattr(client, "post", post)
    lines = iter(("click 2", "done 结束"))
    worker = node.Node(client, driver, gate.Config(), local=lambda s: True, brain=lambda msgs: [next(lines)])
    for kind, params in [("desk.ping", {}), ("desk.inspect", {"app": "lingxing"}),
                         ("desk.goal", {"app": "lingxing", "goal": "模拟表单"})]:
        task = service.create(kind, params)
        assert worker.once(0)["ok"]
        result = service.detail(task["id"])
        assert result["status"] == "done"
        assert token not in str(result)
    assert driver.writes == 1
    assert result["confirm_history"][0]["decision"] == "approve"
    assert result["result"]["model_calls"] == 2
    assert [s["kind"] for s in result["steps"]] == ["intent", "act"]
    store.revoke_node(issued["node"]["id"])
    with pytest.raises(node.Revoked):
        worker.once(0)
