"""IvyeaOps local tool contract verification. See ../AGENT_TOOL_REPORT.md."""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def prepare(tmp):
    for sub in ["server/app", "server/tools", "skills"]:
        shutil.copytree(ROOT / sub, tmp / sub, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env"))
    import socket

    x, y = socket.socketpair()
    with x, y:
        x.send(b"qa")
        assert y.recv(2) == b"qa"
    os.chdir(tmp)
    sys.path.insert(0, str(tmp / "server"))
    sys.dont_write_bytecode = True
    os.environ.clear()
    os.environ.update(
        HOME=str(tmp),
        LANG="C.UTF-8",
        PATH=os.defpath,
        PYTHONDONTWRITEBYTECODE="1",
        IVYEA_HOME=str(tmp / "agent"),
        IVYEA_OPS_DATA_DIR=str(tmp / "ops"),
        IVYEA_OPS_LOG_FILE="0",
        HERMES_HOME=str(tmp / "hermes"),
        IVYEA_OPS_SKIP_STARTUP_TASKS="1",
        IVYEA_AGENT_AUTO_START="0",
        IVYEA_AGENT_URL="http://127.0.0.1:9",
        OPENBLAS_NUM_THREADS="1",
        IVYEA_OPS_BUNDLED_SKILLS=str(tmp / "skills"),
    )
    logging.disable(logging.CRITICAL)

    def isolate(event, args):
        if event in (
            "socket.connect",
            "socket.getaddrinfo",
            "socket.sendto",
            "os.system",
            "os.exec",
            "os.posix_spawn",
            "subprocess.Popen",
        ):
            if event == "subprocess.Popen" and args[1] == [
                sys.executable,
                "-B",
                str(tmp / "server/tools/sellersprite_mcp.py"),
            ]:
                return
            if event == "subprocess.Popen" and "ivyea_agent.rule_engine" in sys.modules:
                analyzer = str(sys.modules["ivyea_agent.rule_engine"].ANALYZE)
                expected = [
                    sys.executable,
                    analyzer,
                    str(tmp / "work/fixture.csv"),
                    "--output-dir",
                    str(tmp / "work/ivyea_patrol_out"),
                    "--site",
                    "US",
                    "--asin",
                    "B0PUBLIC01",
                ]
                if args[1] == expected:
                    return
            raise PermissionError("QA isolated")

    sys.addaudithook(isolate)
    import dotenv

    dotenv.load_dotenv = lambda *a, **k: False


admin = {"id": "admin", "role": "admin", "email": "admin", "permissions": []}
cases, details = [], {}
ASIN = "B0QA000001"
SKILL = "amazon/amazon-asin-cosmo-rufus-audit"


def record(group, name, expected, actual, dependency, status="PARTIAL", kind="tool", **raw):
    key = "AT-" + group + "-" + name.replace("/", ".")
    assert key not in details
    cases.append(
        {
            "id": key,
            "kind": kind,
            "entry": group + "/" + name,
            "status": status,
            "expected": expected,
            "actual": actual,
            "dependency": dependency,
            "evidence": "tools/results.json#" + key,
        }
    )
    details[key] = {"actual": actual, "status": status, **raw}


def verify(name, ok, expected, actual, dep="临时库及工具桥"):
    record("FLOW", name, expected, actual, dep, "PASS" if ok else "FAIL", "flow")


def schema_ok(row):
    from jsonschema import Draft202012Validator

    schema = row.get("parameters") or row.get("inputSchema")
    Draft202012Validator.check_schema(schema)
    assert row.get("name") and row.get("description"), row
    assert schema["type"] == "object" and set(schema.get("required", [])) <= set(schema.get("properties", {})), row
    assert '"$ref"' not in json.dumps(schema)
    return {"required": schema.get("required", []), "params": list(schema.get("properties", {}))}


def outcome(data):
    if not data.get("ok"):
        return str(data.get("error")) + " " + str(data.get("status_code", ""))
    obj = data["result"]
    if isinstance(obj, list):
        return f"列表 {len(obj)} 项"
    if isinstance(obj, dict):
        return "对象字段 " + ",".join(str(k) for k in list(obj)[:6])
    return type(obj).__name__


async def workbench():
    from app.services import ivyea_ops_tools as ops
    from app.services.capabilities import registry, table, invoke

    caps = registry.capabilities()
    catalog = {row["name"]: row for row in ops.list_tools(principal=admin)["tools"]}
    modes = {"none": "AADDD", "auto": "AAAYD", "remote": "AAYYD", "scheduled": "AADDD", "user": "AAADD"}
    aliases = {tool.name: ops._public_tool(tool) for tool in ops.TOOLS}
    rows = {name: c.public() for name, c in caps.items()}
    assert set(rows).isdisjoint(aliases) and len(rows) == len([n for n in table.NOTES.values() if n.risk != "X"])
    rows.update(aliases)
    assert set(catalog) <= set(rows)
    for name, row in rows.items():
        schema = schema_ok(row)
        risk = row["risk"]
        cap = caps.get(name)
        data = {}
        req = cap.method + " " + cap.path if cap else "ivyea_ops_tools.py"
        visible = risk != "R4" and (
            (cap and cap.legacy not in ops._KEEP_LISTED) or (not cap and name in ops._KEEP_LISTED)
        )
        assert bool(visible) == (name in catalog), name
        if visible:
            assert catalog[name]["parameters"] == row["parameters"]
            assert any(t["name"] == name for t in ops.list_tools(query=name, principal=admin)["tools"]), name
        for mode, codes in modes.items():
            ctx = ops.BridgeContext(principal=admin, mode=mode, jti="qa")
            prep = ops.prepare_call(name, {}, ctx)
            actual = (
                "A"
                if prep.get("decision") == "allow"
                else "Y"
                if prep.get("decision") == "ask"
                else "D"
                if prep.get("error") == "not_allowed"
                else "?"
            )
            assert actual == codes[int(risk[1:])], (name, mode, actual)
        if cap:
            try:
                invoke.build_request(cap, {"__qa_unrecognized": 1})
            except invoke.InvokeError as err:
                assert err.code == "bad_arguments"
            else:
                raise AssertionError(name)
        if risk in ("R2", "R3", "R4"):
            data = await ops.call_tool(name, {}, ctx=ops.BridgeContext(principal=admin, mode="remote", jti="qa"))
            assert data["error"] == ("not_allowed" if risk == "R4" else "approval_required"), name
        elif cap and (risk == "R1" or name.startswith("monitor.") or name in ("settings.autodetect",)):
            # Exercise validation through call_tool, without triggering collectors, model jobs or host monitors.
            data = await ops.call_tool(name, {"__qa_unrecognized": 1}, principal=admin)
            assert data.get("error") == "bad_arguments", name
        elif not cap and (risk == "R1" or name.startswith("monitor_")):
            data = await ops.call_tool(name, {}, ctx=ops.BridgeContext(principal=admin, mode="invalid", jti="qa"))
            assert data.get("error") == "not_allowed"
        else:
            data = await asyncio.wait_for(ops.call_tool(name, {}, principal=admin), timeout=20)
        record(
            "OPS",
            name,
            row["title"] + "。目录、参数及五档审批符合登记",
            ("可发现" if visible else "未公开") + f" {risk}。五档判定一致。调用返回 " + outcome(data),
            req,
            "PASS" if risk == "R4" else "PARTIAL",
            risk=risk,
            visible=bool(visible),
            **schema,
        )
    print(
        "OPS",
        len(rows),
        len(catalog),
        collections.Counter(d["risk"] for d in details.values() if "risk" in d),
        flush=True,
    )
    ctx = ops.BridgeContext(principal=admin, mode="auto", jti="qa2")

    async def call(name, **args):
        return await ops.call_tool(name, args, ctx=ctx)

    from jsonschema import Draft202012Validator

    for name, key in [
        ("market_collect_data", "query"),
        ("market_generate_report", "query"),
        ("playbook_generate_report", "query"),
        ("image_generate", "prompt"),
        ("image_status", "task_id"),
        ("show_image", "path"),
    ]:
        accepts_empty = Draft202012Validator(catalog[name]["parameters"]).is_valid({})
        response = await call(name)
        detail = response.get("detail", "")
        verify(
            "schema-" + name,
            not accepts_empty and not response["ok"] and key in str(detail),
            f"{key} 为必填，空对象应被 Schema 和执行器同时拒绝",
            f"Schema 接受空对象 {accepts_empty}，实际 {response.get('error')}，{str(detail)[:60]}",
        )
    for name in ("home.add_watch", "home_add_watch"):
        res = await call(name, asin=ASIN, marketplace="US", kind="competitor", label="Synthetic QA")
        assert res["ok"], outcome(res)
    watch = (await call("home.watch"))["result"]
    verify(
        "watch",
        len(watch) == 1 and watch[0]["asin"] == ASIN and watch[0]["label"] == "Synthetic QA",
        "新旧工具添加同一监控目标，清单一行且保留标签",
        f"清单 {len(watch)} 行，ASIN 匹配 {watch[0]['asin'] == ASIN}",
    )
    for name in ("listing.create_project", "listing_create_project"):
        valid = await call(name, asin=ASIN, marketplace="DE")
        pid = valid["result"]["id"]
        get = (await call("listing.project", project_id=pid))["result"]
        verify(
            name,
            get["asin"] == ASIN and get["marketplace"] == "DE",
            "新建后详情为原 ASIN 和 DE",
            f"读取 ASIN 匹配 {get['asin'] == ASIN}，站点 {get['marketplace']}",
        )
    for name, args in (
        ("listing_create_project", {}),
        ("listing.create_project", {"asin": ""}),
        ("listing.create_project", {"asin": "!"}),
    ):
        before = len((await call("listing.projects"))["result"])
        res = await call(name, **args)
        after = len((await call("listing.projects"))["result"])
        invalid = [row for row in (await call("listing.projects"))["result"] if row["asin"] in ("", "!")]
        verify(
            name + "-" + ("punctuation" if args.get("asin") else "blank"),
            not res["ok"] and before == after,
            "缺少或非法 ASIN 时拒绝写入",
            outcome(res) + f"。清单行数 {before} → {after}，累计异常行 {len(invalid)}",
        )


def memory_contract(rpc):
    import io
    from types import SimpleNamespace
    from unittest.mock import patch
    from ivyea_agent import service

    # Feed HTTP bytes through the product request handler, with an in-memory socket.
    def relay(req, **kwargs):
        assert req.selector.startswith(("/v1/memory/", "/v1/knowledge/"))
        data = req.data or b""
        request = f"{req.get_method()} {req.selector} HTTP/1.0\r\nContent-Length: {len(data)}\r\n"
        stream = io.BytesIO(request.encode("ascii") + b"Content-Type: application/json\r\n\r\n" + data)
        response = io.BytesIO()
        fixture = SimpleNamespace(makefile=lambda *a: stream, sendall=response.write)
        service._Handler(fixture, ("127.0.0.1", 1), SimpleNamespace())
        head, _, body = response.getvalue().partition(b"\r\n\r\n")
        assert b" 200 " in head
        return io.BytesIO(body)

    with patch("urllib.request.urlopen", side_effect=relay):

        def request(tool, **args):
            result = rpc("tools/call", name="ivyea_" + tool, arguments=args)
            text = result["content"][0]["text"]
            return result["isError"], json.loads(text)

        name = "qa-audit-memory"
        write = request("memory_save", name=name, content="Sample 8181")
        found = request("memory_search", query=name)
        read = request("memory_get", name=name)
        verify(
            "memory",
            write[1]["ok"] and name in str(found[1]["results"]) and "Sample 8181" in read[1]["entry"]["body"],
            "MCP 写记忆后搜索和全文回读一致",
            f"写入 {write[1]['ok']}，匹配 {name in str(found[1])}，回读 {'Sample 8181' in str(read[1])}",
            "Ops MCP、内存 HTTP、IvyeaAgent 文件",
        )
        missing = request("memory_get", name="absent-qa")
        verify(
            "memory-not-found",
            missing[0] and not missing[1].get("ok", True),
            "Agent 返回记忆不存在时 MCP 也应返回 isError=true",
            f"内部 ok={missing[1].get('ok')}，error={missing[1].get('error')}，MCP isError={missing[0]}",
            "Ops MCP、内存 HTTP、IvyeaAgent 文件",
        )
        search = request("knowledge_search", query="广告", limit=3)
        card = search[1]["results"][0]
        detail = request("knowledge_card", card_id=card["id"])
        verify(
            "card",
            detail[1]["card"]["id"] == card["id"] and bool(detail[1]["card"]["body"]),
            "知识检索结果经 ID 回读原始正文",
            f"检索命中 {len(search[1]['results'])}，正文 {len(detail[1]['card']['body'])} 字",
            "Ops MCP、内存 HTTP、IvyeaAgent 知识卡",
        )


def shared_mcp(client):
    from app.services import mcp_tokens, skill_tools
    from app.services.shared_layer import tools
    from jsonschema import validate

    token = mcp_tokens.issue("QA", scopes=["read", "write"])

    def rpc(method, **params):
        response = client.post(
            "/api/mcp",
            json={"id": 7, "jsonrpc": "2.0", "method": method, "params": params},
            headers={"Authorization": "Bearer " + token["token"]},
        )
        assert response.status_code == 200, (response.status_code, method)
        assert response.json()["id"] == 7
        return response.json()["result"]

    assert rpc("initialize")["serverInfo"]["name"] == "ivyea-ops"
    rows = rpc("tools/list")["tools"]
    assert {r["name"] for r in rows} == set(tools.TOOLS)
    for row in rows:
        name = row["name"]
        sch = schema_ok(row)
        params = {
            "query": "广告",
            "name": SKILL if name.startswith("ivyea_skill") else "QA",
            "path": "references/mcp-setup.md",
            "card_id": "qa",
            "job_id": "qa",
            "content": "QA",
            "source": "sorftime",
            "tool": "keyword_detail",
            "keyword": "fixture",
            "category": "domain",
        }
        args = {k: params[k] for k in sch["required"]}
        validate(args, row["inputSchema"])
        res = rpc("tools/call", name=name, arguments=args)
        text = res["content"][0]["text"]
        assert text.strip()
        assert not res["isError"] if name.startswith("ivyea_skill") else True
        record(
            "MCP",
            name,
            "令牌可发现、遵守参数契约、返回可解析文本",
            f"HTTP JSON-RPC isError={res['isError']}，{len(text)} 字符",
            "Ops /api/mcp，无生产密钥或 Agent HTTP 服务",
            **sch,
        )
    ui = {item.name for item in skill_tools.list_tools().tools}
    shared = {
        s["name"] for s in json.loads(rpc("tools/call", name="ivyea_skills_list")["content"][0]["text"])["skills"]
    }
    bundled = {str(p.parent.relative_to(ROOT / "skills")) for p in (ROOT / "skills").rglob("SKILL.md")}
    assert ui == shared == bundled
    for name in sorted(bundled):
        result = rpc("tools/call", name="ivyea_skill_read", arguments={"name": name})
        doc = json.loads(result["content"][0]["text"])
        assert doc["body"].strip() and doc["name"] == name
        record(
            "SKILL",
            name,
            "播种后可在面板和 MCP 找到并读取正文",
            f"面板与 MCP 一致，正文 {len(doc['body'])} 字，附带 {len(doc['files'])} 个文本文件",
            "Ops 临时技能库",
            kind="skill",
        )
    memory_contract(rpc)
    verify(
        "mcp-revoke",
        mcp_tokens.revoke(token["id"]) and not mcp_tokens.verify(token["token"]),
        "撤销后拒绝访问",
        "校验撤销状态",
        "Ops MCP 临时令牌",
    )


def seller_stdio(tmp):
    cmd = [sys.executable, "-B", str(tmp / "server/tools/sellersprite_mcp.py")]

    def exchange(reqs):
        raw = "".join(json.dumps({"jsonrpc": "2.0", "id": i + 1, **req}) + "\n" for i, req in enumerate(reqs))
        p = subprocess.run(cmd, input=raw, text=True, capture_output=True, timeout=12, check=True)
        rows = [json.loads(line) for line in p.stdout.splitlines()]
        assert [r["id"] for r in rows] == list(range(1, len(reqs) + 1))
        return [r["result"] for r in rows]

    tools = exchange([{"method": "tools/list"}])[0]["tools"]
    requests = []
    for row in tools:
        keys = schema_ok(row)["required"]
        args = {k: {"keyword": "qa", "asin": ASIN, "asins": [ASIN, "B0QA000002"]}[k] for k in keys}
        requests.append({"method": "tools/call", "params": {"name": row["name"], "arguments": args}})
    for row, res in zip(tools, exchange(requests)):
        err = json.loads(res["content"][0]["text"])["error"]
        assert res["isError"] and "未设置" in err
        record(
            "SELLER",
            row["name"],
            "NDJSON 多帧连续请求，缺 Key 明确报错",
            "收到 isError=true 及未设置提示，真实响应未验证",
            "卖家精灵 stdio，未配置密钥",
            **schema_ok(row),
        )


def desk_mcp(tmp):
    from ivyea_agent.desk import gate, mcp
    from ivyea_agent.desk.protocol import Element, Window
    from ivyea_agent.desk.scripts import Library

    class Driver:
        name = "fixture"

        def available(self):
            return True, ""

        def locked(self):
            return False

        def interrupted(self):
            return False

        def windows(self):
            return [Window("71", "领星", "chrome.exe", "https://erp.lingxing.com/ads")]

        def tree(self, window, region="", max_nodes=400):
            return Element("root", "doc", "QA", children=[Element("q", "button", "查询")])

        def read(self, window, ref):
            return Element("q", "button", "查询")

    driver = Driver()
    server = mcp.Server(driver, gate.Config(), driver, Library(tmp / "library"))

    def rpc(method, **params):
        return server.handle({"method": method, "id": 1, "params": params})["result"]

    for row in rpc("tools/list")["tools"]:
        name = row["name"]
        sch = schema_ok(row)
        if "snapshot" in sch["required"]:
            obs = rpc("tools/call", name="desk_read", arguments={"app": "lingxing"})
            snap = json.loads(obs["content"][0]["text"])["snapshot"]
        else:
            snap = ""
        args = {
            "app": "lingxing",
            "goal": "未登记",
            "snapshot": snap,
            "line": "click 2",
            "region": "QA",
            "text": "查询",
        }
        res = rpc("tools/call", name=name, arguments={k: args[k] for k in sch["required"]})
        msg = res["content"][0]["text"]
        if name == "desk_check":
            assert json.loads(msg)["found"]
        if name in ("desk_read", "desk_find"):
            assert "查询" in msg
        if name in ("desk_replay", "desk_ocr"):
            assert res["isError"]
        record(
            "DESK",
            name,
            "受控窗口读写演练，OCR 未授权及未登记剧本拒绝",
            "isError=" + str(res["isError"]) + "，" + (msg[:35] if res["isError"] else "演练响应"),
            "模拟窗口，真实桌面 MCP，dry",
            **sch,
        )


def agent_mcp(work):
    import io
    from ivyea_agent import mcp_server
    from jsonschema import validate

    def rpc(method, **params):
        out = io.StringIO()
        stream = io.StringIO(json.dumps({"id": 9, "jsonrpc": "2.0", "method": method, "params": params}) + "\n")
        mcp_server.serve_stdio(stream, out)
        return json.loads(out.getvalue())["result"]

    rows = rpc("tools/list")["tools"]
    assert len(rows) == len(mcp_server.TOOL_DEFS)
    for row in rows:
        name = row["name"]
        schema = schema_ok(row)
        params = {
            "query": "广告",
            "id": "absent",
            "goal": "check QA",
            "output": "AssertionError: qa",
            "root": str(work),
        }
        args = {k: v for k, v in params.items() if k in schema["params"]}
        validate(args, row["inputSchema"])
        res = rpc("tools/call", name=name, arguments=args)
        data = res["structuredContent"]
        if name == "ivyea_knowledge_search":
            verify(
                "knowledge-search",
                bool(data.get("results")),
                "内置广告知识检索非空",
                f"命中 {len(data.get('results', []))} 条",
                "Agent MCP",
            )
        record(
            "AMCP",
            name,
            "stdio 请求可用，符合 Schema，返回结构化 JSON",
            f"isError={res.get('isError', False)}，字段 " + ",".join(list(data)[:5]),
            "IvyeaAgent stdio，临时目录",
            **schema,
        )


def agent(client, work):
    import io
    import threading
    import urllib.parse
    from unittest import mock
    from ivyea_agent import agent_loop, agent_tools as at, rule_engine, skills, task_runner, tool_deferral
    from app.services import ivyea_ops_tools as ops
    from app.services.capabilities import results
    from jsonschema import validate

    class Provider:
        def __init__(self):
            self.barrier = threading.Barrier(2, timeout=15)
            self.step = 0

        def chat(self, messages, tools=None, **kw):
            self.barrier.wait()
            return {"content": "子结果 " + messages[-1]["content"], "tool_calls": []}

        def stream_chat(self, messages, tools=None, **kw):
            calls = []
            text = ""
            if self.step == 0:
                calls = [
                    {"id": "s1", "name": "dispatch_subagent", "arguments": {"task": "核对A"}},
                    {"id": "s2", "name": "dispatch_subagent", "arguments": {"task": "核对B"}},
                ]
            elif self.step == 1:
                calls = [{"id": "b1", "name": "ivyea_ops_list_tools", "arguments": {"query": "home.watch"}}]
            elif self.step == 2:
                calls = [
                    {"id": "b2", "name": "ivyea_ops_call_tool", "arguments": {"name": "home.watch", "arguments": {}}}
                ]
            else:
                rows = json.loads(messages[-1]["content"])["result"]
                text = "关注列表 " + ",".join(r["asin"] for r in rows)
            self.step += 1
            yield {"type": "final", "content": text, "tool_calls": calls, "usage": {}}

    def local(req, **kwargs):
        path = urllib.parse.urlsplit(req.full_url).path
        assert path.startswith("/api/ivyea-agent-bridge/")
        resp = client.post(path, content=req.data, headers=dict(req.header_items()))
        assert resp.status_code == 200, (path, resp.status_code)
        return io.BytesIO(resp.content)

    bridge = {
        "version": 2,
        "base_url": "https://qa.invalid/api/ivyea-agent-bridge",
        "token": ops.issue_bridge_token("none", admin),
    }
    provider = Provider()
    ctx = at.ToolContext(workspace=str(work), ops_bridge=bridge, provider=provider)
    ctx.perm.prompt_fn = lambda *args: "deny"
    ctx.live_tools = tool_deferral.initial(at.TOOL_SCHEMAS, "qa")
    ctx.task_id = task_runner.create("QA", ["验收", "交付"], workspace=str(work))["id"]
    rows = [{"index": i} for i in range(5000)]
    # A bare admin label has no current authorization proof. Keep that original
    # seed as an explicit negative control, not a fallback read path.
    unbound = results.save("admin", rows)
    headers = {"Authorization": "Bearer " + bridge["token"]}
    page_path = "/api/ivyea-agent-bridge/result"
    request = {"offset": 4999, "limit": 1}
    refused = client.post(page_path, headers=headers, json={**request, "result_id": unbound})
    assert refused.status_code == 200 and refused.json()["ok"] is False
    assert "4999" not in refused.text and results.load("admin", unbound) == rows
    # Exercise the producer used by _execute, followed by the original Agent
    # dispatch below. Verify the untruncated result independently of display text.
    principal = ops.bridge_context(bridge["token"]).principal
    preview, archive = results.shape(ops.result_owner(principal), rows)
    assert preview == rows[:len(preview)] and 0 < len(preview) < 5000
    rid = archive["result_id"]
    page = client.post(page_path, headers=headers, json={**request, "result_id": rid})
    assert page.status_code == 200 and page.json() == {
        "ok": True, "path": "", "rows": [{"index": 4999}], "total_rows": 5000, "offset": 4999, "next_offset": None
    }
    print("PASS scoped 5000-row archive and rejection of unbound archive", flush=True)
    ads = work / "fixture.csv"
    shutil.copyfile(rule_engine.SAMPLE_CSV, ads)
    config = {
        "run_patrol": {"source": str(ads), "asin": "B0PUBLIC01"},
        "run_account_diagnosis": {"source": str(ads)},
        "rollback": {"audit_id": "qa-absent"},
        "remember": {"text": "QA 记忆"},
        "knowledge_search": {"query": "广告"},
        "skill_search": {"query": "预算"},
        "run_listing_audit": {"title": "lamp", "search_terms": ["solar lamp"]},
        "run_review_audit": {"reviews": "broken", "rating": 2.0},
        "run_offer_audit": {"price": 16, "spend": 5, "sales": 20},
        "run_competitor_audit": {"own_terms": ["lamp"], "competitor_terms": ["solar lamp"]},
        "run_image_audit": {"paths": ["missing.png"]},
        "run_image_ocr": {"paths": []},
        "recall": {"query": "QA"},
        "memory_write": {"operation": "add", "name": "qa", "content": "QA fixture 912", "category": "project"},
        "memory_search": {"query": "fixture"},
        "memory_read": {"name": "qa", "category": "project"},
        "core_memory_view": {"block": "agents"},
        "core_memory_edit": {"block": "agents", "operation": "append", "content": "QA"},
        "show_image": {"path": "missing.png"},
        "ivyea_ops_list_tools": {"query": "home.watch"},
        "ivyea_ops_call_tool": {"name": "home.watch"},
        "ivyea_ops_read_result": {"result_id": rid, "offset": 4999, "limit": 1},
        "dispatch_subagent": {"check_id": "absent"},
        "ask_user_question": {
            "questions": [{"question": "选一个", "options": [{"label": "A", "recommended": True}, {"label": "B"}]}]
        },
        "read_file": {"path": "qa.py"},
        "write_file": {"path": "copy.py", "content": "17"},
        "edit_file": {"path": "qa.py", "old": "17", "new": "18"},
        "run_python": {"code": "print(17)"},
        "run_command": {"command": "echo 17"},
        "bash_output": {"bash_id": "absent"},
        "kill_bash": {"bash_id": "absent"},
        "web_fetch": {"url": "https://qa.invalid"},
        "web_search": {"query": "QA"},
        "web_images": {"query": "QA"},
        "grep": {"pattern": "qa_marker"},
        "glob": {"pattern": "*.py"},
        "code_search": {"query": "qa_marker"},
        "code_impact": {"target": "qa_marker"},
        "code_apply_patch": {"ops": []},
        "code_repair": {"test_output": "FAILED test.py:7"},
        "mcp_call_tool": {"server": "absent", "tool": "ivyea_health"},
        "mcp_read_resource": {"server": "absent", "uri": "qa://absent"},
        "mcp_get_prompt": {"server": "absent", "name": "qa"},
        "todo_write": {"todos": [{"content": "验收", "status": "in_progress"}]},
        "progress_update": {"kind": "start", "summary": "QA", "success_criteria": ["实际结果一致"]},
        "self_critique": {"draft": "QA"},
        "skill_view": {"skill_id": "amazon.budget_pacing"},
        "skill_write": {"action": "archive", "skill_id": "qa.missing"},
        "task_step": {"index": 1, "status": "completed"},
        "task_log": {"text": "verified-912"},
        "run_script": {"code": "print(17)"},
        "apply_agent_changes": {"agent_id": "absent"},
        "tool_search": {"query": "code_impact"},
    }
    funcs = [t["function"] for t in at.TOOL_SCHEMAS + [tool_deferral.SCHEMA]]
    assert len(funcs) == len(at._DISPATCH) and {r["name"] for r in funcs} == set(at._DISPATCH)
    with mock.patch("urllib.request.urlopen", side_effect=local):
        for row in funcs:
            name = row["name"]
            sch = schema_ok(row)
            args = config.get(name, {})
            validate(args, row["parameters"])
            res = at.dispatch_result(name, args, ctx)
            value = res.text
            if name in ("ivyea_ops_call_tool", "run_patrol", "task_resume"):
                print("Dispatched", name, flush=True)
            assert value.strip(), name
            record(
                "AGENT",
                name,
                "Schema 与派发器一致，合规入参实际派发并反馈",
                f"派发器 ok={res.ok}，反馈 {len(value)} 字符。" + ("执行失败" if not res.ok else "业务结果另核"),
                "IvyeaAgent 临时工作区，外部 I/O 禁用。见 probe.py 的 config",
                **sch,
            )
            if name == "run_account_diagnosis":
                verify(
                    "ad-diagnosis",
                    "wireless microphone replacement" in value and "33" in value,
                    "22 点击零单、花费 33 的词进入诊断",
                    f"零单词匹配 {'wireless microphone replacement' in value}，包含 33 {'33' in value}",
                    "Agent 内置 CSV",
                )
            if name == "ivyea_ops_read_result":
                verify(
                    "page",
                    res.ok and "4999" in value and "4998" not in value and json.loads(value) == page.json(),
                    "5000 行取最后一行，保留原始索引",
                    f"命中 4999 {'4999' in value}",
                )
        verify(
            "ad-patrol",
            bool(ctx.last_detail_csv and ctx.actions and not ctx.executed_writes),
            "巡检落明细并生成候选，拒绝后无写入",
            f"明细 {bool(ctx.last_detail_csv)}，候选 {len(ctx.actions)}，写入 {ctx.executed_writes}",
            "离线规则引擎",
        )
        task = task_runner.load(ctx.task_id)
        verify(
            "task",
            "verified-912" in str(task) and task["steps"][0]["status"] == "completed",
            "任务更新、日志追加后重读一致",
            f"第 1 步 {task['steps'][0]['status']}，日志标记 {'verified-912' in str(task)}",
            "Agent 临时任务",
        )
        for skill in skills.list_skills(include_user=False):
            res = at.dispatch_result("skill_view", {"skill_id": skill.id}, ctx)
            assert res.ok and skill.body.strip()[:30] in res.text, skill.id
            record(
                "ASKILL",
                skill.id,
                "内置技能可读且有原始正文",
                f"skill_view 返回 {len(res.text)} 字，正文开头匹配",
                "Agent 内置",
                kind="skill",
            )
        ctx = at.ToolContext(workspace=str(work), ops_bridge=bridge, provider=provider)
        messages = [{"role": "system", "content": "QA"}, {"role": "user", "content": "并行核对并取关注列表"}]
        out = agent_loop.run_turn_stream(
            provider, ctx, messages, max_steps=6, render=lambda s: None, narrate=lambda s: None
        )
        replies = [m for m in messages if m["role"] == "tool"]
        ok = (
            [m["tool_call_id"] for m in replies] == ["s1", "s2", "b1", "b2"]
            and "核对A" in replies[0]["content"]
            and "核对B" in replies[1]["content"]
            and "home.watch" in replies[2]["content"]
            and ASIN in replies[3]["content"]
            and ASIN in out["text"]
        )
        verify(
            "parallel",
            ok,
            "并行双子任务、串行发现及读取监控，回灌顺序和 ASIN 正确",
            f"工具回灌 {len(replies)} 条，ASIN 命中 {ASIN in out['text']}",
            "脚本模型、ASGI 内存传输、真实 Agent 循环和 SQLite",
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    if not __debug__:
        raise RuntimeError("Run without Python -O, assertions are required")

    def save_evidence():
        for file, obj in [("cases", cases), ("results", details)]:
            (out / (file + ".json")).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        previous = Path.cwd()
        try:
            prepare(tmp)

            print("Starting Ops", flush=True)
            from app.main import app
            from fastapi.testclient import TestClient

            with TestClient(app) as client:
                print("ASGI", flush=True)
                shared_mcp(client)
                seller_stdio(tmp)
                desk_mcp(tmp)
                print("MCP", len(cases), flush=True)
                save_evidence()
                client.portal.call(workbench)
                save_evidence()
                work = tmp / "work"
                work.mkdir()
                (work / "qa.py").write_text("def qa_marker(): return 17")
                agent_mcp(work)
                save_evidence()
                agent(client, work)

        finally:
            os.chdir(previous)
            save_evidence()
    print(collections.Counter(d["status"] for d in cases))
    if any(d["status"] == "FAIL" for d in cases):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
