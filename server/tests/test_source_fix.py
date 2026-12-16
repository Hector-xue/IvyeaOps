"""数据源接口变了 → 「让智能体修」和「重新检查这一项」（2026-12-16）。

钉住的是：
  * 让智能体修：带上问题、接口真实返回、代码里的调用点，交给自动修复（用拼好的提示词，不走报错那套）；
    接口清单类改带参数说明，不花点；问题已经不在了给 404 语义；
  * 重新检查：只调这一个接口，好了就从列表消失（连带使用中发现的同一接口），没好就还在；
    接口清单类重比清单；每周实测没覆盖的接口说清楚检查不了；
  * 接口返回给连接中心时，每条带「能不能单独重新检查」。
"""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

import pytest

from app.services import autofix_service
from app.services import source_canary as sc
from app.services import source_fix
from app.services import source_health as sh

FLAT = {"doc": {"docKey": "each element is a text of \"yyyyMM=N\"."}, "data": [202410, 10, 202411, 20]}


@pytest.fixture(autouse=True)
def _state(monkeypatch):
    p = sh._path()
    if p.exists():
        p.unlink()
    from app.services import notify
    monkeypatch.setattr(notify, "send_sync", lambda *a, **k: None)

    async def send(*a, **k):
        return True
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(sh, "configured", lambda source="sorftime": True)
    yield
    if p.exists():
        p.unlink()


def _seed(canary=(), drift=(), contract=()):
    now = time.time()
    with sh._LOCK:
        st = sh._load()
        s = sh._src(st, "sorftime")
        s["canary"] = {"checked_at": now, "problems": list(canary),
                       "samples": {"keyword": "yoga mat", "asin": "B0X", "node": "3413551", "site": "US"}}
        s["contract"] = {"checked_at": now, "problems": list(contract)}
        for tool, what in drift:
            s["drift"][f"{tool}:{what}"] = {"tool": tool, "what": what, "first": now, "last": now, "count": 1}
        sh._save(st)


def _fake_sorftime(monkeypatch, answer):
    from app.services import sorftime_service as st_mod
    calls = []

    @asynccontextmanager
    async def client():
        yield object()

    async def call(_c, tool, args, _i=1):
        calls.append((tool, args))
        return tool, answer, None
    monkeypatch.setattr(st_mod, "_make_client", client)
    monkeypatch.setattr(st_mod, "_safe_call", call)
    return calls


CT = {"key": "canary:category_trend:类目走势解析为空", "tool": "category_trend", "what": "类目走势解析为空"}


def test_recheck_clears_a_fixed_canary_problem_and_the_same_tools_drift(monkeypatch):
    _seed(canary=[CT], drift=[("category_trend", "类目走势解析为空")])
    calls = _fake_sorftime(monkeypatch, FLAT)
    r = asyncio.run(sc.recheck("sorftime", CT["key"]))
    assert r["ok"] is True
    assert calls == [("category_trend", {"node_id": "3413551", "amz_site": "US"})]   # 用上次实测的样本，只调这一个
    assert sh.status()["problems"] == []


def test_recheck_keeps_a_problem_that_is_still_there(monkeypatch):
    other = {"key": "canary:keyword_trend:搜索量走势解析为空", "tool": "keyword_trend", "what": "搜索量走势解析为空"}
    _seed(canary=[CT, other])
    _fake_sorftime(monkeypatch, {"doc": {}, "data": {}})
    r = asyncio.run(sc.recheck("sorftime", CT["key"]))
    assert r["ok"] is False
    assert sorted(p["tool"] for p in sh.status()["problems"]) == ["category_trend", "keyword_trend"]


def test_recheck_contract_recompares_the_free_tool_list(monkeypatch):
    gone = {"key": "contract:category_trend:gone", "tool": "category_trend", "what": "接口已下线或改名"}
    _seed(contract=[gone])
    ran = []

    async def contract(source="sorftime"):
        ran.append(source)
        with sh._LOCK:
            st = sh._load()
            sh._src(st, source)["contract"] = {"checked_at": time.time(), "problems": []}
            sh._save(st)
    monkeypatch.setattr(sc, "check_contract", contract)
    assert asyncio.run(sc.recheck("sorftime", gone["key"])) == {"tool": "category_trend", "ok": True}
    assert ran == ["sorftime"]


def test_recheck_tool_outside_the_weekly_test_says_so():
    _seed(drift=[("product_traffic_terms", "流量词解析为空")])
    assert "product_traffic_terms" not in sc.check_tools()
    with pytest.raises(ValueError, match="没覆盖"):
        asyncio.run(sc.recheck("sorftime", "drift:product_traffic_terms:流量词解析为空"))


def test_fix_hands_the_agent_the_live_answer_and_the_call_sites(monkeypatch):
    _seed(canary=[CT])
    _fake_sorftime(monkeypatch, FLAT)
    got = {}

    async def start(error, prompt=""):
        got.update(error=error, prompt=prompt)
        return {"id": "j1", "status": "running"}
    monkeypatch.setattr(autofix_service, "start_diagnose", start)
    assert asyncio.run(source_fix.start(CT["key"]))["id"] == "j1"
    p = got["prompt"]
    assert "`category_trend`" in p and "类目走势解析为空" in p and "选品分析" in p
    assert "202410" in p and "docKey" in p                                  # 原样返回
    assert "server/app/services/selection/source_sorftime.py:" in p         # 调用点带行号
    assert "server/app/services/selection/parse.py:" in p and "def category_trend(" in p   # 解析函数本身也指给它
    assert "新旧两种形状都认" in p and "禁止" in p
    assert got["error"]["feature"] == "Sorftime 接口 category_trend"


def test_fix_contract_problem_brings_the_param_schema_not_a_paid_call(monkeypatch):
    req = {"key": "contract:product_reviews:required:sort", "tool": "product_reviews", "what": "新增了必填参数 sort"}
    _seed(contract=[req])
    calls = _fake_sorftime(monkeypatch, FLAT)

    async def tools(source):
        return [{"name": "product_reviews", "inputSchema": {"properties": {"asin": {}, "sort": {}}, "required": ["sort"]}}]
    monkeypatch.setattr(sc, "_tools_list", tools)
    got = {}

    async def start(error, prompt=""):
        got["prompt"] = prompt
        return {"id": "j2"}
    monkeypatch.setattr(autofix_service, "start_diagnose", start)
    asyncio.run(source_fix.start(req["key"]))
    assert calls == [] and '"required"' in got["prompt"] and "CONTRACT" in got["prompt"]


def test_fix_gone_problem_is_lookup_error():
    _seed()
    with pytest.raises(LookupError):
        asyncio.run(source_fix.start("canary:category_trend:类目走势解析为空"))


def test_health_view_marks_what_can_be_rechecked():
    from app.routers.connections import _health_view
    _seed(canary=[CT], drift=[("product_traffic_terms", "流量词解析为空")],
          contract=[{"key": "contract:x:gone", "tool": "x", "what": "接口已下线或改名"}])
    flags = {p["tool"]: p["recheck"] for p in _health_view()["problems"]}
    assert flags == {"category_trend": True, "product_traffic_terms": False, "x": True}


def test_autofix_job_does_not_leak_the_prompt():
    job = autofix_service.Job(id="x", error={}, prompt="secret context")
    assert "prompt" not in job.public()
