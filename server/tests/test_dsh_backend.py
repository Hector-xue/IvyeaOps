"""DeepSeek Harness · 只连接临时脚本，禁止使用测试机的模型和真实会话。"""
import asyncio
import json
from pathlib import Path

import pytest

from app.services.agent_backends import dsh, dsh_acp, locate, ops_port
from app.services.agent_backends.protocol import AgentError, ChatRequest, SharedServer, TaskRequest, TextRequest


SID = "12345678-1234-1234-1234-123456789abc"
SCRIPT = r'''#!/usr/bin/env python3
import os, sys, json, time
from pathlib import Path
base = Path(__file__).parent
def send(**kw):
    print(json.dumps(dict(jsonrpc='2.0', **kw)), flush=True)
if sys.argv[1:] == ['--version']:
    print(os.environ.get("FAKE_VERSION", "0.4.0-rc.2"))
    sys.exit()
assert sys.argv[1:4] == ['--profile', 'acp', '--patch']
assert all(not os.getenv(k) for k in ['IVYEA_OPS_SECRET', 'DEEPSEEK_API_KEY'])
patch = Path(sys.argv[4])
s = patch.read_text()
assert 'sample-turn' not in s and 'sample-turn' not in repr(sys.argv)
(base / 'patch').write_text(s)
mode = os.getenv('FAKE_MODE')
sid = '12345678-1234-1234-1234-123456789abc'
for line in sys.stdin:
    m = json.loads(line)
    with (base / 'requests').open('a') as f: f.write(line)
    k = m.get('method')
    if not k: continue
    if k == 'initialize':
        result = dict(protocolVersion=1, agentInfo={'name':'deepseek-harness-acp'},
                      agentCapabilities=dict(sessionCapabilities=dict(resume={},close={}),mcpCapabilities={'http':True}))
    elif k == 'session/new':
        result = dict(sessionId=sid)
    elif k == 'session/resume':
        assert m['params']['sessionId'] == sid
        if mode == 'gone':
            send(id=m['id'], error=dict(message='unknown session sample-turn'));continue
        result = {}
    elif k == 'session/prompt':
        if mode == 'slow': time.sleep(30)
        def update(t, **args):
            send(method='session/update', params=dict(sessionId='other' if mode=='foreign' else sid,
                 update=dict(sessionUpdate=t, **args)))
        update('agent_thought_chunk', content=dict(type='text',text='not public'))
        if mode == 'tools':
            update('tool_call',toolCallId='t',title='mcp__ivyea-ops__demo',rawInput={'q':1})
            update('tool_call_update',toolCallId='t',status='completed',content=[dict(type='content',content=dict(type='text',text='ok'))])
        if mode == 'unexpected': update('tool_call',toolCallId='t',title='bash')
        send(id=101,method='session/request_permission',params=dict(sessionId=sid))
        update('agent_message_chunk',content=dict(type='text',text='一'))
        update('agent_message_chunk',content=dict(type='text',text='二'))
        if mode == 'eof': break
        result = dict(stopReason='cancelled' if mode=='cancel' else 'end_turn')
    elif k == 'session/close':
        if mode == 'badclose': sys.exit(1)
        result = {}
    else: raise AssertionError(k)
    send(id=m['id'], result=result)
'''


@pytest.fixture
def agent(tmp_path, monkeypatch):
    exe = tmp_path / "dsh"
    exe.write_text(SCRIPT)
    exe.chmod(0o700)
    monkeypatch.setenv("DSH_HOME", str(tmp_path))
    monkeypatch.setenv("IVYEA_OPS_SECRET", "private")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "not-a-dsh-credential")
    monkeypatch.setattr(locate, "find", lambda _: str(exe))
    monkeypatch.setattr(dsh.settings, "agent_model", lambda _: "")
    monkeypatch.setattr(ops_port, "shared_server", lambda *_: SharedServer(
        "ivyea-ops", "http://127.0.0.1/mcp", "sample-turn", ("demo",)))
    return dsh.DshBackend()


def _call(agent, path, **kwargs):
    async def run():
        return [ev async for ev in agent.chat(ChatRequest(
            message="test", cwd=str(path), use_tools=False, retrieval=False, **kwargs))]
    return asyncio.run(run())


def _frames(path):
    return [json.loads(line) for line in (path / "requests").read_text().splitlines()]


def test_detect_distinguishes_cli_profile_and_login(agent, tmp_path, monkeypatch):
    assert agent.detect().installed and not agent.detect().ready
    (tmp_path / ".credentials.yaml").touch()
    assert agent.detect().ready and agent.detect().logged_in is None
    monkeypatch.setattr(locate, "find", lambda _: None)
    assert not agent.detect().installed


@pytest.mark.parametrize("ver", ["0.1.0-rc.6", "0.3.0-rc.1", "unknown"])
def test_old_or_unidentified_cli_cannot_receive_prompt(agent, tmp_path, monkeypatch, ver):
    monkeypatch.setenv("FAKE_VERSION", ver)
    with pytest.raises(AgentError):
        _call(agent, tmp_path)
    assert not (tmp_path / "requests").exists()


def test_native_resume_is_exact_and_permissions_do_not_escalate(agent, tmp_path):
    new = _call(agent, tmp_path)
    assert new[0] == {"kind": "session", "id": SID}
    assert new[-1] == {"kind": "done", "text": "一二"}
    assert "not public" not in str(new)
    assert _call(agent, tmp_path, resume=SID) == new
    frames = _frames(tmp_path)
    assert [m["method"] for m in frames if "method" in m] == [
        "initialize", "session/new", "session/prompt", "session/close",
        "initialize", "session/resume", "session/prompt", "session/close"]
    assert all(m["result"]["outcome"]["outcome"] == "cancelled" for m in frames if m["id"] == 101)
    assert frames[1]["params"] == {"cwd": str(tmp_path.resolve()), "mcpServers": []}
    assert any(x.get("config") == {"allow": []} for x in json.loads((tmp_path / "patch").read_text()))


def test_only_turn_scoped_tool_and_receipt(agent, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "tools")
    out = asyncio.run(agent.run_task(TaskRequest("read", cwd=str(tmp_path))))
    assert out.session_id == SID and out.text == "一二"
    assert out.events[0]["id"] == out.events[1]["tool_use_id"] == "t"
    assert out.events[1]["content"] == "ok"
    assert "sample-turn" in _frames(tmp_path)[1]["params"]["mcpServers"][0]["headers"][0]["value"]
    assert any(x.get("config") == {"allow": ["mcp__ivyea-ops__demo"]}
               for x in json.loads((tmp_path / "patch").read_text()))


def test_legacy_registry_and_private_directory_removed(agent, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_VERSION", "0.3.0-rc.2")
    async def run():
        return [t async for t in agent.generate(TextRequest("title", retrieval=False))]
    assert asyncio.run(run()) == ["一二"]
    patch = json.loads((tmp_path / "patch").read_text())
    assert any(x.get("insert") and x["insert"][0]["config"] == {"allow": []} for x in patch)
    root = next(x["config"]["root"] for x in patch if x.get("id") == "session-persistence-jsonl")
    assert not Path(root).parent.exists()


@pytest.mark.parametrize("mode", ["eof", "badclose", "foreign", "cancel", "unexpected", "gone"])
def test_errors_do_not_replay_prompt_or_disclose_details(agent, tmp_path, monkeypatch, mode):
    monkeypatch.setenv("FAKE_MODE", mode)
    with pytest.raises(AgentError) as error:
        _call(agent, tmp_path, resume=SID)
    assert "sample-turn" not in str(error.value)
    calls = [m.get("method") for m in _frames(tmp_path)]
    assert "session/new" not in calls and calls.count("session/prompt") == int(mode != "gone")


def test_no_authority_or_invalid_id_stops_before_prompt(agent, tmp_path, monkeypatch):
    monkeypatch.setattr(ops_port, "shared_server", lambda *_: None)
    with pytest.raises(AgentError):
        asyncio.run(agent.run_task(TaskRequest("test")))
    with pytest.raises(AgentError):
        _call(agent, tmp_path, resume="../bad")
    assert not (tmp_path / "requests").exists()


def test_timeout(agent, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "slow")
    with pytest.raises(AgentError) as e:
        _call(agent, tmp_path, timeout=.5)
    assert e.value.kind == "timeout"


def test_account_default_only_on_new_sessions_and_exact_model_overrides():
    account = '["deepseek-account","deepseek-flash"]'
    default = '["deepseek-official","deepseek-v4-flash"]'
    opts = [{"id": "model", "currentValue": default, "options": [
        {"options": [{"value": account}]}, {"options": [{"value": default}]}]}]
    assert dsh_acp._option(opts, "model", "", True) == account
    assert dsh_acp._option(opts, "model", "", False) is None
    assert dsh_acp._option(opts, "model", "deepseek-official/deepseek-v4-flash", True) is None
    with pytest.raises(AgentError):
        dsh_acp._option(opts, "model", "unknown", True)
