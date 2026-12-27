"""AT-B01 复合工具发给模型的参数和执行器应共用契约。"""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from ivyea_agent import ops_bridge

from app.core import audit
from app.services import assistant_media, ivyea_ops_tools as ops, market_research, playbook_report

REPORTS = ("market_collect_data", "market_generate_report", "playbook_generate_report")
REQUIRED = {
    **dict.fromkeys(REPORTS, "query"),
    "image_generate": "prompt",
    "image_status": "task_id",
    "show_image": "path",
}


@pytest.fixture(autouse=True)
def _audit_db():
    audit.init_db()


@pytest.mark.parametrize("name", REQUIRED)
def test_discovery_and_approval(name):
    owner = {"id": "admin", "role": "admin"}
    tools = ops.list_tools(query=name, principal=owner)["tools"]
    entry = next(row for row in tools if row["name"] == name)
    schema = entry["parameters"]
    key = REQUIRED[name]
    assert schema["required"] == [key]
    assert schema["properties"][key]["type"] == "string"
    assert schema["properties"][key]["pattern"] == r"\S"
    assert key + "*:string" in ops_bridge.render_tools({"ok": True, "tools": [entry]})
    assert ops_bridge.render_params(schema).count("*:") == 1
    assert entry["risk"] == ("R0" if name in ("image_status", "show_image") else "R1")
    for mode in ("none", "auto", "remote", "user", "scheduled"):
        ctx = ops.BridgeContext(owner, mode, jti="test")
        assert ops.prepare_call(name, {key: "x"}, ctx)["decision"] == "allow"


async def _reject_before_dispatch(monkeypatch, name, args, key):
    handler = Mock(return_value={"unexpected": True})
    monkeypatch.setitem(ops._TOOL_BY_NAME, name, replace(ops._TOOL_BY_NAME[name], handler=handler))
    reply = await ops.call_tool(name, args)
    handler.assert_not_called()
    assert not reply["ok"] and reply["error"] == "bad_arguments" and reply["status_code"] == 422
    assert key in reply["detail"] and "SECRET-VALUE" not in reply["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", REQUIRED)
@pytest.mark.parametrize("invalid", [None, "", "\t \n\u3000", 123, True, [], {"raw": "SECRET-VALUE"}])
async def test_required_fields_rejected_before_dispatch(monkeypatch, name, invalid):
    key = REQUIRED[name]
    await _reject_before_dispatch(monkeypatch, name, {key: invalid}, key)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", REQUIRED)
async def test_missing_field_no_dispatch(monkeypatch, name):
    await _reject_before_dispatch(monkeypatch, name, {}, REQUIRED[name])


@pytest.mark.asyncio
@pytest.mark.parametrize("name", REPORTS)
@pytest.mark.parametrize("args,key", [
    ({"mode": "bad"}, "mode"),
    ({"mode": "asin"}, "query"),
    ({"marketplace": "  "}, "marketplace"),
    ({"data_source": "  "}, "data_source"),
])
async def test_report_dependencies(monkeypatch, name, args, key):
    await _reject_before_dispatch(monkeypatch, name, {"query": "yoga mat", **args}, key)


@pytest.mark.asyncio
@pytest.mark.parametrize("key,value", [
    ("n", False), ("n", 0), ("n", 5), ("n", 1.25), ("size", []), ("size", " "),
    ("image_urls", "ivyea-ref://abc"), ("image_urls", [" "]), ("image_urls", [3]),
    ("image_urls", ["ivyea-ref://abc"] * 5),
])
async def test_image_options(monkeypatch, key, value):
    await _reject_before_dispatch(monkeypatch, "image_generate", {"prompt": "白底", key: value}, key)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["image_generate", "image_status", "show_image"])
async def test_tools_permission_precedes_argument_feedback(monkeypatch, name):
    handler = Mock()
    monkeypatch.setitem(ops._TOOL_BY_NAME, name, replace(ops._TOOL_BY_NAME[name], handler=handler))
    principal = {"role": "user", "permissions": []}
    assert name not in {row["name"] for row in ops.list_tools(principal=principal)["tools"]}
    for args in ({}, {REQUIRED[name]: "x"}):
        assert (await ops.call_tool(name, args, principal))["error"] == "permission_denied"
    handler.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", REPORTS)
async def test_reports_forward_input_and_defaults(name, monkeypatch):
    calls = []

    async def generate(mode, query, site, *rest):
        calls.append((mode, query, site, *rest))
        return {"mode": mode, "query": query, "marketplace": site, "provider": "local",
                "data_source": rest[-1], "data_source_label": "local", "elapsed_s": 1,
                "id": "record", "report": "local report"}

    class Pipeline:
        def __init__(self, source):
            self.source = source

        async def keyword_pipeline(self, query, site, progress):
            calls.append(("keyword", query, site, self.source))
            return {"count": 3}, []

        async def asin_pipeline(self, query, site, progress):
            calls.append(("asin", query, site, self.source))
            return {"count": 1}, []

    monkeypatch.setattr(market_research, "pipeline_for", Pipeline)
    monkeypatch.setattr(market_research, "generate_report", generate)
    monkeypatch.setattr(playbook_report, "generate_report", generate)
    args = {"query": " B0QA000001 ", "mode": "ASIN", "marketplace": "de", "data_source": "web:sellersprite"}
    is_playbook = name == "playbook_generate_report"
    if is_playbook:
        args.update(price="19.50", cost="0")
    first = await ops.call_tool(name, {"query": "  yoga mat  "})
    second = await ops.call_tool(name, args)
    assert first["ok"] and second["ok"]
    assert calls == [
        ("keyword", "yoga mat", "US", *(("", "") if is_playbook else ()), "sorftime"),
        ("asin", "B0QA000001", "DE", *(("19.50", "0") if is_playbook else ()), "web:sellersprite"),
    ]
    assert second["result"]["query"] == "B0QA000001"
    if name == "market_collect_data":
        assert second["result"]["data"] == {"count": 1}
    else:
        assert second["result"]["report"] == "local report"


@pytest.mark.asyncio
async def test_image_receipt_poll_and_readback(monkeypatch, tmp_path):
    submitted = []

    async def submit(prompt, **args):
        submitted.append((prompt, args))
        return {"task_id": "draw_0123456789abcdef"}

    async def poll(task_id):
        assert task_id == "draw_0123456789abcdef"
        return {"status": "completed", "images": ["/test.png"], "progress": 100, "error": None}

    monkeypatch.setattr(assistant_media, "submit_image", submit)
    monkeypatch.setattr(assistant_media, "image_status", poll)
    monkeypatch.setattr(assistant_media, "_SHOTS_DIR", tmp_path / "shots")
    monkeypatch.setattr(ops, "_show_image_roots", lambda: [tmp_path])
    receipt = await ops.call_tool("image_generate", {"prompt": "  白底 "})
    assert submitted == [("白底", {"n": 1, "size": "1024x1024", "image_urls": None})]
    result = await ops.call_tool("image_status", {"task_id": receipt["result"]["task_id"]})
    assert result["ok"] and result["result"]["images"] == ["/test.png"]
    from PIL import Image
    path = tmp_path / "test.png"
    Image.new("RGB", (10, 10), "white").save(path)
    shown = await ops.call_tool("show_image", {"path": str(path), "caption": "白底"})
    assert shown["ok"] and shown["result"]["caption"] == "白底"
    saved, mime = assistant_media.session_image(shown["result"]["url"].rsplit("/", 1)[-1])
    assert mime == "image/png" and saved.read_bytes() == path.read_bytes()
    monkeypatch.setattr(ops, "_show_image_roots", lambda: [tmp_path / "shots"])
    assert not (await ops.call_tool("show_image", {"path": str(path)}))["ok"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", REPORTS)
async def test_asin_case_expansion_never_changes_identity(monkeypatch, name):
    await _reject_before_dispatch(monkeypatch, name, {"mode": "asin", "query": "ß12345678"}, "query")


@pytest.mark.asyncio
async def test_json_integer_serialized_as_float(monkeypatch):
    received = []

    async def submit(prompt, **args):
        received.append(args["n"])
        return {"task_id": "draw_0123456789abcdef"}

    monkeypatch.setattr(assistant_media, "submit_image", submit)
    await ops.call_tool("image_generate", {"prompt": "白底", "n": 2.0})
    assert received == [2] and type(received[0]) is int
