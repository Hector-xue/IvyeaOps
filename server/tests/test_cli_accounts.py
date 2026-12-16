"""AI 命令行多账号（services/cli_accounts，ADR-0073）。

全部在临时 HOME 里造假的 Claude 登录文件；登录流程用一个假的命令行脚本（和 2.1.346 实测的输出一样）。
**任何一条测试都不许碰到真实的 ~/.claude** —— fixture 里先断言路径落在临时目录下。
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from app.core.errors import ServiceError
from app.services.cli_accounts import login, policy, registry, service, switcher, vault
from app.services.cli_accounts.adapters import claude as claude_adapter
from app.services.cli_accounts.adapters import codex as codex_adapter
from app.services.cli_accounts.adapters.claude import ClaudeAccounts
from app.services.cli_accounts.model import Account
from app.services.quota.model import Snapshot, Window

A, B, C = "uuid-aaaa", "uuid-bbbb", "uuid-cccc"


def _creds(uid: str, tag: str) -> dict:
    return {"claudeAiOauth": {"accessToken": f"at-{tag}", "refreshToken": f"rt-{tag}", "expiresAt": 1,
                              "subscriptionType": "pro", "accountUuid": uid}}


def _profile(uid: str, email: str) -> dict:
    return {"accountUuid": uid, "emailAddress": email, "organizationName": "org"}


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    # 硬隔离：适配器认的「当前生效」路径必须在临时目录里
    assert str(claude_adapter.live_dir()).startswith(str(tmp_path))
    assert str(claude_adapter.live_global()).startswith(str(tmp_path))
    assert str(codex_adapter.live_dir()).startswith(str(tmp_path))
    return h


def _set_live(home: Path, uid: str, tag: str, email: str, other_keys: dict | None = None) -> None:
    (home / ".claude" / ".credentials.json").write_text(json.dumps(_creds(uid, tag)))
    cfg = {"numStartups": 7, "projects": {"/root/x": {"history": ["keep me"]}}, **(other_keys or {})}
    cfg["oauthAccount"] = _profile(uid, email)
    (home / ".claude.json").write_text(json.dumps(cfg))


def _live_creds(home: Path) -> dict:
    return json.loads((home / ".claude" / ".credentials.json").read_text())


def _live_cfg(home: Path) -> dict:
    return json.loads((home / ".claude.json").read_text())


def _add_slot(uid: str, tag: str, email: str, name: str = "") -> Account:
    acct = vault.upsert(Account(id=vault.new_id(), provider="claude", uid=uid, email=email, name=name))
    d = vault.slot("claude", acct.id)
    vault.write_json(d / ".credentials.json", _creds(uid, tag))
    vault.write_json(d / ".claude.json", {"oauthAccount": _profile(uid, email)})
    return acct


def _snap(session_left: float, weekly_left: float, extra: list | None = None) -> dict:
    ws = [Window("session", "当前会话", 100 - session_left), Window("weekly", "本周", 100 - weekly_left)]
    return Snapshot("claude", "Claude Code", windows=ws + (extra or [])).to_dict()


# ── policy ───────────────────────────────────────────────────────────────────

def test_usable_left_takes_the_tighter_of_session_and_weekly():
    assert policy.usable_left(_snap(80, 3)) == 3
    assert policy.usable_left(_snap(2, 90)) == 2
    # 只限某个模型的周窗口见底了不算：换个模型还能用
    assert policy.usable_left(_snap(60, 70, [Window("weekly:sonnet only", "本周 · Sonnet", 100)])) == 60
    assert policy.usable_left({"status": "error", "windows": []}) is None
    assert policy.usable_left(None) is None


def test_usable_left_counts_any_whole_account_window_and_falls_back_to_model_groups():
    # Codex 免费版只有一个 30 天窗口（2026-12-15 真实数据，用到 100%）：以前算成「不知道」
    free = Snapshot("codex", "Codex", plan="Free", windows=[Window("d30", "30 天窗口", 100)]).to_dict()
    assert policy.usable_left(free) == 0
    # Antigravity 全按模型分组、没有整号窗口：看最紧的那个
    agy = Snapshot("antigravity", "Antigravity", windows=[Window("weekly:gemini models", "本周 · Gemini", 100),
                                                          Window("weekly:claude models", "本周 · Claude", 20)]).to_dict()
    assert policy.usable_left(agy) == 0


def test_pick_only_when_low_and_a_clearly_better_account_exists():
    assert policy.pick(_snap(50, 50), [("b", _snap(90, 90))], 5) is None          # 还够用，不切
    assert policy.pick(_snap(3, 50), [("b", _snap(90, 90)), ("c", _snap(95, 60))], 5) == "b"
    assert policy.pick(_snap(3, 50), [("b", _snap(12, 90))], 5) is None           # 目标也快见底（≤ 5+10）
    assert policy.pick(None, [("b", _snap(90, 90))], 5) is None                    # 当前读不到，不乱切
    assert policy.pick(_snap(3, 50), [("b", None), ("c", {"status": "error"})], 5) is None


# ── 适配器认账号 ─────────────────────────────────────────────────────────────

def test_live_identity_comes_from_credentials_not_profile(home):
    _set_live(home, A, "a1", "alice@example.com")
    ident = ClaudeAccounts().live_identity()
    assert ident is not None and ident.uid == A and ident.email == "alice@example.com"
    # 资料还是旧号（命令行还没刷新资料）：以凭据为准，邮箱不拿资料里的，免得张冠李戴
    cfg = _live_cfg(home)
    cfg["oauthAccount"] = _profile(B, "bob@example.com")
    (home / ".claude.json").write_text(json.dumps(cfg))
    ident = ClaudeAccounts().live_identity()
    assert ident.uid == A and ident.email == ""


def test_logged_out_is_none(home):
    assert ClaudeAccounts().live_identity() is None


def test_unsupported_on_macos_and_api_key(home, monkeypatch):
    assert ClaudeAccounts().unsupported() == ""
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "钥匙串" in ClaudeAccounts().unsupported()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    assert "ANTHROPIC_API_KEY" in ClaudeAccounts().unsupported()


# ── 切换 ─────────────────────────────────────────────────────────────────────

def _run(coro):
    return asyncio.run(coro)


def test_switch_swaps_login_keeps_history_and_saves_the_old_one(home):
    _set_live(home, A, "a1", "alice@example.com")
    b = _add_slot(B, "b1", "bob@example.com")
    adapter = ClaudeAccounts()
    _run(switcher.switch(adapter, b, None))

    assert _live_creds(home) == _creds(B, "b1")
    cfg = _live_cfg(home)
    assert cfg["oauthAccount"]["accountUuid"] == B
    assert cfg["projects"] == {"/root/x": {"history": ["keep me"]}} and cfg["numStartups"] == 7   # 其余键原样
    # 原来的号收进了库，副本是它当时生效的那份
    a = vault.by_uid("claude", A)
    assert a is not None and a.email == "alice@example.com"
    assert json.loads((vault.slot("claude", a.id) / ".credentials.json").read_text()) == _creds(A, "a1")
    last = vault.last_switch("claude")
    assert last["from"] == a.id and last["to"] == b.id and last["auto"] is False


def test_switch_back_uses_the_refreshed_login(home):
    """用着用着登录续期换新了：切走时要存回新的那份，切回来才不会用作废的旧登录。"""
    _set_live(home, A, "a1", "alice@example.com")
    b = _add_slot(B, "b1", "bob@example.com")
    adapter = ClaudeAccounts()
    _run(switcher.switch(adapter, b, None))
    # B 在用的时候续期了
    (home / ".claude" / ".credentials.json").write_text(json.dumps(_creds(B, "b2")))
    a = vault.by_uid("claude", A)
    _run(switcher.switch(adapter, a, None))
    assert _live_creds(home) == _creds(A, "a1")
    assert json.loads((vault.slot("claude", b.id) / ".credentials.json").read_text()) == _creds(B, "b2")


def test_switch_rolls_back_when_cli_says_not_logged_in(home, monkeypatch):
    _set_live(home, A, "a1", "alice@example.com")
    b = _add_slot(B, "b1", "bob@example.com")
    adapter = ClaudeAccounts()

    async def bad(_binary):
        return "Claude Code 说没登录"
    monkeypatch.setattr(adapter, "verify_live", bad)
    with pytest.raises(ServiceError) as e:
        _run(switcher.switch(adapter, b, "/bin/claude"))
    assert e.value.status_code == 502 and "已恢复原来的账号" in e.value.detail
    assert _live_creds(home) == _creds(A, "a1")
    assert _live_cfg(home)["oauthAccount"]["accountUuid"] == A
    assert vault.last_switch("claude") == {}


def test_switch_refuses_a_broken_slot(home):
    _set_live(home, A, "a1", "alice@example.com")
    b = _add_slot(B, "b1", "bob@example.com")
    (vault.slot("claude", b.id) / ".credentials.json").write_text(json.dumps(_creds(C, "c1")))  # 副本对不上
    with pytest.raises(ServiceError):
        _run(switcher.switch(ClaudeAccounts(), b, None))
    assert _live_creds(home) == _creds(A, "a1")


def test_copy_refuses_half_written_json(home, tmp_path):
    src = tmp_path / "half.json"
    src.write_text('{"claudeAiOauth": {"accessTok')
    with pytest.raises(ValueError):
        vault.copy_json(src, tmp_path / "out.json")
    assert not (tmp_path / "out.json").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="权限位只在 POSIX 上有意义")
def test_vault_files_are_private(home):
    _set_live(home, A, "a1", "alice@example.com")
    b = _add_slot(B, "b1", "bob@example.com")
    _run(switcher.switch(ClaudeAccounts(), b, None))
    a = vault.by_uid("claude", A)
    d = vault.slot("claude", a.id)
    assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(d / ".credentials.json").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(home / ".claude" / ".credentials.json").st_mode) == 0o600


# ── 服务层 ───────────────────────────────────────────────────────────────────

def test_view_without_accounts_copies_nothing(home):
    _set_live(home, A, "a1", "alice@example.com")
    v = service.view()
    p = next(x for x in v["providers"] if x["id"] == "claude")
    assert p["accounts"] == [] and p["live"]["managed"] is False and p["live"]["label"] == "al***@example.com"
    assert not (vault.root() / "claude").exists() or not any((vault.root() / "claude").iterdir())
    assert v["auto_switch"] is False                       # 默认关：老用户和以前一样


def test_view_masks_email_and_marks_active(home):
    _set_live(home, A, "a1", "alice@example.com")
    _add_slot(A, "a0", "alice@example.com")
    _add_slot(B, "b1", "bob@example.com", name="备用号")
    p = next(x for x in service.view()["providers"] if x["id"] == "claude")
    assert [(r["label"], r["active"]) for r in p["accounts"]] == [("al***@example.com", True), ("备用号", False)]
    assert [r["email"] for r in p["accounts"]] == ["al***@example.com", "bo***@example.com"]


def test_remove_active_needs_switch_first(home):
    _set_live(home, A, "a1", "alice@example.com")
    a = _add_slot(A, "a0", "alice@example.com")
    b = _add_slot(B, "b1", "bob@example.com")
    with pytest.raises(ServiceError) as e:
        service.remove("claude", a.id)
    assert e.value.status_code == 409
    service.remove("claude", b.id)
    assert vault.get("claude", b.id) is None and not (vault.provider_dir("claude") / b.id).exists()


def test_refresh_reads_inactive_from_its_own_slot_never_the_active_slot(home, monkeypatch):
    _set_live(home, A, "a1", "alice@example.com")
    a = _add_slot(A, "a0", "alice@example.com")
    b = _add_slot(B, "b1", "bob@example.com")
    calls = []

    async def fake_quota(self, binary, slot):
        calls.append(slot)
        return Snapshot("claude", "Claude Code", windows=[Window("session", "s", 10)])
    monkeypatch.setattr(ClaudeAccounts, "quota", fake_quota)
    monkeypatch.setattr(registry, "binary_of", lambda pid: "/bin/claude")
    _run(service.refresh())
    assert sorted(map(str, calls)) == sorted(["None", str(vault.slot("claude", b.id))])
    assert vault.get("claude", a.id).quota["status"] == "ok"
    # 当前账号的副本被刷新成了生效的那份
    assert json.loads((vault.slot("claude", a.id) / ".credentials.json").read_text()) == _creds(A, "a1")


def test_auto_check_switches_to_the_fullest_account(home, monkeypatch):
    _set_live(home, A, "a1", "alice@example.com")
    a = _add_slot(A, "a0", "alice@example.com")
    b = _add_slot(B, "b1", "bob@example.com")
    c = _add_slot(C, "c1", "carol@example.com")
    vault.update("claude", a.id, quota=_snap(2, 40))
    vault.update("claude", b.id, quota=_snap(60, 70))
    vault.update("claude", c.id, quota=_snap(95, 90))
    monkeypatch.setattr(service, "auto_switch", lambda: True)
    monkeypatch.setattr(registry, "binary_of", lambda pid: None)
    sent = []

    async def fake_notify(title, body, level):
        sent.append(title)
    monkeypatch.setattr(service, "_notify", fake_notify)
    done = _run(service.auto_check())
    assert done == [{"provider": "claude", "to": c.id}]
    assert _live_creds(home) == _creds(C, "c1")
    assert sent and "自动切换" in sent[0]
    # 冷却期内不会再自动切
    vault.update("claude", c.id, quota=_snap(1, 1))
    assert _run(service.auto_check()) == []


def test_auto_check_off_by_default(home):
    _set_live(home, A, "a1", "alice@example.com")
    a = _add_slot(A, "a0", "alice@example.com")
    _add_slot(B, "b1", "bob@example.com")
    vault.update("claude", a.id, quota=_snap(1, 1))
    assert _run(service.auto_check()) == []
    assert _live_creds(home) == _creds(A, "a1")


# ── 网页登录（假命令行，输出照 2.1.346 实测）────────────────────────────────

FAKE_CLI = textwrap.dedent('''\
    #!{py}
    import json, os, sys
    d = os.environ["CLAUDE_CONFIG_DIR"]
    open(os.path.join(d, "where.txt"), "w").write(d)
    print("Opening browser to sign in…")
    print("If the browser didn't open, visit:")
    print("https://claude.ai/oauth/authorize?code=true&client_id=x&state=abc")
    sys.stdout.write("Paste code here if prompted > "); sys.stdout.flush()
    code = sys.stdin.readline().strip()
    if code != "good#state":
        print("Couldn't log in: That code wasn't accepted. It may be incomplete, expired, already used.")
        sys.exit(1)
    json.dump({{"claudeAiOauth": {{"accessToken": "at-new", "refreshToken": "rt-new", "accountUuid": "{uid}"}}}},
              open(os.path.join(d, ".credentials.json"), "w"))
    json.dump({{"oauthAccount": {{"accountUuid": "{uid}", "emailAddress": "new@example.com"}}}},
              open(os.path.join(d, ".claude.json"), "w"))
    print("Login successful.")
''')


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    if os.name == "nt":          # 不能看 sys.platform：home 夹具为了测适配器把它改成了 linux
        pytest.skip("假命令行用 shebang 脚本")
    p = tmp_path / "bin" / "claude"
    p.parent.mkdir()
    p.write_text(FAKE_CLI.format(py=sys.executable, uid=B))
    p.chmod(0o755)
    monkeypatch.setattr(registry, "binary_of", lambda pid: str(p))

    async def fake_quota(self, binary, slot):
        return Snapshot("claude", "Claude Code", windows=[Window("session", "s", 5)], account="ne***@example.com")
    monkeypatch.setattr(ClaudeAccounts, "quota", fake_quota)
    return p


def test_web_login_adds_account_and_adopts_current(home, fake_cli):
    _set_live(home, A, "a1", "alice@example.com")

    async def go():
        started = await service.login_start("claude")
        assert started["url"].startswith("https://claude.ai/oauth/authorize?")
        return await service.login_finish(started["login_id"], "good#state", name="二号")
    out = _run(go())
    p = next(x for x in out["providers"] if x["id"] == "claude")
    labels = {r["label"]: r["active"] for r in p["accounts"]}
    assert labels == {"al***@example.com": True, "二号": False}
    # 当前生效的登录一个字节都没动
    assert _live_creds(home) == _creds(A, "a1")
    b = vault.by_uid("claude", B)
    assert json.loads((vault.slot("claude", b.id) / ".credentials.json").read_text())["claudeAiOauth"]["accessToken"] == "at-new"
    # 临时登录目录清掉了
    assert not any((vault.provider_dir("claude") / "_login").glob("*"))


def test_web_login_wrong_code_says_why(home, fake_cli):
    _set_live(home, A, "a1", "alice@example.com")

    async def go():
        started = await service.login_start("claude")
        with pytest.raises(ServiceError) as e:
            await service.login_finish(started["login_id"], "bad", name="")
        return e.value
    err = _run(go())
    assert err.status_code == 400 and "wasn't accepted" in err.detail
    assert vault.accounts() == []
    assert _live_creds(home) == _creds(A, "a1")


def test_login_runs_in_its_own_dir_not_the_live_one(home, fake_cli):
    _set_live(home, A, "a1", "alice@example.com")

    async def go():
        started = await service.login_start("claude")
        tok = started["login_id"]
        where = (vault.provider_dir("claude") / "_login" / tok / "where.txt")
        for _ in range(50):
            if where.exists():
                break
            await asyncio.sleep(0.05)
        text = where.read_text()
        await login.cancel(tok)
        return text
    where = _run(go())
    assert "_login" in where and str(home) not in where
