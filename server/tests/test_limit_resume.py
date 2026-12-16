"""撞到额度上限后接着做（agent_backends/limits + cli_accounts/resume + console_bridge/later，ADR-0074）。

账号相关的全在临时 HOME 里造假登录文件，**不许碰真实的 ~/.claude / ~/.codex**（fixture 先断言路径）。
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.services.agent_backends import limits
from app.services.agent_backends.claude import _StreamJson
from app.services.agent_backends.codex import _Events
from app.services.agent_backends.protocol import AgentError, ChatRequest, TaskRequest, TaskResult
from app.services.cli_accounts import policy, registry, resume, service, vault
from app.services.cli_accounts.adapters import claude as claude_adapter
from app.services.cli_accounts.adapters import codex as codex_adapter
from app.services.cli_accounts.adapters.claude import ClaudeAccounts
from app.services.cli_accounts.adapters.codex import CodexAccounts
from app.services.cli_accounts.model import Account
from app.services.console_bridge import frames as frames_mod
from app.services.console_bridge import later, turns
from app.services.quota.model import Snapshot, Window

A, B, C = "uuid-aaaa", "uuid-bbbb", "uuid-cccc"


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for k in ("CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY", "CODEX_HOME", "OPENAI_API_KEY", "CODEX_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    assert str(claude_adapter.live_dir()).startswith(str(tmp_path))
    assert str(codex_adapter.live_dir()).startswith(str(tmp_path))
    yield h
    limits.register(None)


def _creds(uid: str, tag: str) -> dict:
    return {"claudeAiOauth": {"accessToken": f"at-{tag}", "refreshToken": f"rt-{tag}", "accountUuid": uid}}


def _set_live(home: Path, uid: str, tag: str, email: str) -> None:
    (home / ".claude" / ".credentials.json").write_text(json.dumps(_creds(uid, tag)))
    (home / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": uid, "emailAddress": email}}))


def _add_slot(uid: str, tag: str, email: str) -> Account:
    acct = vault.upsert(Account(id=vault.new_id(), provider="claude", uid=uid, email=email))
    d = vault.slot("claude", acct.id)
    vault.write_json(d / ".credentials.json", _creds(uid, tag))
    vault.write_json(d / ".claude.json", {"oauthAccount": {"accountUuid": uid, "emailAddress": email}})
    return acct


def _snap(session_left: float, weekly_left: float, resets: float | None = None) -> dict:
    return Snapshot("claude", "Claude Code", windows=[
        Window("session", "当前会话", 100 - session_left, resets),
        Window("weekly", "本周", 100 - weekly_left, (resets or 0) + 86400 if resets else None)]).to_dict()


def _live_uid(home: Path) -> str:
    return json.loads((home / ".claude" / ".credentials.json").read_text())["claudeAiOauth"]["accountUuid"]


# ── 认出来 ───────────────────────────────────────────────────────────────────

def test_limit_wording_from_real_clis():
    assert limits.looks_like_limit("You've hit your session limit · resets 3pm (America/Los_Angeles)")
    assert limits.looks_like_limit("You've hit your weekly limit · resets Dec 18")
    assert limits.looks_like_limit("You've hit your usage limit. Upgrade to Pro or try again at 3:05 PM.")
    assert limits.looks_like_limit("error code: usage_limit_reached")
    assert limits.looks_like_limit("You're out of extra usage")
    # 一时的请求频率限制（过几秒就好）不是额度见底，不能拿它换号
    assert not limits.looks_like_limit("API Error: Rate limit reached")
    assert not limits.looks_like_limit("API Error: 529 Overloaded")


class _Run:
    returncode = 1
    stderr = ""


def test_claude_rejected_rate_limit_event_becomes_limit_error_with_reset():
    p = _StreamJson()
    p.feed(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning", "resetsAt": 1}}))
    assert not p.limited                                  # 只是提醒快用完了
    p.feed(json.dumps({"type": "rate_limit_event",
                       "rate_limit_info": {"status": "rejected", "resetsAt": 1797400000, "rateLimitType": "five_hour"}}))
    p.feed(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                       "result": "You've hit your session limit · resets 3pm"}))
    with pytest.raises(AgentError) as e:
        p.raise_if_failed(_Run())
    assert e.value.kind == "limit" and e.value.resets_at == 1797400000.0


def test_claude_limit_text_without_event_still_counts():
    p = _StreamJson()
    p.feed(json.dumps({"type": "result", "is_error": True, "result": "You've hit your weekly limit · resets Dec 18"}))
    with pytest.raises(AgentError) as e:
        p.raise_if_failed(_Run())
    assert e.value.kind == "limit" and e.value.resets_at is None


def test_claude_other_errors_unchanged():
    p = _StreamJson()
    p.feed(json.dumps({"type": "result", "is_error": True, "result": "Invalid API key · Please run /login"}))
    with pytest.raises(AgentError) as e:
        p.raise_if_failed(_Run())
    assert e.value.kind == "unavailable"


def test_codex_usage_limit_becomes_limit_error():
    ev = _Events()
    ev.feed(json.dumps({"type": "turn.failed", "error": {"message": "You've hit your usage limit. Try again later."}}))
    with pytest.raises(AgentError) as e:
        ev.raise_if_failed(_Run())
    assert e.value.kind == "limit" and e.value.agent == "codex"


# ── limits.run_task：换了号就重跑 ────────────────────────────────────────────

class _FlakyBackend:
    def __init__(self, fails: int) -> None:
        self.fails = fails
        self.prompts: list[str] = []

    async def run_task(self, req):
        self.prompts.append(req.prompt)
        if len(self.prompts) <= self.fails:
            raise limits.limit_error("claude", "Claude Code", resets_at=time.time() + 600)
        return TaskResult(text="done")


def test_run_task_switches_and_reruns(home):
    async def rec(agent, resets):
        return limits.Recovery("switched", "已换到二号")
    limits.register(rec)
    steps = []
    b = _FlakyBackend(fails=1)
    out = _run(limits.run_task(b, TaskRequest(prompt="写报告", write=True,
                                              on_progress=lambda k, t: steps.append((k, t)))))
    assert out.text == "done" and len(b.prompts) == 2
    assert ("step", "已换到二号") in steps
    assert limits.RERUN_NOTE in b.prompts[1]               # 能写文件的活：提醒先看看做了一半的改动


def test_run_task_without_spare_raises_with_reset_time(home):
    async def rec(agent, resets):
        return limits.Recovery("wait", "等重置", until=resets)
    limits.register(rec)
    b = _FlakyBackend(fails=9)
    with pytest.raises(AgentError) as e:
        _run(limits.run_task(b, TaskRequest(prompt="x")))
    assert e.value.kind == "limit" and len(b.prompts) == 1


def test_run_task_gives_up_after_max_switches(home):
    async def rec(agent, resets):
        return limits.Recovery("switched", "换")
    limits.register(rec)
    b = _FlakyBackend(fails=99)
    with pytest.raises(AgentError):
        _run(limits.run_task(b, TaskRequest(prompt="x")))
    assert len(b.prompts) == limits.MAX_SWITCHES + 1


# ── 任务台：同一轮里换号接着做 / 排队到点续跑 ───────────────────────────────

class _ChatBackend:
    """第一遍给了会话 id、出了半句话后撞上限；第二遍正常答完。"""

    def __init__(self, fail_times: int = 1) -> None:
        self.reqs: list[ChatRequest] = []
        self.fail_times = fail_times

    async def chat(self, req):
        self.reqs.append(req)
        if len(self.reqs) <= self.fail_times:
            yield {"kind": "session", "id": "native-1"}
            yield {"kind": "text", "text": "先查一下数据，"}
            raise limits.limit_error("claude", "Claude Code", resets_at=time.time() + 3600)
        yield {"kind": "text", "text": "查完了。"}
        yield {"kind": "done", "text": "查完了。"}


def _collect(backend, req, ctx=None):
    fr = frames_mod.TurnFrames("s1", "Claude Code")

    async def go():
        q: asyncio.Queue = asyncio.Queue()       # 要在事件循环里建（Python 3.9 的 Queue 建时就绑定循环）
        await turns._produce(q, fr, backend, req, "s1", 1, ctx)
        out = []
        while not q.empty():
            item = q.get_nowait()
            if item is not turns._DONE:
                out.append(item)
        return out
    return _run(go())


@pytest.fixture()
def no_store(monkeypatch):
    monkeypatch.setattr(turns.store, "finish_turn", lambda *a, **k: None)


def test_console_turn_switches_and_continues_in_same_native_session(home, no_store):
    async def rec(agent, resets):
        return limits.Recovery("switched", "Claude Code 的一号额度用完了，已换到二号接着做")
    limits.register(rec)
    b = _ChatBackend()
    out = _collect(b, ChatRequest(message="分析一下这个 ASIN", cwd="/tmp"))
    assert len(b.reqs) == 2
    assert b.reqs[1].resume == "native-1" and b.reqs[1].message == limits.CONTINUE_PROMPT
    names = [ev for ev, _ in out]
    assert "error" not in names and "final" in names
    assert any("已换到二号" in json.dumps(d, ensure_ascii=False) for _, d in out)


def test_console_turn_without_spare_schedules_resume(home, no_store):
    async def rec(agent, resets):
        return limits.Recovery("wait", "等重置", until=resets)
    limits.register(rec)
    b = _ChatBackend(fail_times=9)
    out = _collect(b, ChatRequest(message="x", cwd="/tmp"),
                   {"principal": "admin", "approval": "auto", "workspace": "/w", "plan_mode": None})
    (err,) = [d for ev, d in out if ev == "error"]
    assert err["resume_at"] and "自动接着做" in err["hint"]
    at = later.pending("s1")
    assert at is not None and at > time.time() + 3600         # 重置后再多等一会儿
    row = later._load()["s1"]
    assert row["principal"] == "admin" and row["mode"] == {"approval": "auto", "workspace": "/w"}


def test_later_queue_due_cancel_and_far_future(home):
    now = time.time()
    assert later.schedule("a", now - 200, "u", {}) is not None
    assert later.schedule("b", now + 3600, "u", {}) is not None
    assert later.schedule("c", now + 5 * 86400, "u", {}) is None     # 周额度要等好几天：不排
    assert [sid for sid, _ in later.due(now)] == ["a"]
    assert later.due(now) == []                                       # 取一次就从队列拿掉
    assert later.cancel("b") and later.pending("b") is None


# ── 换号策略 ─────────────────────────────────────────────────────────────────

def test_pick_spare_skips_limited_and_unknown():
    now = 1000.0
    others = [("b", _snap(90, 90), now + 50), ("c", _snap(40, 60), 0), ("d", None, 0), ("e", _snap(5, 90), 0)]
    assert policy.pick_spare(others, now) == "c"
    assert policy.pick_spare([("b", _snap(90, 90), now - 1)], now) == "b"     # 等的时间过了又能选
    assert policy.pick_spare([("e", _snap(5, 90), 0)], now) is None


def test_reset_of_prefers_the_empty_window():
    s = Snapshot("claude", "c", windows=[Window("session", "s", 100, 2000.0), Window("weekly", "w", 30, 9000.0)]).to_dict()
    assert policy.reset_of(s) == 2000.0
    s = Snapshot("claude", "c", windows=[Window("session", "s", 100, 2000.0), Window("weekly", "w", 100, 9000.0)]).to_dict()
    assert policy.reset_of(s) == 9000.0                       # 两个都见底：等晚的那个
    assert policy.reset_of(None) is None


def _quiet(monkeypatch):
    async def fake_notify(title, body, level):
        return None
    monkeypatch.setattr(service, "_notify", fake_notify)
    monkeypatch.setattr(service, "_refresh_quota_panel", lambda pid: None)


def test_switch_after_limit_picks_spare_and_marks_the_empty_one(home, monkeypatch):
    _set_live(home, A, "a1", "a@example.com")
    a = _add_slot(A, "a0", "a@example.com")
    b = _add_slot(B, "b1", "b@example.com")
    c = _add_slot(C, "c1", "c@example.com")
    quotas = {str(vault.slot("claude", b.id)): _snap(20, 30), str(vault.slot("claude", c.id)): _snap(80, 70)}

    async def fake_quota(self, binary, slot):
        snap = quotas.get(str(slot)) or _snap(0, 50)
        return Snapshot("claude", "Claude Code", windows=[Window(w["key"], w["label"], w["used_pct"]) for w in snap["windows"]])

    async def ok(self, binary):
        return ""
    monkeypatch.setattr(ClaudeAccounts, "quota", fake_quota)
    monkeypatch.setattr(ClaudeAccounts, "verify_live", ok)
    monkeypatch.setattr(registry, "binary_of", lambda pid: "/bin/claude")
    _quiet(monkeypatch)
    resume.install()
    rec = _run(limits.recover("claude", time.time() + 1800))
    assert rec.action == "switched" and _live_uid(home) == C
    assert vault.get("claude", a.id).extra.get("limited_until")
    # 两分钟内又有一个活撞上来（同一次见底）：不再换，直接用刚换上的
    rec2 = _run(limits.recover("claude", None))
    assert rec2.action == "switched" and _live_uid(home) == C


def test_recover_waits_when_no_spare_and_can_be_turned_off(home, monkeypatch):
    _set_live(home, A, "a1", "a@example.com")
    _quiet(monkeypatch)
    monkeypatch.setattr(registry, "binary_of", lambda pid: "/bin/claude")
    resume.install()
    until = time.time() + 900
    rec = _run(limits.recover("claude", until))
    assert rec.action == "wait" and rec.until == until
    service.save_settings(resume=False)
    assert _run(limits.recover("claude", until)).action == "none"


def test_transient_rate_limit_from_terminal_does_not_switch(home, monkeypatch):
    called = []

    async def rec(agent, resets):
        called.append(agent)
        return limits.Recovery("switched", "x")
    monkeypatch.setattr(resume, "recover", rec)
    ans = _run(resume.handle_hit({"provider": "claude", "detail": "API Error: Rate limit reached"}))
    assert ans["action"] == "none" and not called
    ans = _run(resume.handle_hit({"provider": "claude", "detail": "You've hit your session limit · resets 3pm"}))
    assert ans["action"] == "switched" and called == ["claude"]


# ── 终端会话的钩子 ───────────────────────────────────────────────────────────

def test_claude_hook_install_keeps_other_settings_and_removes_cleanly(home):
    path = home / ".claude" / "settings.json"
    other = {"type": "command", "command": "notify-send done"}
    path.write_text(json.dumps({"model": "opus", "hooks": {
        "Stop": [{"hooks": [other]}], "StopFailure": [{"matcher": "*", "hooks": [other]}]}}))
    a = ClaudeAccounts()
    assert a.hook_state(resume.HOOK_FILE) is False
    a.hook_install("/py /x/limit_hook.py /hits claude", resume.HOOK_FILE)
    a.hook_install("/py /x/limit_hook.py /hits claude", resume.HOOK_FILE)       # 装两次也只有一条
    data = json.loads(path.read_text())
    assert data["model"] == "opus" and data["hooks"]["Stop"] == [{"hooks": [other]}]
    ours = [h for g in data["hooks"]["StopFailure"] for h in g["hooks"] if "limit_hook.py" in h["command"]]
    assert len(ours) == 1 and ours[0]["async"] and ours[0]["asyncRewake"]
    assert a.hook_state(resume.HOOK_FILE) is True
    a.hook_remove(resume.HOOK_FILE)
    data = json.loads(path.read_text())
    assert data["hooks"]["StopFailure"] == [{"matcher": "*", "hooks": [other]}]
    assert a.hook_state(resume.HOOK_FILE) is False


def test_claude_hook_refuses_broken_settings(home):
    (home / ".claude" / "settings.json").write_text("{not json")
    with pytest.raises(ValueError):
        ClaudeAccounts().hook_install("cmd limit_hook.py", resume.HOOK_FILE)
    assert (home / ".claude" / "settings.json").read_text() == "{not json"


def test_codex_has_no_terminal_hook(home):
    assert CodexAccounts().hook_state(resume.HOOK_FILE) is None
    with pytest.raises(Exception):
        service.set_terminal_hook("codex", True)


def _hook(hits: Path, stdin: dict, answer: dict | None, env: dict | None = None) -> subprocess.CompletedProcess:
    script = Path(resume.__file__).with_name("hook_script.py")
    stop = threading.Event()

    def answer_it():
        while not stop.is_set():
            for req in hits.glob("*.req"):
                if answer is not None:
                    req.with_suffix(".ans").write_text(json.dumps(answer))
                req.unlink()
            time.sleep(0.05)
    t = threading.Thread(target=answer_it)
    t.start()
    try:
        full = {k: v for k, v in os.environ.items() if k != "IVYEA_OPS_TASK"}
        full.update(env or {})
        return subprocess.run([sys.executable, str(script), str(hits), "claude"], input=json.dumps(stdin),
                              capture_output=True, text=True, timeout=30, env=full)
    finally:
        stop.set()
        t.join()


def test_hook_script_wakes_session_after_switch(tmp_path):
    hits = tmp_path / "hits"
    hits.mkdir()
    r = _hook(hits, {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": "s"},
              {"action": "switched", "note": "已换到二号"})
    assert r.returncode == 2 and "已换到二号" in r.stderr and "接着做" in r.stderr


def test_hook_script_sleeps_until_reset_then_wakes(tmp_path):
    hits = tmp_path / "hits"
    hits.mkdir()
    r = _hook(hits, {"error": "rate_limit"}, {"action": "wait", "note": "等", "until": time.time() - 89})
    assert r.returncode == 2 and "已经重置" in r.stderr


def test_hook_script_stays_quiet_otherwise(tmp_path):
    hits = tmp_path / "hits"
    hits.mkdir()
    assert _hook(hits, {"error": "rate_limit"}, {"action": "none"}).returncode == 0
    assert _hook(hits, {"error": "server_error"}, {"action": "switched"}).returncode == 0
    # ops 自己起的进程：一律不管（ops 当场处理）
    r = _hook(hits, {"error": "rate_limit"}, {"action": "switched"}, env={"IVYEA_OPS_TASK": "1"})
    assert r.returncode == 0 and not list(hits.glob("*"))


def test_hits_are_answered_through_files(home, monkeypatch):
    async def fake_handle(req):
        return {"action": "switched", "note": f"ok {req['provider']}"}
    monkeypatch.setattr(resume, "handle_hit", fake_handle)
    d = resume.hits_dir()
    (d / "x.req").write_text(json.dumps({"provider": "claude", "at": time.time()}))
    (d / "old.req").write_text(json.dumps({"provider": "claude", "at": time.time() - 3600}))
    _run(resume._process_hits())
    assert json.loads((d / "x.ans").read_text())["note"] == "ok claude"
    assert not (d / "old.ans").exists() and not list(d.glob("*.req"))
    if os.name != "nt":                         # Windows 没有这套权限位
        assert oct(d.stat().st_mode & 0o777) == "0o700"


# ── Codex 账号 ───────────────────────────────────────────────────────────────

def _jwt(claims: dict) -> str:
    def b64(o):
        return base64.urlsafe_b64encode(json.dumps(o).encode()).decode().rstrip("=")
    return f"{b64({'alg': 'none'})}.{b64(claims)}.sig"


def _codex_auth(user: str, workspace: str, email: str, tag: str) -> dict:
    claims = {"email": email, "https://api.openai.com/auth": {"chatgpt_user_id": user, "chatgpt_account_id": workspace,
                                                              "chatgpt_plan_type": "plus"}}
    return {"auth_mode": "chatgpt", "OPENAI_API_KEY": None,
            "tokens": {"id_token": _jwt(claims), "access_token": f"at-{tag}", "refresh_token": f"rt-{tag}",
                       "account_id": workspace}}


def test_codex_identity_tells_team_members_apart(home):
    (home / ".codex").mkdir()
    (home / ".codex" / "auth.json").write_text(json.dumps(_codex_auth("user-1", "ws-team", "a@x.com", "1")))
    a = CodexAccounts()
    ident = a.live_identity()
    assert ident.uid == "user-1:ws-team" and ident.email == "a@x.com"
    slot = home / "slot"
    slot.mkdir()
    (slot / "auth.json").write_text(json.dumps(_codex_auth("user-2", "ws-team", "b@x.com", "2")))
    assert a.slot_identity(slot).uid != ident.uid               # 同一个 Team 工作区的另一个人
    (home / ".codex" / "auth.json").write_text(json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-x"}))
    assert a.live_identity() is None                             # API Key 不是订阅账号


def test_codex_install_and_capture_only_touch_auth_json(home):
    live = home / ".codex"
    live.mkdir()
    (live / "auth.json").write_text(json.dumps(_codex_auth("u1", "w1", "a@x.com", "1")))
    (live / "history.jsonl").write_text("keep me")
    slot = home / "slot"
    slot.mkdir()
    (slot / "auth.json").write_text(json.dumps(_codex_auth("u2", "w2", "b@x.com", "2")))
    a = CodexAccounts()
    back = home / "back"
    a.capture(back)
    a.install(slot)
    assert a.live_identity().uid == "u2:w2" and (live / "history.jsonl").read_text() == "keep me"
    assert a.slot_identity(back).uid == "u1:w1"


def test_codex_device_login_output_is_parsed():
    out = ("Welcome to Codex [v0.177.4]\n\nFollow these steps to sign in with ChatGPT using device code authorization:\n\n"
           "1. Open this link in your browser and sign in to your account\n   https://auth.openai.com/codex/device\n\n"
           "2. Enter this one-time code (expires in 15 minutes)\n   3H8O-7X9YU\n")
    assert CodexAccounts().parse_login(out) == {"url": "https://auth.openai.com/codex/device", "user_code": "3H8O-7X9YU"}
    assert CodexAccounts().parse_login(out.split("2.")[0]) is None      # 码还没打印出来


def test_codex_device_login_colored_output_is_parsed():
    # 0.177.4 真实输出：不认 NO_COLOR，链接和码两边粘着颜色码（2026-12-15 用户点「添加账号」报「没拿到登录链接」）
    from app.services.cli_accounts.login import plain
    out = ("Follow these steps to sign in with ChatGPT using device code authorization:\n\n"
           "1. Open this link in your browser and sign in to your account\n   \x1b[94mhttps://auth.openai.com/codex/device\x1b[0m\n\n"
           "2. Enter this one-time code \x1b[90m(expires in 15 minutes)\x1b[0m\n   \x1b[94m4B8T-L9LS6\x1b[0m\n\n"
           "\x1b[90mContinue only if you started this login in Codex.\x1b[0m\n")
    assert CodexAccounts().parse_login(plain(out)) == {"url": "https://auth.openai.com/codex/device", "user_code": "4B8T-L9LS6"}


FAKE_CODEX = '''#!{py}
import json, os, sys, time
d = os.environ["CODEX_HOME"]
print("1. Open this link in your browser and sign in to your account")
print("   \x1b[94mhttps://auth.openai.com/codex/device\x1b[0m")
print("2. Enter this one-time code \x1b[90m(expires in 15 minutes)\x1b[0m")
print("   \x1b[94mAB12-CD34E\x1b[0m", flush=True)
time.sleep(0.6)
json.dump({auth}, open(os.path.join(d, "auth.json"), "w"))
print("Successfully logged in")
'''


@pytest.mark.skipif(os.name == "nt", reason="假命令行用 shebang 脚本")
def test_codex_device_login_polls_until_done_and_takes_over_when_logged_out(home, tmp_path, monkeypatch):
    p = tmp_path / "bin" / "codex"
    p.parent.mkdir()
    p.write_text(FAKE_CODEX.format(py=sys.executable, auth=repr(_codex_auth("u9", "w9", "new@x.com", "9"))))
    p.chmod(0o755)
    monkeypatch.setattr(registry, "binary_of", lambda pid: str(p))

    async def fake_quota(self, binary, slot):
        return Snapshot("codex", "Codex", windows=[Window("session", "s", 5)])
    monkeypatch.setattr(CodexAccounts, "quota", fake_quota)
    _quiet(monkeypatch)
    from app.services.cli_accounts import login as login_mod
    monkeypatch.setattr(login_mod, "POLL_WAIT_S", 0.2)

    async def go():
        started = await service.login_start("codex")
        assert started["kind"] == "device" and started["user_code"] == "AB12-CD34E" and "设备码" in started["hint"]
        for _ in range(40):
            out = await service.login_finish(started["login_id"], "", provider="codex")
            if not out.get("pending"):
                return out
        raise AssertionError("一直没登录完")
    out = _run(go())
    prov = next(x for x in out["providers"] if x["id"] == "codex")
    assert len(prov["accounts"]) == 1 and prov["accounts"][0]["active"]
    # 原来没登录：刚加的号直接生效
    assert CodexAccounts().live_identity().uid == "u9:w9"


def test_hook_loop_recognizes_its_hook_even_after_python_path_changes(home):
    # 装的时候是旧路径的 python（升级 / 换解释器后命令会变）：只要是 ops 的钩子脚本就该认出来、接着处理请求
    ClaudeAccounts().hook_install("/old/python /old/data/hooks/limit_hook.py /old/_hits claude", resume.HOOK_FILE)
    assert resume._any_hook_on()
    resume.refresh_installed()                     # 换成当前的命令，旧的那条不留
    data = json.loads((home / ".claude" / "settings.json").read_text())
    (cmd,) = [h["command"] for g in data["hooks"]["StopFailure"] for h in g["hooks"]]
    assert "/old/" not in cmd and sys.executable in cmd
    ClaudeAccounts().hook_remove(resume.HOOK_FILE)
    assert not resume._any_hook_on()
