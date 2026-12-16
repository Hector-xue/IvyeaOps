"""2026-12-15 一批：全局智能体卡不再挂着上一家的状态、Grok 进全局智能体、Antigravity 多账号、
DeepSeek 余额 + 峰谷、额度列表标「在用」。

**任何一条测试都不许碰到真实的 ~/.gemini / ~/.grok**：用到 HOME 的都在临时目录里，先断言路径落在里面。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

BJ = timezone(timedelta(hours=8))


def _bj(y, mo, d, h, mi=0) -> float:
    return datetime(y, mo, d, h, mi, tzinfo=BJ).timestamp()


# ── 全局智能体卡的缓存：换了一家之后旧结果作废 ─────────────────────────────────────

def test_ai_card_drops_result_cached_for_another_agent(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.services import connections
    from app.services.agent_backends import registry
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(registry, "current_id", lambda: "claude")
    connections._save_result("ai", {"ok": True, "summary": "Antigravity · Gemini", "checked_at": time.time(),
                                    "extra": {"agent": "antigravity"}})
    snap = connections.snapshot()
    ai = next(x for x in snap["items"] if x["id"] == "ai")
    assert ai["state"] == "unchecked" and ai["summary"] == ""
    assert "ai" in snap["stale"]
    # 查的就是现在这家：照旧显示
    connections._save_result("ai", {"ok": True, "summary": "Claude Code · opus", "checked_at": time.time(),
                                    "extra": {"agent": "claude"}})
    ai = next(x for x in connections.snapshot()["items"] if x["id"] == "ai")
    assert ai["state"] == "ok" and ai["summary"] == "Claude Code · opus"
    assert connections.NAMES["ai"] == "全局智能体"


def test_ivyea_detection_declares_its_settings_panel():
    from app.services.agent_backends.protocol import Detection
    assert "settings_panel" in Detection(id="x", label="X").to_dict()
    src = (__import__("pathlib").Path(__file__).resolve().parents[1] / "app/services/agent_backends/ivyea.py").read_text("utf-8")
    assert 'settings_panel="ivyea-agent"' in src
    assert "AI 模型 → 主脑" not in src            # 老位置已经没了，提示不能再指过去


# ── 峰谷 ───────────────────────────────────────────────────────────────────────

def test_tariff_period_follows_deepseek_peak_hours():
    from app.services.quota import tariff
    from app.services.quota.providers.deepseek import TARIFF
    # 2026-12-14 是周一
    peak, until = tariff.period_at(TARIFF, _bj(2026, 12, 14, 10, 30))
    assert peak and until == _bj(2026, 12, 14, 12)
    peak, until = tariff.period_at(TARIFF, _bj(2026, 12, 14, 12, 30))
    assert not peak and until == _bj(2026, 12, 14, 14)
    peak, until = tariff.period_at(TARIFF, _bj(2026, 12, 14, 8, 59))
    assert not peak and until == _bj(2026, 12, 14, 9)
    # 周五 18:00 之后一直空闲到下周一 9:00（周末全天空闲）
    peak, until = tariff.period_at(TARIFF, _bj(2026, 12, 18, 18, 0))
    assert not peak and until == _bj(2026, 12, 21, 9)
    peak, until = tariff.period_at(TARIFF, _bj(2026, 12, 19, 10))
    assert not peak and until == _bj(2026, 12, 21, 9)


# ── DeepSeek 余额 ──────────────────────────────────────────────────────────────

def test_parse_balance_keeps_funded_currencies():
    from app.services.quota.providers.deepseek import parse_balance
    data = {"is_available": True, "balance_infos": [
        {"currency": "USD", "total_balance": "0.00", "granted_balance": "0.00", "topped_up_balance": "0.00"},
        {"currency": "CNY", "total_balance": "3.40", "granted_balance": "0.00", "topped_up_balance": "3.40"}]}
    assert parse_balance(data) == [{"currency": "CNY", "total": 3.4, "granted": 0.0, "topped_up": 3.4}]
    empty = {"balance_infos": [{"currency": "USD", "total_balance": "0"}, {"currency": "CNY", "total_balance": "0"}]}
    assert [b["currency"] for b in parse_balance(empty)] == ["CNY"]


def _settings(monkeypatch, values: dict):
    from app.core import hub_settings
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: values.get(k, d))


def test_api_keys_come_from_slots_that_chose_the_vendor(monkeypatch):
    from app.services.quota import keys
    _settings(monkeypatch, {"ivyea_agent_provider": "deepseek", "ivyea_agent_api_key": "k1",
                            "assistant_provider": "deepseek", "assistant_api_key": "k1",
                            "vision_provider": "siliconflow", "vision_api_key": "kv",
                            "deepseek_api_key": "old"})
    assert keys.api_keys("deepseek") == ["k1", "old"]
    assert keys.api_keys("siliconflow") == ["kv"]
    assert keys.api_keys("openai") == []


def test_deepseek_without_key_is_off(monkeypatch):
    from app.services.quota.providers.deepseek import DeepSeek
    _settings(monkeypatch, {})
    snap = asyncio.run(DeepSeek().fetch(""))
    assert snap.status == "off"


def test_deepseek_skips_dead_key_and_reads_balance(monkeypatch):
    import httpx
    from app.services.quota.providers import deepseek
    _settings(monkeypatch, {"ivyea_agent_provider": "deepseek", "ivyea_agent_api_key": "good",
                            "deepseek_api_key": "dead"})
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        key = req.headers["authorization"].split()[-1]
        seen.append(key)
        if key == "dead":
            return httpx.Response(401, json={"error": "bad"})
        return httpx.Response(200, json={"is_available": True, "balance_infos": [
            {"currency": "CNY", "total_balance": "12.50", "granted_balance": "2.50", "topped_up_balance": "10.00"}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    _settings(monkeypatch, {"ivyea_agent_provider": "deepseek", "ivyea_agent_api_key": "dead",
                            "assistant_provider": "deepseek", "assistant_api_key": "good"})
    snap = asyncio.run(deepseek.DeepSeek().fetch("")).to_dict()
    assert seen == ["dead", "good"]
    assert snap["status"] == "no_quota" and snap["balance"][0]["total"] == 12.5 and snap["balance_ok"] is True
    assert snap["tariff"]["peak"] == [[540, 720], [840, 1080]]

    seen.clear()
    _settings(monkeypatch, {"deepseek_api_key": "dead"})
    snap = asyncio.run(deepseek.DeepSeek().fetch("")).to_dict()
    assert snap["status"] == "error" and snap["error_kind"] == "bad_key"


def test_quota_service_runs_cli_less_provider_and_marks_in_use(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.services.agent_backends import registry as agents
    from app.services.quota import registry, service
    from app.services.quota.model import Snapshot
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(service, "_state", {"snapshots": {}, "refreshed_at": 0.0, "next_at": 0.0,
                                            "alerted": {}, "loaded": True})

    class Api:
        id, label, agent, exe, login = "api", "Api", "", "", ""

        async def fetch(self, binary: str = "") -> Snapshot:
            assert binary == ""
            return Snapshot("api", "Api", status="no_quota", balance=[{"currency": "CNY", "total": 1.0}])

    class Cli:
        id, label, agent, exe, login = "cli", "Cli", "claude", "nope-not-installed", ""

        async def fetch(self, binary: str) -> Snapshot:
            raise AssertionError("没装不该被调")

    monkeypatch.setattr(registry, "PROVIDERS", {"api": Api(), "cli": Cli()})
    monkeypatch.setattr(registry, "binary_of", lambda p: None)
    monkeypatch.setattr(agents, "current_id", lambda: "claude")
    v = asyncio.run(service.refresh())
    rows = {p["id"]: p for p in v["providers"]}
    assert rows["api"]["status"] == "no_quota" and rows["api"]["in_use"] is False
    assert rows["cli"]["error_kind"] == "not_installed" and rows["cli"]["in_use"] is True


# ── Antigravity 多账号 ─────────────────────────────────────────────────────────

@pytest.fixture()
def agy_home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    (h / ".gemini" / "antigravity-cli").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    from app.services.cli_accounts.adapters import antigravity
    assert str(antigravity.live_file()).startswith(str(tmp_path))
    return h


def _agy_token(email: str, tag: str) -> dict:
    return {"token": {"access_token": f"at-{tag}", "token_type": "Bearer", "refresh_token": f"rt-{tag}",
                      "expiry": "2026-12-15T18:36:48-08:00"}, "auth_method": "consumer", "id_token_email": email}


def test_antigravity_accounts_capture_install_and_identity(agy_home, tmp_path):
    from app.services.cli_accounts.adapters.antigravity import TOKEN, AntigravityAccounts, live_file
    a = AntigravityAccounts()
    assert a.unsupported() == ""
    assert a.live_identity() is None
    live_file().write_text(json.dumps(_agy_token("One@Example.com", "1")))
    ident = a.live_identity()
    assert ident and ident.uid == "one@example.com" and ident.email == "One@Example.com"
    s1, s2 = tmp_path / "s1", tmp_path / "s2"
    a.capture(s1)
    assert a.slot_identity(s1).uid == "one@example.com"
    (s2 / TOKEN).parent.mkdir(parents=True)
    (s2 / TOKEN).write_text(json.dumps(_agy_token("two@example.com", "2")))
    a.install(s2)
    assert a.live_identity().uid == "two@example.com"
    assert json.loads(live_file().read_text())["token"]["refresh_token"] == "rt-2"
    env = a.slot_env(s1)
    assert env["HOME"] == str(s1) and env["DBUS_SESSION_BUS_ADDRESS"] == "disabled:"
    url = ("https://accounts.google.com/o/oauth2/auth?access_type=offline&client_id=c&code_challenge=x"
           "&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback&response_type=code&state=s")
    assert a.parse_login(f"Open this URL in a browser to sign in with Google:\n\n  {url}\n\nPaste") == {"url": url}
    assert a.parse_login("Starting…") is None


def test_antigravity_accounts_refuse_keychain_platforms(agy_home, monkeypatch):
    from app.services.cli_accounts.adapters.antigravity import AntigravityAccounts
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "钥匙串" in AntigravityAccounts().unsupported()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/0/bus")
    assert "钥匙串" in AntigravityAccounts().unsupported()        # 有桌面会话、又没有登录文件


def test_antigravity_registered_for_accounts():
    from app.services.cli_accounts import registry
    assert "antigravity" in registry.ids()


def test_antigravity_quota_exhausted_raises_limit_with_reset():
    from app.services.agent_backends import antigravity
    from app.services.agent_backends.protocol import AgentError
    ev = antigravity._Events()
    ev.feed(json.dumps({"event": "result", "result": {"status": "ERROR", "error":
        "Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 9h28m3s."}}))

    class Run:
        stderr, returncode = "", 1

    t0 = time.time()
    with pytest.raises(AgentError) as exc:
        ev.raise_if_failed(Run())
    assert exc.value.kind == "limit"
    assert abs(exc.value.resets_at - (t0 + 9 * 3600 + 28 * 60 + 3)) < 5


# ── Grok ───────────────────────────────────────────────────────────────────────

GROK_LINES = [
    {"type": "system", "subtype": "init", "session_id": "s-1", "model": "grok-4.7"},
    {"type": "thinking", "subtype": "delta", "text": "The"},
    {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "我先读取这张图片。"}]}},
    {"type": "tool_call", "subtype": "started", "call_id": "c1",
     "tool_call": {"readToolCall": {"args": {"path": "/tmp/red.png"}}}},
    {"type": "tool_call", "subtype": "completed", "call_id": "c1",
     "tool_call": {"readToolCall": {"args": {"path": "/tmp/red.png"}, "result": {"success": {}}}}},
    {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "红色"}]}},
    {"type": "result", "subtype": "success", "is_error": False, "result": "我先读取这张图片。红色", "session_id": "s-1"},
]


def test_grok_events_take_last_message_as_answer():
    from app.services.agent_backends.grok import _Events
    ev = _Events()
    deltas = [ev.feed(json.dumps(x)) for x in GROK_LINES]
    # 两条消息之间隔一个空行（流里和 full() 一样），不然「我先读取这张图片。红色」连成一句（ADR-0077）
    assert [d for d in deltas if d] == ["我先读取这张图片。", "\n\n红色"]
    assert ev.ok and ev.session_id == "s-1"
    assert ev.answer() == "红色"
    assert ev.full() == "我先读取这张图片。\n\n红色"
    assert ev.events == [{"type": "tool_use", "name": "read", "input": {"path": "/tmp/red.png"}}]


def test_grok_error_result_raises():
    from app.services.agent_backends.grok import _Events
    from app.services.agent_backends.protocol import AgentError

    class Run:
        stderr, returncode = "", 1

    ev = _Events()
    ev.feed(json.dumps({"type": "result", "subtype": "error", "is_error": True, "result": "You've hit your usage limit"}))
    with pytest.raises(AgentError) as exc:
        ev.raise_if_failed(Run())
    assert exc.value.kind == "limit"
    ev = _Events()
    ev.feed(json.dumps({"type": "result", "subtype": "error", "is_error": True, "result": "Unauthorized: please login"}))
    with pytest.raises(AgentError) as exc:
        ev.raise_if_failed(Run())
    assert exc.value.kind == "unavailable"


def test_grok_is_a_global_agent_and_reads_its_own_config(tmp_path, monkeypatch):
    from app.services.agent_backends import catalog, grok, registry
    from app.services.agent_backends.protocol import SharedServer
    from app.services.quota import registry as quota_registry
    assert "grok" in registry.ids() and catalog.AGENTS["grok"].path_setting == "grok_bin"
    assert quota_registry.get("grok").agent == "grok"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(grok.Path, "home", classmethod(lambda cls: tmp_path))
    assert str(grok._home()).startswith(str(tmp_path))
    (tmp_path / ".grok").mkdir()
    (tmp_path / ".grok" / "config.toml").write_text(
        '[models]\ndefault = "grok-4.7"\n\n[mcp_servers.ivyea-ops]\nurl = "http://127.0.0.1:8001/api/mcp"\n')
    assert grok.own_default_model() == "grok-4.7"
    srv = SharedServer(name="ivyea-ops", url="http://127.0.0.1:8001/api/mcp", token="t")
    assert grok.GrokBackend().shared_status_quick(srv) is True
    assert grok.GrokBackend().shared_status_quick(SharedServer("other", "u", "t")) is False
