"""Agent → panel bridge: *_generate_report tools run the real flow and persist to history."""
from __future__ import annotations

import asyncio

import app.routers.market as market
from app.services import market_research
from app.services import playbook_report
import pytest

from app.services import (ai_synthesis_service, ivyea_ops_tools,
                          playbook_synthesis_service, sorftime_service)
from app.services.insight import bridge as insight_bridge


@pytest.fixture(autouse=True)
def _old_flow(monkeypatch):
    """这里测的是老路子（AI 直写 + 落老历史）。Sorftime 配好时市场 / 打法 / 深度分析改走统一报告引擎
    （那条路在 test_insight 里测）；全量跑时别的测试会往系统配置写一个假 Sorftime key，
    不钉住的话这几条会被分到新引擎、去连一个没人听的端口。"""
    monkeypatch.setattr(insight_bridge, "available", lambda: False)


def test_market_generate_report_persists_to_history(tmp_path, monkeypatch):
    monkeypatch.setattr(market_research, "history_db_path", lambda: str(tmp_path / "mh.sqlite3"))

    async def fake_kw(q, m, prog):
        return ({"k": 1}, [])

    monkeypatch.setattr(sorftime_service, "keyword_pipeline", fake_kw)

    async def fake_synth(mode, q, m, data, source='Sorftime'):
        yield ("_attempt", "deepseek")
        yield ("deepseek", "# 市场调研报告\n正文")

    monkeypatch.setattr(ai_synthesis_service, "synthesize", fake_synth)

    res = asyncio.run(ivyea_ops_tools.call_tool("market_generate_report", {"query": "yoga mat"}))
    assert res["ok"] is True
    assert res["result"]["saved_to"] == "market_history"
    hist = market_research.list_history()
    assert len(hist) == 1 and hist[0]["query"] == "yoga mat" and hist[0]["report"]


def test_playbook_generate_report_persists_to_history(tmp_path, monkeypatch):
    monkeypatch.setattr(playbook_report, "history_db_path", lambda: str(tmp_path / "pb.sqlite3"))

    async def fake_kw(q, m, prog):
        return ({"k": 1}, [])

    monkeypatch.setattr(sorftime_service, "keyword_pipeline", fake_kw)

    async def fake_synth(mode, q, m, price, cost, data, source="Sorftime"):
        assert source == "Sorftime"
        yield ("_attempt", "deepseek")
        yield ("deepseek", "# 打法推荐\n正文")

    monkeypatch.setattr(playbook_synthesis_service, "synthesize", fake_synth)

    res = asyncio.run(ivyea_ops_tools.call_tool("playbook_generate_report", {"query": "yoga mat"}))
    assert res["ok"] is True
    assert res["result"]["saved_to"] == "playbook_history"
    hist = playbook_report.list_history()
    assert len(hist) == 1 and hist[0]["data_source"] == "sorftime"


def test_deep_generate_report_persists_to_history(tmp_path, monkeypatch):
    import app.routers.deep_analysis as da
    import app.services.deep_analysis as da_svc
    from app.services import sif_service
    monkeypatch.setattr(da_svc, "history_db_path", lambda: str(tmp_path / "dh.sqlite3"))

    async def fake_kw(q, c, a):
        return {"top": [{"asin": "B0", "share": 0.1}]}

    monkeypatch.setattr(sif_service, "keyword_competition", fake_kw)

    async def fake_gen(prompt):
        return "# 关键词竞争分析报告\n正文"

    monkeypatch.setattr(ai_synthesis_service, "generate_text", fake_gen)

    res = asyncio.run(ivyea_ops_tools.call_tool(
        "deep_generate_report", {"tool": "keyword", "query": "yoga mat"}))
    assert res["ok"] is True
    assert res["result"]["saved_to"] == "deep_analysis_history"
    hist = da.get_history(_user="bridge")
    assert len(hist) == 1 and hist[0]["tool"] == "keyword" and hist[0]["report"]


def test_report_from_the_console_uses_the_main_brain_without_tools(monkeypatch):
    """只配了 agent 主脑的用户，从任务台也要出得了报告；不带工具就不会套娃。"""
    sent = {}

    class Resp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def raise_for_status(self):
            pass

        async def aiter_lines(self):
            for ln in ("event: token", 'data: {"text": "# 报告"}', ""):
                yield ln

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            sent.update(json)
            return Resp()

    from app.services import ivyea_agent_service
    monkeypatch.setattr(ivyea_agent_service, "ensure_available", lambda: {"available": True})
    from app.services.agent_backends import ivyea as ivyea_backend
    from app.services.agent_backends import registry
    monkeypatch.setattr(ivyea_backend.httpx, "AsyncClient", Client)
    monkeypatch.setattr(registry, "current_id", lambda: "ivyea")
    monkeypatch.setattr(ai_synthesis_service, "_build_prompt", lambda *a, **k: "p")

    async def run():
        return [(p, c) async for p, c in ai_synthesis_service.synthesize("keyword", "q", "US", {})]

    out = asyncio.run(run())
    assert ("ivyea", "# 报告") in out
    assert sent["use_tools"] is False and "ops_bridge" not in sent


def test_default_text_chain_leads_with_ivyea_agent(monkeypatch):
    # 没选过全局智能体（老用户/新装）就是 IvyeaAgent —— 改默认不能打断不做设置的人
    from app.core import hub_settings
    real = hub_settings.get
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: "" if k == "global_agent" else real(k, d))
    assert ai_synthesis_service._text_provider_chain()[0] == "ivyea"


def test_market_data_source_dispatch(monkeypatch, tmp_path):
    monkeypatch.setattr(market_research, "history_db_path", lambda: str(tmp_path / "mh.sqlite3"))
    from app.services import sellersprite_service
    seen = {"src": None}

    async def ss_kw(q, m, prog):
        seen["src"] = "sellersprite"
        return ({"关键词流量": {"x": 1}}, [])

    async def sf_kw(q, m, prog):
        seen["src"] = "sorftime"
        return ({"k": 1}, [])

    monkeypatch.setattr(sellersprite_service, "keyword_pipeline", ss_kw)
    monkeypatch.setattr(sorftime_service, "keyword_pipeline", sf_kw)

    async def fake_synth(mode, q, m, data, source='Sorftime'):
        yield ("deepseek", "# r")

    monkeypatch.setattr(ai_synthesis_service, "synthesize", fake_synth)

    asyncio.run(market_research.generate_report("keyword", "yoga mat", "US", "sellersprite"))
    assert seen["src"] == "sellersprite"
    assert market_research.list_history()[0]["data_source"] == "sellersprite"
    asyncio.run(market_research.generate_report("keyword", "yoga mat", "US", "sorftime"))
    assert seen["src"] == "sorftime"


def test_playbook_data_source_dispatch_and_prompt_label(monkeypatch, tmp_path):
    monkeypatch.setattr(playbook_report, "history_db_path", lambda: str(tmp_path / "pb-source.sqlite3"))
    from app.services import sellersprite_service
    seen = {"pipeline": None, "source": None}

    async def ss_kw(q, m, prog):
        seen["pipeline"] = "sellersprite"
        return ({"ABA 排名趋势": {"rank": 12}}, [])

    async def sf_kw(q, m, prog):
        seen["pipeline"] = "sorftime"
        return ({"keyword_detail": {"volume": 100}}, [])

    async def fake_synth(mode, q, m, price, cost, data, source="Sorftime"):
        seen["source"] = source
        yield ("deepseek", "# playbook")

    monkeypatch.setattr(sellersprite_service, "keyword_pipeline", ss_kw)
    monkeypatch.setattr(sorftime_service, "keyword_pipeline", sf_kw)
    monkeypatch.setattr(playbook_synthesis_service, "synthesize", fake_synth)

    result = asyncio.run(playbook_report.generate_report(
        "keyword", "yoga mat", "US", "29.99", "8", "sellersprite",
    ))
    assert seen == {"pipeline": "sellersprite", "source": "卖家精灵"}
    assert result["data_source"] == "sellersprite"
    assert playbook_report.list_history()[0]["data_source"] == "sellersprite"


def test_streams_report_actual_selected_data_source(monkeypatch):
    from app.services import sellersprite_service

    async def ss_kw(q, m, prog):
        return ({"keyword": {"rank": 1}}, [])

    async def fake_synth(*args, **kwargs):
        yield ("deepseek", "# report")

    monkeypatch.setattr(sellersprite_service, "keyword_pipeline", ss_kw)
    monkeypatch.setattr(ai_synthesis_service, "synthesize", fake_synth)

    async def collect():
        req = market.ResearchReq(mode="keyword", query="mat", marketplace="US", data_source="sellersprite")
        return "".join([chunk async for chunk in market._run_research(req)])

    output = asyncio.run(collect())
    assert '"type": "source"' in output
    assert '"actual": "sellersprite"' in output
    assert '"data_source_label": "卖家精灵"' in output


def test_selected_source_failure_never_silently_falls_back(monkeypatch):
    from app.services import sellersprite_service
    called = {"synth": False}

    async def failed_ss(q, m, prog):
        return ({}, ["卖家精灵 key 未配置"])

    async def forbidden_synth(*args, **kwargs):
        called["synth"] = True
        yield ("deepseek", "must not run")

    monkeypatch.setattr(sellersprite_service, "keyword_pipeline", failed_ss)
    monkeypatch.setattr(ai_synthesis_service, "synthesize", forbidden_synth)

    async def collect():
        req = market.ResearchReq(mode="keyword", query="mat", marketplace="US", data_source="sellersprite")
        return "".join([chunk async for chunk in market._run_research(req)])

    output = asyncio.run(collect())
    assert called["synth"] is False
    assert "卖家精灵 数据采集失败" in output
    assert "Sorftime" not in output


def test_market_ui_uses_server_side_sorftime_key_even_when_hermes_is_first(monkeypatch):
    calls = {"pipeline": 0, "native": 0}

    monkeypatch.setattr(ai_synthesis_service, "_text_provider_chain", lambda: ["hermes", "deepseek"])

    async def fake_pipeline(query, marketplace, progress):
        calls["pipeline"] += 1
        return {"product_report": {"asin": query}}, []

    async def forbidden_native(*args, **kwargs):
        calls["native"] += 1
        yield "hermes", "should not run"

    async def fake_synth(*args, **kwargs):
        yield "deepseek", "# report"

    monkeypatch.setattr(sorftime_service, "asin_pipeline", fake_pipeline)
    monkeypatch.setattr(ai_synthesis_service, "synthesize_native", forbidden_native)
    monkeypatch.setattr(ai_synthesis_service, "synthesize", fake_synth)

    async def collect():
        req = market.ResearchReq(mode="asin", query="B0TEST", marketplace="US")
        return "".join([chunk async for chunk in market._run_research(req)])

    output = asyncio.run(collect())
    assert calls == {"pipeline": 1, "native": 0}
    assert "# report" in output


def test_new_generate_tools_registered_and_listed():
    names = {t.name for t in ivyea_ops_tools.TOOLS}
    assert {"market_generate_report", "playbook_generate_report"} <= names
    listed = {t["name"] for t in ivyea_ops_tools.list_tools(module="market")["tools"]}
    assert "market_generate_report" in listed
