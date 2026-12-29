"""Packaged console and live HTTP stack, simulated CLI event source, no model."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile

import httpx

HERE = Path(__file__).resolve().parent


def worker(fd):
    import dotenv
    dotenv.load_dotenv = lambda *a, **kw: False

    def local(event, args):
        if event == "subprocess.Popen" or (event == "socket.connect" and isinstance(args[1], tuple)
                                          and args[1][0] != "127.0.0.1"):
            raise PermissionError("Local synthetic transport only")

    sys.addaudithook(local)
    import uvicorn
    from app.main import app
    from app.core import audit, hub_settings
    from app.services.agent_backends import codex, registry
    from app.services.agent_backends.protocol import Detection
    from app.services.bi import warehouse
    from business_model import seed

    audit.init_db()
    hub_settings.save({"bi_currency": "USD", "global_agent": "codex"})
    seed(warehouse)
    backend = registry.current()
    assert backend.id == "codex"
    backend.detect = lambda: Detection("codex", "Codex", installed=True, ready=True, logged_in=True,
                                        capabilities=backend.capabilities(), model="transport-fixture")
    backend._binary = lambda: "fixture-cli"

    async def events(run):
        assert "read-only" in run.argv
        key = run.env.get("IVYEA_OPS_MCP_TOKEN")
        if key:
            async with httpx.AsyncClient(base_url=os.environ["IVYEA_OPS_ALLOWED_ORIGINS"],
                                         headers={"Authorization": "Bearer " + key}, trust_env=False) as client:
                body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
                listing = await client.post("/api/mcp", json=body)
                assert "bi_query" in {t["name"] for t in listing.json()["result"]["tools"]}
                args = {"source": "api", "sids": "41", "start": "2026-11-08", "end": "2026-11-14"}
                res = await client.post("/api/mcp", json={**body, "method": "tools/call",
                                        "params": {"name": "bi_query", "arguments": args}})
                result = res.json()["result"]
                data = json.loads(result["content"][0]["text"])["result"]
                assert data["quality"] == "complete"
                yield json.dumps({"type": "item.completed", "item": {"type": "mcp_tool_call", "id": "qa",
                    "server": "ivyea-ops", "tool": "bi_query", "status": "completed",
                    "arguments": args, "result": result}})
                text = f'合成工具回执 · {data["currency"]} {data["totals"]["amount"]:g} · 无模型'
        else:
            text = "辅助请求"
        yield json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}})
        run.returncode = 0
        yield '{"type":"turn.completed"}'

    codex.CliRun.lines = events
    uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False)).run(
        sockets=[socket.socket(fileno=fd)])


def verify(engine, out):
    from session import open_page
    from playwright.sync_api import expect
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        root = Path(tmp)
        (root / "client").mkdir()
        (root / "client/dist").symlink_to(Path("client/dist").resolve(strict=True))
        sock.bind(("127.0.0.1", 0))
        sock.listen(32)
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        password = secrets.token_urlsafe()
        env = {
            "HOME": tmp, "TMPDIR": tmp, "PATH": os.path.dirname(sys.executable) + ":/usr/bin:/bin",
            "PYTHONUTF8": "1", "PYTHONPATH": str(Path("server").resolve(strict=True)),
            "IVYEA_OPS_ROOT": tmp, "IVYEA_OPS_DATA_DIR": tmp + "/db", "ADMIN_PASSWORD": password,
            "IVYEA_OPS_SECRET": secrets.token_urlsafe(), "IVYEA_OPS_ALLOWED_ORIGINS": origin,
            "IVYEA_OPS_SHARED_MCP_URL": origin + "/api/mcp",
            "IVYEA_AGENT_AUTO_START": "0", "IVYEA_AGENT_URL": "http://127.0.0.1:9",
            "IVYEA_OPS_SKIP_STARTUP_TASKS": "1", "IVYEA_OPS_LOG_FILE": "0",
            "IVYEA_HOME": tmp + "/agent", "HERMES_HOME": tmp + "/hermes", "AGENTS_DB_PATH": tmp + "/fixture.db",
        }
        proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "worker", str(sock.fileno())],
                                cwd=tmp, env=env, pass_fds=(sock.fileno(),))
        try:
            assert httpx.get(origin + "/api/health", trust_env=False, timeout=50).is_success
            for width, height in [(1440, 960), (390, 844)]:
                page = open_page(engine, origin, width, height)
                page.set_default_timeout(20000)
                ctx = page.context
                assert ctx.request.post(origin + "/api/auth/login", headers={"origin": origin},
                        data={"username": "admin", "password": password}).ok
                page.add_init_script("localStorage.setItem('ivyea-tour:/console','1')")
                page.goto(origin + "/console")
                try:
                    q = "核对领星 API 来源店铺 41，2026-11-08 至 14 日的销售额。"
                    field = page.locator(".cc-composer textarea")
                    field.wait_for()
                    dialog = page.locator(".app-dialog-backdrop").filter(has_text="板块整理了一遍")
                    if dialog.is_visible():
                        dialog.get_by_role("button", name="知道了").click()
                    field.fill(q)
                    with page.expect_response("**/api/ivyea-agent/chat/stream") as received:
                        page.locator(".cc-send").click()
                    response = received.value
                    assert response.ok, response.status
                    frames = [json.loads(s[5:]) for s in response.text().splitlines() if s.startswith("data:")]
                    assert frames and frames[0].get("session_id"), frames
                    sid = frames[0]["session_id"]
                    assert sid.startswith("ext-codex-") and frames[0]["read_only"], frames[0]
                    text = "合成工具回执 · USD 1680 · 无模型"
                    assert text in frames[-1].get("text", ""), frames[-1]
                    expect(page.locator("body")).to_contain_text(text)
                    history = ctx.request.get(origin + "/api/ivyea-agent/chat/sessions/" + sid).json()["session"]
                    assert history["messages"][-1]["content"] == frames[-1]["text"] and history["messages"][0]["content"] == q
                    assert any(step["name"] == "bi_query" and step["status"] == "ok" for step in history["steps"])
                    page.goto(origin + "/console?session=" + sid)
                    expect(page.locator("body")).to_contain_text(text)
                    line = page.locator(".af-line").filter(has_text="经营查询").first
                    expect(line).to_be_visible()
                    expect(line).to_contain_text("bi_query")
                    assert line.locator(".af-kind").evaluate("el => el.scrollWidth <= el.clientWidth+1")
                    assert line.locator(".af-text").evaluate("el => el.clientWidth > 75")
                    line.click()
                    arguments = page.locator(".af-args").first
                    expect(arguments).to_contain_text("2026-11-08")
                    expect(arguments).to_contain_text("2026-11-14")
                    expect(arguments).to_contain_text("41")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
                    print("PASS console transport and history", width, flush=True)
                finally:
                    page.screenshot(path=out / f"console-{width}.png")
                    ctx.close()
        finally:
            proc.terminate()
            proc.wait(30)


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        worker(int(sys.argv[2]))
    else:
        sys.path.insert(0, str(HERE.parent / "ui"))
        from session import browser
        cli = argparse.ArgumentParser()
        cli.add_argument("--bundle", type=Path, required=True)
        cli.add_argument("--output", type=Path, required=True)
        params = cli.parse_args()
        params.output.mkdir(parents=True)
        with browser(params.bundle) as (engine, _):
            verify(engine, params.output)
