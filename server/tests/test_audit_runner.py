"""审计执行器（services/audit_runner）：选谁跑、跑、进度、超时 —— 只经协议，不认是哪一家。"""
from __future__ import annotations

import asyncio

import pytest

from app.services import audit_runner
from app.services.agent_backends.protocol import AgentError, Detection, TaskResult


def _dets(monkeypatch, ready: dict[str, bool], default: str = "claude"):
    dets = {i: Detection(id=i, label=i.title(), installed=True, ready=ok, problem="" if ok else f"{i} 坏了")
            for i, ok in ready.items()}
    monkeypatch.setattr(audit_runner.registry, "ids", lambda: list(dets))
    monkeypatch.setattr(audit_runner.registry, "detect", lambda i, fresh=False: dets[audit_runner.registry.normalize(i)])
    monkeypatch.setattr(audit_runner.registry, "detect_all", lambda fresh=False: list(dets.values()))
    monkeypatch.setattr(audit_runner, "audit_default", lambda: default)


def test_auto_uses_the_audit_default_first(monkeypatch):
    _dets(monkeypatch, {"ivyea": True, "claude": True, "codex": True, "hermes": True}, default="claude")
    who, why = audit_runner.resolve("auto")
    assert who is not None and who.agent_id == "claude" and why == ""


def test_auto_falls_back_in_catalog_order_and_never_to_hermes(monkeypatch):
    """首选坏了按目录里的替补顺序找；Hermes / Antigravity 不当替补。"""
    _dets(monkeypatch, {"ivyea": False, "claude": True, "codex": True, "hermes": True}, default="hermes")
    who, _ = audit_runner.resolve("auto")
    # 首选 hermes 本身能用 → 用它（用户自己选的）
    assert who.agent_id == "hermes"
    _dets(monkeypatch, {"ivyea": False, "claude": True, "codex": True, "hermes": False}, default="hermes")
    who, _ = audit_runner.resolve("auto")
    assert who.agent_id == "codex"         # ivyea(1) 坏 → codex(2)
    _dets(monkeypatch, {"ivyea": False, "claude": False, "codex": False, "hermes": True}, default="ivyea")
    who, why = audit_runner.resolve("auto")
    assert who is None and "ivyea 坏了" in why and "codex 坏了" in why


def test_explicit_choice_is_never_swapped(monkeypatch):
    _dets(monkeypatch, {"ivyea": True, "claude": False})
    who, why = audit_runner.resolve("claude")
    assert who is None and "claude 坏了" in why
    with pytest.raises(audit_runner.Unavailable):
        audit_runner.require("claude")
    who, _ = audit_runner.resolve("ivyea-agent")      # 老执行器名照认
    assert who.agent_id == "ivyea" and who.runner == "ivyea-agent"
    assert audit_runner.known("ivyea-agent") and audit_runner.known("auto") and not audit_runner.known("nope")


def test_status_rows_share_the_resolution(monkeypatch):
    _dets(monkeypatch, {"ivyea": False, "claude": True}, default="ivyea")
    rows = audit_runner.status()
    assert rows[0]["name"] == "auto" and rows[0]["auto_resolved_to"] == "claude"
    ivyea = next(r for r in rows if r["name"] == "ivyea-agent")
    assert ivyea["available"] is False and ivyea["reason"] == "ivyea 坏了"


class _Backend:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.cancelled = False

    async def run_task(self, req):
        try:
            return await self.behaviour(req)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


def _run(monkeypatch, tmp_path, behaviour, *, timeout=60.0, cancel=lambda: False):
    backend = _Backend(behaviour)
    monkeypatch.setattr(audit_runner.registry, "get", lambda _id: backend)
    monkeypatch.setattr(audit_runner, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(audit_runner, "_GRACE_SECONDS", 0.0)
    statuses: list[str] = []
    who = audit_runner.Resolved("fake", "假的", "fake")
    plan = audit_runner.Plan(prompt="审计", timeout=timeout)
    coro = audit_runner.run(who, plan, live_log=tmp_path / "out" / "stdout.log",
                            should_cancel=cancel, on_status=statuses.append)
    return backend, statuses, coro


def test_run_streams_text_into_the_live_log_and_reports_steps(monkeypatch, tmp_path):
    async def work(req):
        req.on_progress("text", "第一段")
        req.on_progress("step", "正在调用 product_detail…")
        await asyncio.sleep(0.1)
        req.on_progress("text", "第二段")
        return TaskResult(text="完整正文", session_id="s1", cost_cny=0.5, events=[{"type": "text"}])

    _, statuses, coro = _run(monkeypatch, tmp_path, work)
    out = asyncio.run(coro)
    assert out.text == "完整正文" and out.session_id == "s1" and out.cost_cny == 0.5
    assert (tmp_path / "out" / "stdout.log").read_text(encoding="utf-8") == "第一段第二段"
    assert "正在调用 product_detail…" in statuses


def test_run_cancel_cancels_the_adapter(monkeypatch, tmp_path):
    flag = {"stop": False}

    async def work(req):
        flag["stop"] = True
        await asyncio.sleep(60)

    backend, _, coro = _run(monkeypatch, tmp_path, work, cancel=lambda: flag["stop"])
    with pytest.raises(audit_runner.Cancelled):
        asyncio.run(asyncio.wait_for(coro, timeout=10))
    assert backend.cancelled                 # 适配器收到了取消（它负责杀进程 / 叫 serve 停）


def test_run_hard_timeout_stops_the_adapter(monkeypatch, tmp_path):
    async def work(req):
        await asyncio.sleep(60)

    backend, _, coro = _run(monkeypatch, tmp_path, work, timeout=0.1)
    with pytest.raises(AgentError) as ei:
        asyncio.run(asyncio.wait_for(coro, timeout=10))
    assert ei.value.kind == "timeout" and backend.cancelled


def test_adapter_error_passes_through(monkeypatch, tmp_path):
    async def work(req):
        raise AgentError("fake", "没登录", kind="unavailable")

    _, _, coro = _run(monkeypatch, tmp_path, work)
    with pytest.raises(AgentError, match="没登录"):
        asyncio.run(coro)
