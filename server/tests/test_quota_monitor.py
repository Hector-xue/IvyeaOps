"""AI 命令行额度监控（services/quota）。解析用的是 2026-12-09 本机各家命令行的真实回答。"""
from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.services.quota import proc, registry, service
from app.services.quota.model import Snapshot, Window, failure, mask_account
from app.services.quota.providers import antigravity, claude, codex, grok

LA = ZoneInfo("America/Los_Angeles")
CLAUDE_TEXT = (
    "You are currently using your subscription to power your Claude Code usage\n\n"
    "Current session: 99% used · resets Dec 9, 8:29pm (America/Los_Angeles)\n"
    "Current week (all models): 54% used · resets Dec 15, 7:59am (America/Los_Angeles)\n"
    "Current week (Sonnet only): 12% used · resets Dec 15, 8am (America/Los_Angeles)\n\n"
    "What's contributing to your usage?\nLast 24h · 1466 requests · 17 sessions\n  82%  Start fresh ... 50% used"
)


def _la(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=LA).timestamp()


def test_claude_usage_text():
    now = _la(2026, 12, 9, 18, 0)
    ws = claude.parse_usage(CLAUDE_TEXT, now)
    assert [(w.key, w.used_pct) for w in ws] == [("session", 99.0), ("weekly", 54.0), ("weekly:sonnet only", 12.0)]
    assert ws[0].resets_at == _la(2026, 12, 9, 20, 29)
    assert ws[1].resets_at == _la(2026, 12, 15, 7, 59) and ws[2].resets_at == _la(2026, 12, 15, 8, 0)
    assert ws[0].left_pct == 1.0 and ws[2].label == "本周 · Sonnet only"


# 2026-12-13 本机 claude 2.1.346 的真实回答：used 和 resets 之间多了一段进度
CLAUDE_TEXT_2_1_346 = (
    "You are currently using your subscription to power your Claude Code usage\n\n"
    "Current session: 2% used · 9m of 5h · resets Dec 13, 11:10pm (America/Los_Angeles)\n"
    "Current week (all models): 97% used · day 6 of 7 · resets Dec 15, 8am (America/Los_Angeles)\n\n"
    "What's contributing to your usage?\nApproximate · sessions on this machine only · shares overlap\n\n"
    "Last 7d · 3910 requests · 22 sessions\n  84%  Start fresh when you switch tasks · run /clear"
)


def test_claude_usage_text_with_progress_segment():
    now = _la(2026, 12, 13, 18, 0)
    ws = claude.parse_usage(CLAUDE_TEXT_2_1_346, now)
    assert [(w.key, w.used_pct) for w in ws] == [("session", 2.0), ("weekly", 97.0)]
    assert ws[0].resets_at == _la(2026, 12, 13, 23, 10)
    assert ws[1].resets_at == _la(2026, 12, 15, 8, 0)


def test_claude_usage_line_without_reset():
    (w,) = claude.parse_usage("Current session: 40% used · 1h of 5h", _la(2026, 12, 13, 18, 0))
    assert w.used_pct == 40.0 and w.resets_at is None


def test_claude_reset_phrases():
    now = _la(2026, 12, 30, 22, 0)
    assert claude.parse_reset("Jan 2, 9am (America/Los_Angeles)", now) == _la(2027, 1, 2, 9)     # 跨年
    assert claude.parse_reset("1:30am (America/Los_Angeles)", now) == _la(2026, 12, 31, 1, 30)   # 只有时间 = 明天
    assert claude.parse_reset("in 2h 15m", now) == now + 2 * 3600 + 15 * 60
    assert claude.parse_reset("someday", now) is None


def test_codex_limits():
    one = {"rateLimits": {"limitId": "codex", "primary": {"usedPercent": 12.3, "windowDurationMins": 300, "resetsAt": 1800000000},
                          "secondary": {"usedPercent": 41, "windowDurationMins": 10080, "resetsAt": 1800300000}}}
    ws = codex.parse_limits(one)
    assert [(w.key, w.label, w.used_pct, w.resets_at) for w in ws] == [
        ("session", "当前会话（5 小时）", 12.3, 1800000000.0), ("weekly", "本周", 41.0, 1800300000.0)]
    many = {"rateLimits": None, "rateLimitsByLimitId": {
        "codex": {"primary": {"usedPercent": 5, "windowDurationMins": 300}},
        "gpt_spark": {"limitName": "Spark", "secondary": {"usedPercent": 30, "windowDurationMins": 10080}}}}
    assert [(w.key, w.scope) for w in codex.parse_limits(many)] == [("session", ""), ("weekly:spark", "Spark")]
    assert codex.parse_limits({"rateLimits": None, "rateLimitsByLimitId": {}}) == []


def test_antigravity_usage_json():
    data = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": [{
        "name": "Gemini Models", "description": "Models within this group: Gemini 4 Hydrogen",
        "buckets": [{"id": "gemini-weekly", "name": "Weekly Limit Remaining", "window": "weekly",
                     "remaining_fraction": 0.4510703980922699, "reset_time": "2026-12-16T11:46:40Z"}]}]}}}
    (w,) = antigravity.parse_usage(data)
    assert w.key == "weekly:gemini models" and w.label == "本周 · Gemini Models" and w.scope == "Gemini 4 Hydrogen"
    assert w.used_pct == 54.89 and w.resets_at == datetime(2026, 12, 16, 11, 46, 40, tzinfo=ZoneInfo("UTC")).timestamp()


def test_grok_billing():
    w = grok.parse_billing({"config": {"creditUsagePercent": 34.5, "currentPeriod": {
        "type": "USAGE_PERIOD_TYPE_WEEKLY", "start": "2026-11-28T09:00:00+00:00", "end": "2026-12-05T09:00:00+00:00"}}})
    assert (w.key, w.used_pct) == ("weekly", 34.5)
    assert grok.parse_billing({"config": {"currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY", "end": "2026-12-05T09:00:00Z"}}}).used_pct == 0.0
    assert grok.parse_billing({"config": {}}) is None


def test_failure_and_mask():
    f = failure("codex", "Codex", "auth_expired", login="codex login", raw="401")
    assert f.status == "error" and f.error == "Codex 的登录失效了" and "codex login" in f.next_step
    assert mask_account("hector@gmail.com") == "he***@gmail.com" and mask_account("Org") == "Org"


def test_rpc_soft_timeout_and_order(tmp_path, monkeypatch):
    """假命令行：id 1 回、id 2 永远不回（像没登录的 grok authenticate）、id 3 回 error。"""
    monkeypatch.setattr(proc, "sandbox", lambda: tmp_path)
    script = (
        "import sys, json\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if m.get('id') == 1: print(json.dumps({'id': 1, 'result': {'ok': True}}), flush=True)\n"
        "    if m.get('id') == 3: print('log line'); print(json.dumps({'id': 3, 'error': {'message': 'Authentication required'}}), flush=True)\n"
    )
    steps = [{"id": 1, "method": "a"}, {"method": "note"}, {"id": 2, "method": "b"}, {"id": 3, "method": "c"}]
    t = time.time()
    got = asyncio.run(proc.rpc(sys.executable, ["-c", script], steps, timeout=10, stop_on_error=False, soft={2: 0.5}))
    assert set(got) == {1, 3} and "error" in got[3] and time.time() - t < 5
    with pytest.raises(proc.RpcTimeout) as e:
        asyncio.run(proc.rpc(sys.executable, ["-c", script], steps, timeout=1.5, stop_on_error=False))
    assert 1 in e.value.got


# ── 服务层 ──────────────────────────────────────────────────────────────────

class _Fake:
    def __init__(self, pid, used, resets=2_000_000_000.0):
        self.id, self.label, self.agent, self.exe, self.login = pid, pid.title(), "", pid, f"{pid} login"
        self.used, self.resets, self.calls = used, resets, 0

    async def fetch(self, binary):
        self.calls += 1
        return Snapshot(self.id, self.label, windows=[Window("weekly", "本周", self.used, self.resets)])


@pytest.fixture()
def svc(tmp_path, monkeypatch):
    from app.core import hub_settings
    store = {"quota_auto_refresh": True, "quota_alert_pct": "20,10,5"}
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(hub_settings, "save", lambda u: store.update(u))
    monkeypatch.setattr(service, "_path", lambda: tmp_path / "state.json")
    monkeypatch.setattr(service, "_state", {"snapshots": {}, "refreshed_at": 0.0, "next_at": 0.0, "alerted": {}, "loaded": False})
    monkeypatch.setattr(service, "_last_manual", 0.0)
    sent = []

    async def fake_notify(title, body, level):
        sent.append((title, level))
    monkeypatch.setattr(service, "_notify", fake_notify)
    fake, gone = _Fake("alpha", 50), _Fake("beta", 0)
    monkeypatch.setattr(registry, "PROVIDERS", {"alpha": fake, "beta": gone})
    monkeypatch.setattr(registry, "binary_of", lambda p: None if p.id == "beta" else "/bin/" + p.id)
    return {"fake": fake, "sent": sent, "store": store, "tmp": tmp_path}


def test_refresh_and_not_installed(svc):
    v = asyncio.run(service.refresh())
    by = {p["id"]: p for p in v["providers"]}
    assert by["alpha"]["status"] == "ok" and by["alpha"]["left_pct"] == 50
    assert by["beta"]["status"] == "error" and by["beta"]["error_kind"] == "not_installed"
    assert (svc["tmp"] / "state.json").exists()


def test_alert_each_threshold_once_per_cycle(svc):
    fake, sent = svc["fake"], svc["sent"]
    fake.used = 85                       # 剩 15% → 20% 档
    asyncio.run(service.refresh())
    assert [lv for _, lv in sent] == ["warn"] and "只剩 15%" in sent[0][0]
    asyncio.run(service.refresh())       # 同一档不重复
    assert len(sent) == 1
    fake.used = 96                       # 剩 4% → 5% 档
    asyncio.run(service.refresh())
    assert sent[-1][1] == "error" and len(sent) == 2
    items = service.inbox_items()
    assert len(items) == 1 and items[0]["kind"] == "quota" and items[0]["level"] == "crit"
    fake.resets += 7 * 86400             # 重置了、用量还高 → 新周期重新提醒
    asyncio.run(service.refresh())
    assert len(sent) == 3
    fake.used = 10                       # 额度回来了：不再提醒，收件箱清空
    asyncio.run(service.refresh())
    assert len(sent) == 3 and service.inbox_items() == [] and service._state["alerted"] == {}


def test_manual_cooldown(svc):
    asyncio.run(service.refresh(manual=True))
    v = asyncio.run(service.refresh(manual=True))
    assert v.get("cooldown", 0) > 0 and svc["fake"].calls == 1


def test_settings_and_thresholds(svc):
    v = service.save_settings(auto=False, alert_pct=[30, 5, 30])
    assert v["auto"] is False and v["thresholds"] == [30, 5] and v["next_at"] == 0
    svc["store"]["quota_alert_pct"] = "abc, 120"
    assert service.thresholds() == [20, 10, 5]
    from app.core.errors import ServiceError
    with pytest.raises(ServiceError):
        service.save_settings(alert_pct=[0, 100])


def test_backoff_delay():
    import random
    r = random.Random(1)
    assert 20 * 60 <= service.next_delay_s(0, r) <= 40 * 60
    assert service.next_delay_s(10, r) == 150 * 60


def test_every_provider_follows_protocol():
    from app.services.quota.providers.base import QuotaProvider
    for p in registry.PROVIDERS.values():
        assert isinstance(p, QuotaProvider) and p.login and p.label
