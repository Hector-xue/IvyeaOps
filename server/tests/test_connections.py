"""连接中心（系统配置首屏的连接卡）。

钉住的是出错时用户看不出来的那几条：
  * 报错一律归到 KIND_LABEL 里的某一类，并且每类都有「下一步」—— 不允许只给一句「失败」；
  * 报错原文里夹带的 key（MCP 地址的查询串）不能落盘、不能回给前端；
  * 打开页面只读缓存、不出网；过期的在后台补查，同一张卡同时只查一次；
  * 多个数据源里有一家能用就算连上，坏掉的那家要写明；
  * 只配了群机器人的飞书，浅查不发消息（每小时一条会被骂）；
  * 领星的连接结果以「活的」那份为准（每次真换令牌都会记），比缓存新就覆盖。
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.core import hub_settings as hs
from app.core import secret_env
from app.core.config import settings
from app.main import app  # 先于任何 asyncio.run 导入：app 里有模块级 asyncio.Lock，py3.9 下
#                            asyncio.run 关掉循环之后再首次导入会报 no current event loop
from app.services import connections as conn


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    # 每个测试一个空的 data 目录、不读开发机环境变量里的真凭据。
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(secret_env, "get", lambda name, default="": default)
    # py3.9：别的测试文件 asyncio.run 之后当前线程没有事件循环了，而有几个模块在**首次导入**时
    # 建 asyncio.Lock（要 get_event_loop）。补一个，让这个文件和测试顺序无关。
    asyncio.set_event_loop(asyncio.new_event_loop())
    conn._bg_running.clear()
    yield
    conn._bg_running.clear()


# ── 失败分型 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,kind", [
    ("令牌接口错误 2001013: authentication failed", "auth"),
    ("鉴权失败 (HTTP 401)，检查密钥是否过期或额度耗尽", "auth"),
    ("密钥不合法（卖家精灵 MCP 拒绝该 key）", "auth"),
    ("request ip not in whitelist", "permission"),
    ("飞书拒绝：code=99991672 Access denied", "permission"),
    ("HTTP 402: Insufficient balance", "quota"),
    ("HTTP 429 Too Many Requests", "ratelimit"),
    ("ConnectError: [Errno 111] Connection refused", "network"),
    ("超时（>20.0s）", "network"),
    ('HTTP 400: {"error":{"message":"deepseek-flash is not a valid model ID","code":400}}', "model"),
    ("Error code: 404 - model_not_found", "model"),
    ("模型回了空内容", "other"),
])
def test_classify(text, kind):
    assert conn.classify(text) == kind


def test_every_failure_has_a_next_step():
    for cid in conn.IDS:
        for kind in conn.KIND_LABEL:
            assert conn.next_step(cid, kind), (cid, kind)
    r = conn._fail("lingxing", "令牌接口错误 2001013")
    assert r["ok"] is False and r["kind"] == "auth"
    assert "领星" in r["next"] and r["summary"] == "凭证错误"


def test_secret_in_error_text_is_scrubbed():
    r = conn._fail("market", "POST https://mcp.sorftime.com?key=SECRET123&x=1 failed")
    assert "SECRET123" not in r["detail"]
    assert "key=***" in r["detail"]


# ── 快照：只读本地，不出网 ──────────────────────────────────────────────────

def _boom(*_a, **_kw):
    raise AssertionError("快照不该出网")


def test_snapshot_offline_and_marks_stale(monkeypatch):
    for name in ("_check_ai", "_check_lingxing", "_check_amazon", "_check_market", "_check_feishu"):
        monkeypatch.setitem(conn._CHECKERS, name.removeprefix("_check_"), _boom)
    snap = conn.snapshot()
    by = {i["id"]: i for i in snap["items"]}
    assert [i["id"] for i in snap["items"]] == list(conn.IDS)
    assert by["market"]["state"] == "off"
    # 飞书 ops 侧空着时要问 agent（凭据可能只配在那边）→ 未检查
    assert by["feishu"]["state"] == "unchecked"
    assert by["market"]["pitch"]
    # ai / amazon 光看本地配置判断不了 → 未检查，并列入后台补查
    assert by["ai"]["state"] == "unchecked" and "ai" in snap["stale"]
    assert "market" not in snap["stale"]

    hs.save({"sorftime_key": "k1"})
    snap = conn.snapshot()
    assert {i["id"]: i for i in snap["items"]}["market"]["state"] == "unchecked"
    assert "market" in snap["stale"]


def test_fresh_result_is_not_stale(monkeypatch):
    hs.save({"sorftime_key": "k1"})
    conn._save_result("market", conn._ok("Sorftime"))
    snap = conn.snapshot()
    item = {i["id"]: i for i in snap["items"]}["market"]
    assert item["state"] == "ok" and item["summary"] == "Sorftime"
    assert "market" not in snap["stale"]


# ── 各连接 ──────────────────────────────────────────────────────────────────

def test_market_partial_success_counts_as_connected(monkeypatch):
    from app.services import settings_test as st

    async def good(_k):
        return {"ok": True, "detail": "密钥有效（12 个工具可用）"}

    async def bad(_k):
        return {"ok": False, "detail": "密钥不合法（卖家精灵 MCP 拒绝该 key）"}

    monkeypatch.setattr(st, "_probe_sorftime", good)
    monkeypatch.setattr(st, "_probe_sellersprite", bad)
    hs.save({"sorftime_key": "a", "sellersprite_key": "b"})
    item = asyncio.run(conn.check("market"))
    assert item["state"] == "ok" and item["summary"] == "Sorftime"
    assert "卖家精灵" in item["detail"] and "凭证错误" in item["detail"]
    assert {s["label"]: s["ok"] for s in item["sources"]} == {"Sorftime": True, "卖家精灵": False}

    monkeypatch.setattr(st, "_probe_sorftime", bad)
    item = asyncio.run(conn.check("market"))
    assert item["state"] == "error" and item["kind"] == "auth" and item["next"]


def test_feishu_configured_only_on_agent_side(monkeypatch):
    """ops 这边空着、凭据只在 IvyeaAgent：巡检审批能用，但服务器告警发不出 —— 要说出来，不能显示「未连接」。"""
    from app.services import ivyea_agent_service as agent

    monkeypatch.setattr(agent, "feishu_status", lambda probe=False: {"app": {"configured": True}})
    item = asyncio.run(conn.check("feishu"))
    assert item["state"] == "ok" and "服务器告警没配" in item["summary"]

    monkeypatch.setattr(agent, "feishu_status", lambda probe=False: {"app": {"configured": False}})
    assert asyncio.run(conn.check("feishu"))["state"] == "off"


def test_feishu_webhook_only_does_not_send(monkeypatch):
    import httpx

    def no_network(*_a, **_kw):
        raise AssertionError("只配了 Webhook 时不该出网")

    monkeypatch.setattr(httpx, "AsyncClient", no_network)
    hs.save({"alert_webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/x"})
    item = asyncio.run(conn.check("feishu", deep=True))
    assert item["state"] == "ok" and "不能点按钮" in item["summary"]


def test_feishu_uses_lark_domain(monkeypatch):
    import httpx

    seen = {}

    class FakeResp:
        status_code = 200

        def json(self):
            return {"code": 0, "tenant_access_token": "t"}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            seen["url"] = url
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    hs.save({"alert_app_id": "cli_x", "alert_app_secret": "s", "alert_feishu_domain": "lark"})
    item = asyncio.run(conn.check("feishu"))
    assert seen["url"].startswith("https://open.larksuite.com/")
    assert item["state"] == "ok" and "还没选群" in item["summary"]


def test_lingxing_live_state_overrides_older_cache(monkeypatch):
    from app.services import lingxing_openapi as lo

    monkeypatch.setattr(lo, "is_configured", lambda: True)
    conn._save_result("lingxing", {**conn._ok("已连接 · 3 个店铺 · 只读", stores=3), "checked_at": 100.0})
    monkeypatch.setattr(lo, "connection_state", lambda: {
        "ok": False, "error": "令牌接口错误 2001013: authentication failed", "checked_at": 200.0, "hint": ""})
    item = {i["id"]: i for i in conn.snapshot()["items"]}["lingxing"]
    assert item["state"] == "error" and item["kind"] == "auth"
    assert item["checked_at"] == 200.0


def test_ai_not_configured_anywhere_is_off(monkeypatch):
    from app.services import ivyea_agent_service as agent

    monkeypatch.setattr(agent, "availability", lambda: {"available": False, "health": None,
                                                        "error": "Connection refused"})
    item = asyncio.run(conn.check("ai"))
    assert item["state"] == "off"

    # ops 这边填过主脑却连不上 agent → 是坏了，不是没配
    hs.save({"ivyea_agent_provider": "deepseek"})
    item = asyncio.run(conn.check("ai"))
    assert item["state"] == "error" and item["kind"] == "network"


def test_ai_shallow_check_reads_agent_model(monkeypatch):
    from app.services import ivyea_agent_service as agent

    monkeypatch.setattr(agent, "availability", lambda: {"available": True, "health": {
        "ok": True, "model": {"provider": "openrouter", "label": "OpenRouter",
                              "model": "deepseek-flash", "key_status": "configured"}}})
    item = asyncio.run(conn.check("ai", deep=False))
    assert item["state"] == "ok" and item["summary"] == "OpenRouter · deepseek-flash"

    monkeypatch.setattr(agent, "availability", lambda: {"available": True, "health": {
        "ok": True, "model": {"provider": "deepseek", "model": "deepseek-chat",
                              "key_status": "missing:DEEPSEEK_API_KEY"}}})
    assert asyncio.run(conn.check("ai", deep=False))["state"] == "off"


def test_checker_crash_becomes_readable_error(monkeypatch):
    async def crash(_deep):
        raise RuntimeError("boom")

    monkeypatch.setitem(conn._CHECKERS, "market", crash)
    hs.save({"sorftime_key": "k"})
    item = asyncio.run(conn.check("market"))
    assert item["state"] == "error" and "boom" in item["detail"] and item["next"]


# ── 接口 ────────────────────────────────────────────────────────────────────

def test_endpoint_background_refresh_runs_once(monkeypatch):
    from app.core import security as sec

    calls = []

    async def fake(deep):
        calls.append(deep)
        await asyncio.sleep(0)
        return conn._ok("Sorftime")

    for cid in conn.IDS:
        monkeypatch.setitem(conn._CHECKERS, cid, fake)
    hs.save({"sorftime_key": "k"})
    app.dependency_overrides[sec.require_user] = lambda: "u"
    try:
        c = TestClient(app)
        body = c.get("/api/connections").json()
        assert [i["id"] for i in body["items"]] == list(conn.IDS)
        # 后台任务在 TestClient 的事件循环里跑，等它一下
        import time
        for _ in range(50):
            if calls and not conn.checking():
                break
            time.sleep(0.02)
        # 后台浅查一定是 deep=False（不花钱、不占配额），且每张卡只查一次
        assert calls and all(d is False for d in calls)
        n = len(calls)
        c.get("/api/connections")   # 刚查完、结果新鲜 → 不再查
        time.sleep(0.1)
        assert len(calls) == n
    finally:
        app.dependency_overrides.pop(sec.require_user, None)


def test_check_endpoint_requires_admin():
    assert TestClient(app).post("/api/connections/market/check").status_code in (401, 403)


def test_check_endpoint_unknown_id(monkeypatch):
    from app.core import security as sec

    app.dependency_overrides[sec.require_admin] = lambda: "admin"
    try:
        assert TestClient(app).post("/api/connections/nope/check").status_code == 404
    finally:
        app.dependency_overrides.pop(sec.require_admin, None)
