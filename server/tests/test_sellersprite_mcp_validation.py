"""协议内的无效参数不应产生计费请求。用内存字节流连发一次故障和一次成功。"""
import io
from http.client import BadStatusLine
import json
import sys
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from tools import sellersprite_mcp as mcp


def exchange(monkeypatch, name, args, responses, framing="ndjson"):
    wire = []
    calls = []
    for i, arg in enumerate(args, start=1):
        payload = {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                   "params": {"name": name, "arguments": arg}}
        b = json.dumps(payload, ensure_ascii=False).encode()
        wire.append(b + b"\n" if framing == "ndjson" else b"Content-Length: %d\r\n\r\n" % len(b) + b)
    dest = io.BytesIO()

    def fetch(req, timeout):
        assert req.get_header("Secret-key") == "synthetic-only"
        assert req.get_method() == "POST" and timeout == 30
        calls.append((req.full_url, json.loads(req.data)))
        reply = responses[len(calls) - 1]
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(json.dumps(reply).encode())

    with monkeypatch.context() as p:
        p.setattr(mcp, "_ndjson_mode", False)
        p.setenv("SELLERSPRITE_KEY", "synthetic-only")
        p.setattr(mcp.urllib.request, "urlopen", fetch)
        p.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"".join(wire))))
        p.setattr(sys, "stdout", SimpleNamespace(buffer=dest))
        mcp.main()
    frames = []
    dest.seek(0)
    for i in range(1, len(args) + 1):
        if framing == "ndjson":
            raw = dest.readline()
        else:
            length = int(dest.readline().split(b":")[1])
            assert dest.readline() == b"\r\n"
            raw = dest.read(length)
        reply = json.loads(raw)
        assert reply["id"] == i
        result = reply["result"]
        frames.append((result["isError"], json.loads(result["content"][0]["text"])))
    assert not dest.read()
    return calls, frames


@pytest.mark.parametrize(("name", "bad"), [
    ("keyword_traffic", {"keyword": "  "}),
    ("keyword_traffic", {"keyword": ["灯"]}),
    ("keyword_traffic", {"keyword": "灯", "month": "2026-13"}),
    ("asin_keywords", {"asin": "B0QA000001", "size": 51}),
    ("asin_keywords", {"asin": ""}),
    ("asin_keywords", {"asin": "B0QA000001", "page": False}),
    ("keyword_research", {"keyword": "灯", "page": 0}),
    ("keyword_research", {"keyword": "灯", "size": "20"}),
    ("keyword_research", {"keyword": "灯", "marketplace": ""}),
    ("competitor_keywords", {"asins": []}),
    ("competitor_keywords", {"asins": ["B0QA000001"] * 11}),
    ("competitor_keywords", {"asins": ["B0QA000001", None]}),
    ("competitor_keywords", {"asins": "B0QA000001"}),
    ("competitor_keywords", None),
])
def test_invalid_argument_never_reaches_transport(monkeypatch, name, bad):
    calls, result = exchange(monkeypatch, name, [bad], [{"items": []}])
    assert not calls
    assert result[0][0] and result[0][1]["error"].strip()


@pytest.mark.parametrize(("name", "path", "args", "defaults"), [
    ("keyword_traffic", "/traffic/keyword", {"keyword": "灯", "month": "2026-11"}, {"marketplace": "US"}),
    ("asin_keywords", "/product/keyword", {"asin": "B0QA000001", "page": 2, "size": 50}, {"marketplace": "US"}),
    ("keyword_research", "/keyword/research", {"keyword": "灯", "marketplace": "DE"}, {"page": 1, "size": 20}),
    ("competitor_keywords", "/product/keywords/competitor", {"asins": ["B0QA000001"]}, {"marketplace": "US"}),
])
@pytest.mark.parametrize("framing", ["ndjson", "length"])
def test_isolated_failure_then_independent_valid_request(monkeypatch, name, path, args, defaults, framing):
    error = HTTPError("https://qa.invalid", 429, "slow", {}, io.BytesIO(b"rate"))
    rows = {"items": [{"index": 21, "amount": 0, "currency": "EUR"}]}
    calls, result = exchange(monkeypatch, name, [args, args, args], [error, rows, []], framing)
    assert calls == [("https://api.sellersprite.com/v1" + path, {**args, **defaults})] * 3
    assert result[0][0] and "429" in result[0][1]["error"]
    assert result[1:] == [(False, rows), (False, [])]


@pytest.mark.parametrize("framing", ["ndjson", "length"])
@pytest.mark.parametrize("reason", ["empty_reply", "bad_params"])
def test_bad_mcp_message_does_not_break_next_call(monkeypatch,framing,reason):

    good={"name":"keyword_traffic","arguments":{"keyword":"lamp","marketplace":"US"}}
    payloads=[good if reason=="empty_reply" else None,good]
    messages=[]
    for n,args in enumerate(payloads):
        query=json.dumps({"jsonrpc":"2.0","id":n+20,"method":"tools/call","params":args}).encode()
        messages.append(query+b"\n" if framing=="ndjson" else b"Content-Length: %d\r\n\r\n"%len(query)+query)
    transport=io.BytesIO()
    calls=[]
    success={"items":[{"query":"lamp","sales":12,"unit":"USD"}]}

    def respond(req,timeout):
        calls.append(json.loads(req.data))
        if reason=="empty_reply" and len(calls)==1:
            return io.BytesIO(b"null")
        return io.BytesIO(json.dumps(success).encode())

    with monkeypatch.context() as mp:
        mp.setenv("SELLERSPRITE_KEY","synthetic-only")
        mp.setattr(mcp.urllib.request,"urlopen",respond)
        mp.setattr(mcp,"_ndjson_mode",False)
        mp.setattr(sys,"stdin",SimpleNamespace(buffer=io.BytesIO(b"".join(messages))))
        mp.setattr(sys,"stdout",SimpleNamespace(buffer=transport))
        mcp.main()
    assert calls==[good["arguments"]]*(2 if reason=="empty_reply" else 1)
    transport.seek(0)
    replies=[]
    for n in (20,21):
        if framing=="length":
            size=int(transport.readline().split(b":")[1])
            assert transport.readline()==b"\r\n"
            frame=transport.read(size)
        else:
            frame=transport.readline()
        reply=json.loads(frame)
        assert reply["id"]==n
        replies.append(reply)
    assert not transport.read()
    assert replies[0].get("error") or replies[0].get("result",{}).get("isError")
    assert replies[1]["result"]["isError"] is False
    assert json.loads(replies[1]["result"]["content"][0]["text"])==success


@pytest.mark.parametrize("framing", ["ndjson", "length"])
@pytest.mark.parametrize("code", ["ERROR_UNAUTHORIZED", "ERROR_QUOTA_EXCEEDED"])
def test_http_200_vendor_denial_is_an_error_and_session_recovers(monkeypatch, framing, code):
    args = {"keyword": "bottle", "marketplace": "US"}
    denied = {"code": code, "message": "private upstream message"}
    empty = {"code": "OK", "data": []}
    calls, results = exchange(monkeypatch, "keyword_traffic", [args, args], [denied, empty], framing)
    assert len(calls) == 2
    failed, feedback = results[0]
    assert failed and code in feedback["error"]
    assert "private upstream message" not in str(feedback)
    assert results[1] == (False, empty)


@pytest.mark.parametrize("framing", ["ndjson", "length"])
@pytest.mark.parametrize("kind", ["http", "status", "network", "business", "error", "flag"])
def test_vendor_failure_never_echoes_private_reason(monkeypatch, framing, kind):
    marker = "private-synthetic-marker"
    denied = {
        "http": HTTPError("https://qa.invalid", 429, marker, {}, io.BytesIO(marker.encode())),
        "status": BadStatusLine(marker),
        "network": OSError(marker),
        "business": {"code": "ERROR_OTHER", "message": marker},
        "error": {"error": marker},
        "flag": {"success": False, "data": [], "message": marker},
    }[kind]
    args = {"keyword": "bottle"}
    empty = {"code": "OK", "error": None, "data": []}
    calls, results = exchange(monkeypatch, "keyword_traffic", [args, args], [denied, empty], framing)
    assert len(calls) == 2
    assert results[0][0] and results[0][1]["error"]
    assert marker not in str(results[0])
    assert results[1] == (False, empty)
