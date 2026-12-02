"""外部智能体：状态必须是真的，没接入的不许装作能用。"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.agents import overview as ov


@pytest.fixture(autouse=True)
def _home(monkeypatch, tmp_path):
    monkeypatch.setattr(ov.Path, "home", classmethod(lambda cls: tmp_path))
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CODEX_HOME"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(ov, "find", lambda p: "/bin/" + p)
    monkeypatch.setattr(ov, "_version", lambda p: "1.2.3")
    return tmp_path


def test_not_installed_offers_install(monkeypatch):
    monkeypatch.setattr(ov, "find", lambda p: None)
    for p in ("claude", "codex", "hermes"):
        st = ov.status(p)
        assert not st["installed"] and not st["ready"] and st["fix"] == "install" and st["problem"]
    assert ov.status("ivyea")["fix_link"] == "/hub-settings#conn:ai"


@pytest.mark.parametrize("auth,ready", [
    (None, False), ("{}", False), ("坏的", False), ('{"tokens": {}}', False),
    ('{"tokens": {"access_token": "t-secret"}}', True), ('{"OPENAI_API_KEY": "sk-secret"}', True),
])
def test_codex_installed_is_not_logged_in(_home, auth, ready):
    """以前装了就算登录。"""
    if auth is not None:
        (_home / ".codex").mkdir()
        (_home / ".codex" / "auth.json").write_text(auth, encoding="utf-8")
    st = ov.status("codex")
    assert st["ready"] is ready and st["fix"] == ("" if ready else "login")
    assert "secret" not in json.dumps(st)


def test_claude_expired_login_says_so(monkeypatch):
    from app.agents.routers import providers
    monkeypatch.setattr(providers, "_claude_credentials",
                        lambda: {"authenticated": False, "email": None, "method": None, "error": "Claude login has expired."})
    st = ov.status("claude")
    assert st["fix"] == "login" and "过期" in st["problem"]


def test_hermes_without_model_is_not_ready(monkeypatch):
    from app.services import agent_registry
    monkeypatch.setattr(agent_registry, "_read_hermes_models", lambda: [])
    assert ov.status("hermes")["ready"] is False
    monkeypatch.setattr(agent_registry, "_read_hermes_models", lambda: ["m1", "m2"])
    st = ov.status("hermes")
    assert st["ready"] and st["model"] == "m1"


def test_undriven_providers_are_refused():
    from app.agents.routers import providers
    for p in ("cursor", "gemini", "opencode", "agy"):
        st = asyncio.run(providers.auth_status(p))["data"]
        assert not st["installed"] and not st["authenticated"] and st["error"]
    for p, ok in (("claude", True), ("codex", True), ("hermes", False), ("ivyea", False)):
        d = asyncio.run(providers.change_active_model(p, "s", providers._ActiveModelBody(model="m")))["data"]
        assert d["supported"] is ok and d["changed"] is ok


def test_unknown_command_gets_an_answer():
    from app.agents import ws
    sent = []

    class W:
        async def send(self, m):
            sent.append(m)
    asyncio.run(ws._handle_chat_message({"type": "cursor-command", "command": "hi"}, W(), None, set()))
    assert len(sent) == 1 and "没有接入" in json.dumps(sent[0], ensure_ascii=False)


def test_mcp_is_real_and_never_leaks_values(_home):
    (_home / ".claude.json").write_text(json.dumps({
        "mcpServers": {"a": {"command": "npx", "args": ["-y", "pkg", "--token=abc-secret", "x" * 40], "env": {"K": "env-secret"}},
                       "b": {"type": "http", "url": "https://h/mcp?key=url-secret", "headers": {"Authorization": "Bearer hd-secret"}}},
        "projects": {"/p": {"mcpServers": {"c": {"command": "c"}}}}}), encoding="utf-8")
    d = ov.mcp_servers("claude")
    assert [(s["name"], s["scope"]) for s in d["servers"]] == [("c", "local"), ("a", "user"), ("b", "user")]
    blob = json.dumps(d)
    assert "secret" not in blob and "x" * 40 not in blob and '"K"' in blob and "Authorization" in blob
    assert ov.mcp_servers("codex")["servers"] == []


def test_login_terminal_works_without_a_project(monkeypatch, tmp_path):
    """登录终端给的占位目录不存在，以前一律回「路径无效」，页面里永远登不上。"""
    from app.agents import shell_pty as sp
    seen = {}

    async def spawn(key, command, cwd, cols, rows):
        seen.update(command=command, cwd=cwd)
        raise RuntimeError("到这就够了")
    monkeypatch.setattr(sp, "_spawn", spawn)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    msgs = []

    class WS:
        async def send_json(self, m):
            msgs.append(m)

        async def send_text(self, m):
            msgs.append(m)
    asyncio.run(sp.ShellConnection(WS())._init({"projectPath": "/workspace", "initialCommand": "claude /login", "isPlainShell": True}))
    assert seen == {"command": "claude /login", "cwd": str(tmp_path)}
    assert not any("Invalid project path" in str(m) for m in msgs)


@pytest.mark.parametrize("args, hidden, kept", [
    # 敏感开关后面单独一个短值：PR #174 评审指出的漏洞
    (["--token", "abc123"], ["abc123"], ["--token"]),
    (["--api-key", "k1"], ["k1"], ["--api-key"]),
    (["--access_token", "tok-9f"], ["tok-9f"], []),
    (["-p", "hunter2"], ["hunter2"], []),
    (["--password", "x", "--port", "8080"], ["x"], ["--port", "8080"]),
    # 同一个参数里带值
    (["--token=abc"], ["abc"], []),
    (["-H", "Authorization: Bearer abc"], ["abc"], ["-H"]),
    # 不看长度也认得出的密钥
    (["ghp_short"], ["ghp_short"], []),
    (["sk-abc"], ["sk-abc"], []),
    # URL 里的 user:pass@ 和查询串
    (["https://u:pw@host/x?key=1"], ["pw", "key=1"], []),
    # 正常参数原样保留
    (["-y", "@modelcontextprotocol/server-filesystem", "/home/me/docs", "--keyword", "monkey"],
     [], ["-y", "@modelcontextprotocol/server-filesystem", "/home/me/docs", "--keyword", "monkey"]),
    # 敏感开关后面的值以 - 开头也要藏（宁可多藏一个开关）
    (["--token", "-abc"], ["-abc"], ["--token"]),
    (["--password", "--x9", "--port", "80"], ["--x9"], ["--port", "80"]),
])
def test_mcp_args_redaction(args, hidden, kept):
    out = ov._mask_args(args)
    text = " ".join(out)
    for h in hidden:
        assert h not in text, (args, out)
    for k in kept:
        assert k in out, (args, out)
    assert len(out) == len(args)


def test_mcp_url_userinfo_hidden():
    row = ov._server("x", {"url": "https://user:secret@mcp.example.com/sse?token=abc"}, "user")
    assert "secret" not in row["url"] and "abc" not in row["url"]
    assert row["url"].endswith("@mcp.example.com/sse")


@pytest.mark.parametrize("health, ready", [
    ({"model": {"model": "deepseek/deepseek-flash", "key_status": "ok"}}, True),
    ({"model": {"model": "", "key_status": ""}}, False),             # 服务在但没配模型：不能算能用
    ({"model": {"model": "x", "key_status": "missing: KEY"}}, False),
])
def test_ivyea_ready_needs_a_model(monkeypatch, health, ready):
    from app.services import ivyea_agent_service as svc
    monkeypatch.setattr(svc, "availability", lambda: {"available": True, "health": health})
    assert ov._ivyea_state()["ok"] is ready


def test_mcp_command_and_url_path_hidden():
    row = ov._server("z", {"command": "env API_KEY=k-123 node server.js",
                           "url": "https://actions.zapier.com/mcp/sk-ak-0123/sse"}, "user")
    assert "k-123" not in row["command"] and row["command"].startswith("env ") and row["command"].endswith("node server.js")
    assert "sk-ak" not in row["url"] and row["url"].startswith("https://actions.zapier.com/mcp/") and row["url"].endswith("/sse")
    plain = ov._server("p", {"command": "/usr/local/bin/mcp-server", "url": "https://h.example.com/v1/mcp"}, "user")
    assert plain["command"] == "/usr/local/bin/mcp-server" and plain["url"] == "https://h.example.com/v1/mcp"
