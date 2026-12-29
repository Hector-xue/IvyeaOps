"""Uncredentialed Codex client interoperability only. No model turn is started."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile

import uvicorn


async def check(root):
    from app.core.config import settings
    from app.core import security, hub_settings, audit
    from app.services.agent_backends import ops_port, registry, codex
    from app.services.bi import warehouse
    from app.services.shared_layer import business
    from app.main import app
    from business_model import seed

    assert settings.data_dir == root / "data"
    audit.init_db()
    (root / 'cli').mkdir(mode=0o700)
    hub_settings.save({"global_agent": "codex", "bi_currency": "USD"})
    seed(warehouse)
    engine = registry.current()
    assert engine.id == "codex"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=18835, log_config=None,
                                          access_log=False, lifespan="off"))
    loop = asyncio.create_task(server.serve())
    try:
        while not server.started and not loop.done():
            await asyncio.sleep(.1)
        assert server.started
        login = security.issue_session("admin", "admin")
        security.require_user_info(login)
        security.current_session.set(security.session_digest(login))
        with business.console_access(False):
            target = ops_port.shared_server(engine.id, engine.label)
            assert target.token == business.handle()
            flags, name = codex._tool_config(target, str(root), readonly=True)
            binary = shutil.which("codex")
            env = {"HOME": str(root), "PATH": os.environ["PATH"], "CODEX_HOME": str(root / "cli"),
                   codex._TOKEN_ENV: target.token}
            child = await asyncio.create_subprocess_exec(binary, *flags, "-c",
                        'openai_base_url="http://127.0.0.1:9/v1"', "app-server",
                        cwd=root, env=env, stdin=-1, stdout=-1, limit=4*1024*1024)
            try:
                await asyncio.wait_for(probe(child, name), 80)
            finally:
                child.stdin.close()
                if child.returncode is None:
                    child.terminate()
                await child.wait()
        assert not business.resolve(target.token)
        security.revoke_session(login)
        print("PASS released CLI grant; no model invocation", flush=True)
    finally:
        server.should_exit = True
        await loop


async def probe(child, name):
    async def request(index, method, params):
        body = {"method": method, "params": params}
        if index:
            body["id"] = index
        child.stdin.write((json.dumps(body) + "\n").encode())
        await child.stdin.drain()
        while index:
            msg = await child.stdout.readline()
            assert msg, method
            out = json.loads(msg)
            if out.get("id") == index:
                if "error" in out:
                    raise RuntimeError(method + " " + out["error"]["message"][:180])
                return out["result"]

    await request(1, "initialize", {"clientInfo": {"name": "ops_qa", "version": "1.0"},
                                    "capabilities": {"experimentalApi": True}})
    await request(None, "initialized", {})
    start = await request(2, "thread/start", {"ephemeral": True, "sandbox": "read-only",
                                               "approvalPolicy": "never"})
    tid = start["thread"]["id"]
    status = await request(3, "mcpServerStatus/list", {"threadId": tid, "detail": "toolsAndAuthOnly"})
    names = set()
    for server in status["data"]:
        if server["name"] == name:
            names.update(server["tools"])
    print("CODEX MCP LIST", name, sorted(names), flush=True)
    assert {"bi_query", "bi_margin_diagnosis", "store_inventory", "ivyea_ops_read_result"} <= names
    assert not names.intersection({"lingxing_operate", "ivyea_memory_save"})
    scope = {"start": "2026-11-08", "end": "2026-11-14", "source": "api", "sids": "41"}

    async def call(index, tool, arguments):
        result = await request(index, "mcpServer/tool/call", {"threadId": tid, "server": name,
                                                               "tool": tool, "arguments": arguments})
        assert not result.get("isError"), tool
        data = json.loads(result["content"][0]["text"])
        assert data["ok"], tool
        return data

    summary = await call(4, "bi_query", scope)
    data = summary["result"]
    assert data["totals"]["amount"] == 1680 and data["prev"]["totals"]["amount"] == 1960
    print("CODEX MCP BI", data["currency"], data["start"], data["end"], data["sids"],
          data["complete_days"], data["totals"]["amount"], data["prev"]["totals"]["amount"])
    rows = await call(5, "bi_query", {**scope, "view": "asin", "q": "B00000002B"})
    row, = rows["result"]["rows"]
    print("CODEX MCP ASIN", {k: row[k] for k in ("volume_prev", "volume", "predict_gross_profit_prev",
         "predict_gross_profit", "acos", "tacos", "roas", "refund_rate", "return_rate")})
    assert row["volume_up_profit_down"] and row["predict_gross_profit_delta"] == -84
    page = await call(6, "ivyea_ops_read_result", {"result_id": summary["truncated"]["result_id"],
                                                    "path": "series", "offset": 4})
    assert len(page["rows"]) == 3 and page["next_offset"] is None
    m = (await call(7, "bi_margin_diagnosis", scope))["result"]
    assert m["profit_prev"] == 252 and m["profit"] == 168
    print("CODEX MCP DIAGNOSIS", m["profit_prev"], m["profit"], m["delta_pts"], "paging OK", flush=True)


if __name__ == "__main__":
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("GitHub-hosted synthetic environment required")
    sys.path[:0] = [str(Path(__file__).resolve().parents[3] / "server"), str(Path(__file__).resolve().parent)]
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as folder:
        os.chdir(folder)
        os.environ.update(IVYEA_HOME=folder + "/agent", IVYEA_OPS_DATA_DIR=folder + "/data",
                          ADMIN_PASSWORD=secrets.token_hex(20), IVYEA_OPS_SECRET=secrets.token_hex(32),
                          IVYEA_OPS_SHARED_MCP_URL="http://127.0.0.1:18835/api/mcp", IVYEA_OPS_LOG_FILE="0")
        asyncio.run(check(Path(folder)))
