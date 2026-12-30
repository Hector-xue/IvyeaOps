"""五家智能体适配器 + 注册表 + 看图路由的行为测试。

用假的可执行文件模拟各家命令行（输出格式照 2026-12-09 本机实测的真实事件），不碰任何真账号。
盯住的故障：
- 退出码 0 但其实失败（Hermes 余额用完、Claude is_error）被当成正常回答交给板块；
- 多轮任务只拿到最后一句「已输出完毕」，正文丢了；
- 纯生成时把用户配的一堆 MCP/工具也带上（慢、贵、还可能动文件）。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="假可执行文件用 shebang 脚本")


def _fake(tmp_path: Path, name: str, stdout: str, *, code: int = 0) -> Path:
    """一个假的命令行：把收到的参数和 stdin 记进 <name>.call.json，然后原样输出 stdout。"""
    out = tmp_path / f"{name}.out"
    out.write_text(stdout, encoding="utf-8")
    script = tmp_path / name
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "data = '' if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()\n"
        f"json.dump({{'argv': sys.argv[1:], 'stdin': data}}, open({str(tmp_path / (name + '.call.json'))!r}, 'w'))\n"
        f"sys.stdout.write(open({str(out)!r}, encoding='utf-8').read())\n"
        f"sys.exit({code})\n",
        encoding="utf-8")
    script.chmod(0o755)
    return script


def _call(tmp_path: Path, name: str) -> dict:
    return json.loads((tmp_path / f"{name}.call.json").read_text(encoding="utf-8"))


@pytest.fixture
def located(monkeypatch):
    """把某家的可执行文件指到假脚本上。"""
    from app.services.agent_backends import locate
    table: dict[str, str] = {}
    monkeypatch.setattr(locate, "find", lambda agent_id: table.get(agent_id))
    return table


def _collect(agen) -> str:
    async def run():
        return "".join([chunk async for chunk in agen])
    return asyncio.run(run())


def _lines(*events: dict) -> str:
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n"


# ── Claude Code ──────────────────────────────────────────────────────────

def test_claude_generate_streams_deltas_and_runs_bare(tmp_path, located):
    from app.services.agent_backends.claude import ClaudeBackend
    from app.services.agent_backends.protocol import TextRequest
    located["claude"] = str(_fake(tmp_path, "claude", _lines(
        {"type": "system", "subtype": "init", "session_id": "s1"},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "你"}}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "好"}}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "你好"}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "你好", "total_cost_usd": 0.004},
    )))
    out = _collect(ClaudeBackend().generate(TextRequest(prompt="打个招呼", retrieval=False)))
    assert out == "你好"   # 增量已经给过，结尾不能再把整段重复一遍
    call = _call(tmp_path, "claude")
    argv = call["argv"]
    # 纯生成：不带任何工具/MCP，不落会话；提示词走 stdin 不走 argv
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    assert "--no-session-persistence" in argv and call["stdin"] == "打个招呼"


def test_claude_is_error_result_raises_with_reason(tmp_path, located):
    from app.services.agent_backends.claude import ClaudeBackend
    from app.services.agent_backends.protocol import AgentError, TextRequest
    located["claude"] = str(_fake(tmp_path, "claude", _lines(
        {"type": "result", "subtype": "success", "is_error": True, "result": "Invalid API key · Please run /login"},
    )))
    with pytest.raises(AgentError) as e:
        _collect(ClaudeBackend().generate(TextRequest(prompt="x", retrieval=False)))
    assert e.value.kind == "unavailable" and "login" in str(e.value)


def test_claude_task_keeps_the_long_report_not_the_closing_line(tmp_path, located, monkeypatch):
    from app.services.agent_backends.claude import ClaudeBackend
    from app.services.agent_backends.protocol import TaskRequest
    from app.services.agent_backends import ops_port
    from app.services.shared_layer import endpoint, port
    # 单独跑这里时没有导入 app.main，在本用例显式装入同一个共享层端口。
    monkeypatch.setattr(ops_port, "_port", port.SharedLayerPort())
    monkeypatch.setattr(endpoint, "token_for", lambda *a, **k: "tok-123")
    report = "# 报告\n" + "正文" * 200
    located["claude"] = str(_fake(tmp_path, "claude", _lines(
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__ivyea-ops__ivyea_datasource_call", "input": {"source": "sorftime"}}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": report}]}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "报告已输出完毕"}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "报告已输出完毕"},
    )))
    res = asyncio.run(ClaudeBackend().run_task(TaskRequest(prompt="写报告", system="要求")))
    assert res.text == report.strip()
    assert res.events and res.events[0]["name"].endswith("ivyea_datasource_call")
    argv = _call(tmp_path, "claude")["argv"]
    mcp = json.loads(argv[argv.index("--mcp-config") + 1])
    # 共享层用本机令牌接入；只读任务关掉本机工具
    assert mcp["mcpServers"]["ivyea-ops"]["headers"]["Authorization"] == "Bearer tok-123"
    assert argv[argv.index("--tools") + 1] == "" and "bypassPermissions" not in argv


# ── Codex ────────────────────────────────────────────────────────────────

def test_codex_generate_and_expired_login(tmp_path, located):
    from app.services.agent_backends.codex import CodexBackend
    from app.services.agent_backends.protocol import AgentError, TextRequest
    located["codex"] = str(_fake(tmp_path, "codex", _lines(
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "答案"}},
        {"type": "turn.completed"},
    )))
    assert _collect(CodexBackend().generate(TextRequest(prompt="问", retrieval=False))) == "答案"
    argv = _call(tmp_path, "codex")["argv"]
    assert argv[:2] == ["exec", "--json"] and "--skip-git-repo-check" in argv and argv[-1] == "-"
    assert argv[argv.index("-s") + 1] == "read-only" and "mcp_servers={}" in argv

    located["codex"] = str(_fake(tmp_path, "codex", _lines(
        {"type": "error", "message": "Your refresh token has expired. Please log in again."},
        {"type": "turn.failed", "error": {"message": "refresh token has expired"}},
    ), code=1))
    with pytest.raises(AgentError) as e:
        _collect(CodexBackend().generate(TextRequest(prompt="问", retrieval=False)))
    assert e.value.kind == "unavailable" and "codex login" in str(e.value)


# ── Antigravity ──────────────────────────────────────────────────────────

def test_antigravity_prompt_is_attached_and_result_read(tmp_path, located):
    from app.services.agent_backends.antigravity import AntigravityBackend
    from app.services.agent_backends.protocol import AgentError, TextRequest
    located["antigravity"] = str(_fake(tmp_path, "agy", _lines(
        {"event": "init", "conversation_id": "c1"},
        {"event": "step_update", "step_update": {"step_type": "agent_response", "step_index": 1, "text_delta": "嗨"}},
        {"event": "result", "result": {"status": "SUCCESS", "response": "嗨，你好"}},
    )))
    assert _collect(AntigravityBackend().generate(TextRequest(prompt="打招呼", retrieval=False))) == "嗨，你好"
    argv = _call(tmp_path, "agy")["argv"]
    # -p 必须连写：分开写会把下一个参数当成提示词（实测）
    assert argv[-1].startswith("-p=") and "打招呼" in argv[-1] and "--sandbox" in argv

    located["antigravity"] = str(_fake(tmp_path, "agy", _lines(
        {"event": "result", "result": {"status": "FAILED", "error": "quota exceeded"}})))
    with pytest.raises(AgentError):
        _collect(AntigravityBackend().generate(TextRequest(prompt="x", retrieval=False)))


def test_antigravity_long_prompt_goes_to_a_file(tmp_path, located):
    from app.services.agent_backends.antigravity import AntigravityBackend
    from app.services.agent_backends.protocol import TextRequest
    located["antigravity"] = str(_fake(tmp_path, "agy", _lines(
        {"event": "result", "result": {"status": "SUCCESS", "response": "ok"}})))
    _collect(AntigravityBackend().generate(TextRequest(prompt="长" * 20_000, retrieval=False)))
    arg = _call(tmp_path, "agy")["argv"][-1]
    assert len(arg) < 1000 and "TASK.md" in arg


# ── Hermes ───────────────────────────────────────────────────────────────

def test_hermes_exit_zero_error_text_is_a_failure(tmp_path, located):
    """Hermes 余额用完照样退出码 0、把错误当正文打出来：不能当成回答交给板块。"""
    from app.services.agent_backends.hermes import HermesBackend
    from app.services.agent_backends.protocol import AgentError, TextRequest
    located["hermes"] = str(_fake(tmp_path, "hermes",
                                  "Error: billing, credits, or account entitlement is exhausted\n"))
    with pytest.raises(AgentError) as e:
        _collect(HermesBackend().generate(TextRequest(prompt="x", retrieval=False)))
    assert e.value.kind == "unavailable"

    located["hermes"] = str(_fake(tmp_path, "hermes", "\x1b[1m正常回答\x1b[0m\n"))
    assert _collect(HermesBackend().generate(TextRequest(prompt="x", retrieval=False))) == "正常回答"
    assert _call(tmp_path, "hermes")["argv"][0] == "-z"


def test_hermes_cannot_see():
    from app.services.agent_backends.hermes import HermesBackend
    from app.services.agent_backends.protocol import AgentError, VisionRequest
    assert HermesBackend().capabilities().vision is False
    with pytest.raises(AgentError):
        _collect(HermesBackend().see(VisionRequest(prompt="看", images=["data:image/png;base64,AA=="])))


# ── 注册表 ────────────────────────────────────────────────────────────────

def test_registry_defaults_to_ivyea_and_knows_old_names(monkeypatch):
    from app.core import hub_settings
    from app.services.agent_backends import registry
    real = hub_settings.get
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: "" if k == "global_agent" else real(k, d))
    assert registry.current_id() == "ivyea"
    assert registry.normalize("ivyea-agent") == "ivyea" and registry.normalize("agy") == "antigravity"
    assert registry.ids() == ["ivyea", "claude", "codex", "antigravity", "grok", "hermes", "dsh"]
    # 配置里存了一个不认识的（手改坏了/老版本留下的）：退回 IvyeaAgent，不让全站 AI 挂掉
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: "gemini" if k == "global_agent" else real(k, d))
    assert registry.current_id() == "ivyea"


def test_select_refuses_an_agent_that_is_not_installed(monkeypatch):
    from app.services.agent_backends import registry
    from app.services.agent_backends.protocol import AgentError, Detection
    monkeypatch.setattr(registry, "detect",
                        lambda agent_id, fresh=False: Detection(id=agent_id, label=agent_id, installed=False,
                                                                problem="没安装"))
    with pytest.raises(AgentError):
        registry.select("codex")


def test_every_backend_honours_the_protocol():
    from app.services.agent_backends import registry
    for agent_id in registry.ids():
        b = registry.get(agent_id)
        assert b.id == agent_id and b.label
        for name in ("generate", "see", "run_task", "detect", "capabilities"):
            assert callable(getattr(b, name)), (agent_id, name)


def test_grok_partial_messages_stream_once_and_keep_whole_messages():
    """grok --include-partial-messages：逐字增量后整条回显（同样的 type）。增量照推，回显不再推；
    两条消息之间补空行；answer() 还是最后一条整消息（2026-12-15 实测事件序列）。"""
    import json as _j
    from app.services.agent_backends.grok import _Events

    def a(t):
        return _j.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": t}]}})
    lines = [_j.dumps({"type": "system", "subtype": "init", "session_id": "s1"}),
             a("我"), a("先看一下"), a("。"), a("我先看一下。"),
             _j.dumps({"type": "tool_call", "subtype": "started", "tool_call": {"shellToolCall": {"args": {"command": "ls"}}}}),
             _j.dumps({"type": "tool_call", "subtype": "completed", "tool_call": {"shellToolCall": {}}}),
             a("只有"), a("一个文件。"), a("只有一个文件。"),
             _j.dumps({"type": "result", "subtype": "success", "is_error": False,
                       "result": "我先看一下。只有一个文件。", "session_id": "s1"})]
    ev = _Events(partial=True)
    out = [x for x in (ev.feed(ln) for ln in lines) if x]
    assert "".join(out) == "我先看一下。\n\n只有一个文件。"
    assert ev.messages == ["我先看一下。", "只有一个文件。"] and ev.answer() == "只有一个文件。"
    assert ev.ok and ev.events and ev.events[0]["name"] == "shell"

    # 不开增量：每个 assistant 就是一整条，挨着的两条不会被拼成一条
    ev2 = _Events(partial=False)
    out2 = [x for x in (ev2.feed(ln) for ln in [a("第一条"), a("第二条")]) if x]
    assert out2 == ["第一条", "\n\n第二条"] and ev2.messages == ["第一条", "第二条"]
