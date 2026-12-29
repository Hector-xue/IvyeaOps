"""共享层错误和状态必须能从真实协议读回。"""
from __future__ import annotations

import asyncio
import json
from urllib.error import HTTPError, URLError

import pytest

from app.services import ivyea_agent_service as ia
from app.services.shared_layer import tools


def call(tool_name, **args):
    packet = asyncio.run(tools.call("ivyea_" + tool_name, args))
    return packet["isError"], json.loads(packet["content"][0]["text"])


@pytest.mark.parametrize("method,tool,args", [
    ("memory_get", "memory_get", {"name": "missing"}),
    ("memory_list", "memory_search", {"query": "sample"}),
    ("memory_write", "memory_save", {"name": "dup", "content": "x"}),
    ("knowledge_search", "knowledge_search", {"query": "sample"}),
    ("knowledge_card", "knowledge_card", {"card_id": "missing"}),
])
@pytest.mark.parametrize("result", [{"ok": False, "error": "not_found"}, {}, {"ok": True, "entry": {}}])
def test_agent_business_failure(monkeypatch, method, tool, args, result):
    if method == "memory_write" and result.get("ok"):
        result = {"ok": "false"}
    monkeypatch.setattr(ia, method, lambda *_: result)
    failed, data = call(tool, **args)
    assert failed and data["ok"] is False and data["error"] == result.get("error", "unknown")


@pytest.mark.parametrize("status,code", [(401, "permission_denied"), (403, "permission_denied"),
                                         (404, "not_found"), (429, "rate_limited"), (503, "unavailable"),
                                         (0, "timeout"), (-1, "unavailable")])
def test_transport_then_recovery(monkeypatch, status, code):
    import io
    calls = []
    def fake(*args, **kw):
        calls.append(1)
        if len(calls) == 1:
            if status > 0:
                raise HTTPError("http://invalid", status, "token=private", {}, io.BytesIO(b'{"detail":"token=private"}'))
            raise URLError(TimeoutError() if not status else ConnectionResetError())
        return io.BytesIO(b'{"ok":true,"entries":[]}')
    monkeypatch.setattr(ia.urllib.request, "urlopen", fake)
    failed, data = call("memory_search", query="zzz")
    assert failed and data["error"] == code and "private" not in str(data)
    failed, data = call("memory_search", query="zzz")
    assert not failed and data["results"] == [] and data["total"] == 0
    assert len(calls) == 2


def test_ambiguous_write_not_replayed(monkeypatch):
    calls = []
    def lost(data):
        calls.append(data)
        raise TimeoutError("Authorization: Bearer private")
    monkeypatch.setattr(ia, "memory_write", lost)
    failed, data = call("memory_save", name="memo", content="test")
    assert failed and data["error"] == "unknown" and "private" not in str(data)
    assert "核对" in data["detail"] and len(calls) == 1


def test_invalid_replace_never_writes(monkeypatch):
    monkeypatch.setattr(ia, "memory_write", lambda data: pytest.fail("type error passed"))
    assert call("memory_save", name="memo", content="test", replace="false")[0]


def test_partial_retains_known_result(monkeypatch):
    from app.services import sorftime_service
    async def source(*args):
        return {"one": {"sales": 0}}, ["two: token=private"]
    monkeypatch.setattr(sorftime_service, "keyword_pipeline", source)
    failed, data = call("keyword_research", keyword="mock")
    assert failed and data["error"] == "partial" and data["data"]["one"]["sales"] == 0
    assert "two" in str(data["errors"]) and "private" not in str(data)


def test_cancelled_await_is_not_swallowed(monkeypatch):
    async def cancelled(*args):
        raise asyncio.CancelledError()
    monkeypatch.setattr(asyncio, "to_thread", cancelled)
    with pytest.raises(asyncio.CancelledError):
        call("memory_search", query="sample")


@pytest.mark.parametrize("payload,error", [
    ({"ok": False, "message": "api_key=private", "details": "x" * 60000}, True),
    ({"code": "ERR", "message": "api_key=private"}, True),
    ({"code": 0, "results": []}, False),
])
@pytest.mark.parametrize("cache", [True, False])
@pytest.mark.parametrize("structured", [True, False])
def test_source_error_before_cache_and_clip(monkeypatch, payload, error, cache, structured):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from app.services.shared_layer import datasources
    from app.services import custom_source_mcp as mcp, warehouse
    writes = []
    events = []

    @asynccontextmanager
    async def session(cfg):
        yield {"cfg": {"url": "http://fixture.invalid"}}

    async def rpc(*args):
        assert not cache
        events.append("rpc")
        if structured:
            return {"structuredContent": payload}
        return {"content": [{"type": "text", "text": json.dumps(payload)}]}

    def lookup(tool, args):
        events.append("lookup")
        return SimpleNamespace(data=payload) if cache else None

    def remember(*args):
        events.append("remember")
        writes.append(args)

    wh = SimpleNamespace(lookup=lookup, remember=remember)
    monkeypatch.setattr(warehouse, "for_source", lambda *_: wh)
    monkeypatch.setattr(mcp, "session", session)
    monkeypatch.setattr(mcp, "_rpc", rpc)
    cfg = {"capabilities": {"home_asin_pulse": {"tool": "probe"}}}
    monkeypatch.setattr(datasources, "_config", lambda _: cfg)
    failed, data = call("datasource_call", source="test", tool="probe")
    assert failed is error and "private" not in str(data)
    expected = ["lookup"] if cache else ["lookup", "rpc"]
    if not cache and not error:
        expected.append("remember")
        assert writes == [("probe", {}, payload)]
    assert events == expected
    assert len(writes) == int(not cache and not error)
    if error:
        assert data["error"] == "failed" and "probe" in data["detail"]
    else:
        assert data["results"] == []


@pytest.mark.parametrize("field,limit", [("name", 120), ("content", 8000), ("keywords", 300), ("description", 300)])
def test_no_silent_truncation(field, limit, monkeypatch):
    monkeypatch.setattr(ia, "memory_write", lambda _: pytest.fail("truncated write"))
    args = {"name": "test", "content": "text", field: "x" * (limit + 1)}
    failed, data = call("memory_save", **args)
    assert failed and data["error"] == "bad_arguments" and field in data["detail"]


@pytest.mark.parametrize("path", ["/v1/memory/write", "/v1/chat"])
@pytest.mark.parametrize("failure", [TimeoutError(), ConnectionResetError(), URLError(TimeoutError())])
def test_console_does_not_repeat_uncertain_post(monkeypatch, path, failure):
    from app.core.errors import ServiceError
    from app.services import agent_console
    import io
    calls = []
    def lost(req, **kw):
        calls.append(req.method)
        if len(calls) == 1:
            raise failure
        return io.BytesIO(b'{"ok":true}')
    monkeypatch.setattr(ia.urllib.request, "urlopen", lost)
    monkeypatch.setattr(ia, "ensure_available", lambda: {"available": True})
    with pytest.raises(ServiceError, match="核对"):
        agent_console._call(ia.request_json, "POST", path, {"message": "sample"})
    assert calls == ["POST"]
    calls.clear()
    assert agent_console._call(ia.request_json, "GET", "/v1/memory/get") == {"ok": True}
    assert calls == ["GET", "GET"]


@pytest.mark.parametrize("mode", ["cancelled", "error", "unknown", "partial", "success"])
@pytest.mark.asyncio
async def test_task_consumes_actual_final_receipt(monkeypatch, mode):
    from app.services.agent_backends import ivyea
    from app.services.agent_backends.protocol import AgentError, TaskRequest
    be = ivyea.IvyeaBackend()

    async def ready():
        return "http://127.0.0.1:9", {}

    async def stream(*args):
        yield "token", {"text": "报告"}
        yield "step", {"name": "mcp_call_tool", "id": "1", "status": "running"}
        yield "step", {"name": "mcp_call_tool", "id": "1", "status": "ok"}
        if mode == "cancelled":
            yield "cancelled", {}
        elif mode != "unknown":
            message = {"success": "[]", "error": "[工具返回错误] not found",
                       "partial": '[工具返回错误] {"state":"partial"}'}[mode]
            yield "final", {"text": "报告", "messages": [{"role": "tool", "content": message}]}

    monkeypatch.setattr(be, "_ready", ready)
    monkeypatch.setattr(ivyea, "_sse", stream)
    if mode == "success":
        assert (await be.run_task(TaskRequest("取数"))).text == "报告"
    else:
        with pytest.raises(AgentError) as caught:
            await be.run_task(TaskRequest("取数"))
        assert caught.value.kind == "unconfirmed"


@pytest.mark.parametrize("finished", [True, False])
def test_do_not_switch_after_tool(finished):
    from app.services.agent_backends import claude
    from app.services.agent_backends.protocol import AgentError
    from types import SimpleNamespace
    import json
    parser = claude._StreamJson()
    parser.feed(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Write", "id": "1"}]}}))
    if finished:
        parser.feed(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "1"}]}}))
    parser.feed(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}))
    parser.feed(json.dumps({"type": "result", "result": "quota", "is_error": True}))
    with pytest.raises(AgentError) as caught:
        parser.raise_if_failed(SimpleNamespace(stderr="", returncode=1))
    assert caught.value.kind == "unconfirmed"
