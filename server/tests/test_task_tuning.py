"""模型和推理档位只能影响本次调用，配置、账号和权限不随之改变。"""
from __future__ import annotations

import asyncio
import json

import pytest
from pydantic import ValidationError

from app.core.errors import ServiceError
from app.services.agent_backends import claude, codex, tuning
from app.services.agent_backends.protocol import AgentError, TaskRequest, TaskResult, TextRequest
from app.services.agent_console import ChatBody, _chat_payload
from app.services.bots import runner, service, state


def test_chat_defaults_and_difficulty():
    assert "reasoning_effort" not in _chat_payload(ChatBody(message="你好"))
    assert _chat_payload(ChatBody(message="你好", reasoning_effort="high"))["reasoning_effort"] == "high"
    for msg, level in [("提取这段话中的日期", "low"), ("帮我写一份简报", "medium"), ("交叉核对订单", "high")]:
        payload = _chat_payload(ChatBody(message=msg, reasoning_effort="adaptive"))
        assert payload["reasoning_effort"] == "adaptive"
        assert tuning.difficulty(msg, **tuning.chat_signals(payload))[0] == level
    goal = _chat_payload(ChatBody(message="翻译", goal_mode=True, reasoning_effort="adaptive"))
    assert tuning.difficulty(goal["message"], **tuning.chat_signals(goal))[0] == "high"
    with pytest.raises(ValidationError):
        ChatBody(message="你好", reasoning_effort="--unknown")
    with pytest.raises(ServiceError):
        service._clean_patch({"reasoning_effort": "guess"})
    assert service._clean_patch({"reasoning_effort": ""}) == {"reasoning_effort": ""}


def test_codex_catalog_and_per_call_flags(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text('model="main"\nmodel_reasoning_effort="max"\n', encoding="utf-8")

    def row(name, desc, *levels, visibility="list"):
        return {"slug": name, "visibility": visibility, "description": desc,
                "supported_reasoning_levels": [{"effort": v} for v in levels]}

    rows = [row("main", "complex", "high", "low", "max"), row("hidden", "simple tasks", "low", visibility="hide"),
            row("--bad", "simple tasks", "low"), row("old", "previous everyday", "medium"),
            row("quick", "simple tasks", "low"), row("standard", "everyday", "medium")]
    cfg.with_name("models_cache.json").write_text(json.dumps({"models": rows}), encoding="utf-8")
    monkeypatch.setattr(codex, "_config_file", lambda: cfg)
    monkeypatch.setattr(codex, "_model", lambda: "")
    be = codex.CodexBackend()
    options = be.tuning()
    assert options.levels == ("low", "high", "max") and options.default_effort == "max"
    assert set(options.models) == {"main", "old", "quick", "standard"}
    assert tuning.resolve(be, "adaptive", "翻译这段", bot=True)["model"] == "quick"
    assert tuning.resolve(be, "adaptive", "日报", bot=True)["model"] == "standard"
    assert tuning.resolve(be, "adaptive", "翻译这段", bot=True, retry=True)["model"] == ""
    assert tuning.resolve(be, "adaptive", "翻译这段")["model"] == ""
    with pytest.raises(AgentError):
        tuning.resolve(be, "high", "翻译", model="quick")
    with pytest.raises(AgentError):
        tuning.resolve(be, "low", "翻译", model="hidden")
    req = TaskRequest(prompt="任务", model="quick", reasoning_effort="low")
    argv = be._argv("codex", sandbox="read-only", extra=[], cwd=".", req=req)
    assert argv[-5:] == ["-c", 'model_reasoning_effort="low"', "-m", "quick", "-"]
    assert "read-only" in argv
    assert "-c" not in be._argv("codex", sandbox="read-only", extra=[], cwd=".")
    assert be.tuning() == options
    monkeypatch.setattr(codex, "_model", lambda: "main")
    assert not tuning.resolve(be, "adaptive", "翻译", bot=True)["model"]
    cfg.write_text('model_provider="custom"\nmodel="local"\n', encoding="utf-8")
    assert not be.tuning().models and not be.tuning().levels


def test_native_chat_validates_the_selected_model(monkeypatch):
    from app.routers import ivyea_agent as router
    from app.services import ivyea_agent_service as svc
    from fastapi import HTTPException

    calls = []

    def request(method, path, **kwargs):
        calls.append(path)
        levels = list(tuning.BASIC) if "model=provider%3Apro" in path else []
        return {"model": {"model": "pro", "reasoning_levels": levels}}

    monkeypatch.setattr(svc, "request_json", request)
    monkeypatch.setattr(router, "_bridge_base_url", lambda req: "http://test")
    monkeypatch.setattr(router.ivyea_ops_tools, "issue_bridge_token", lambda mode: "test")
    payload = _chat_payload(ChatBody(message="翻译", model="provider:pro", reasoning_effort="adaptive"))
    assert router._with_ops_bridge(payload, None)["reasoning_effort"] == "low"
    assert calls == ["/v1/model?model=provider%3Apro"]
    with pytest.raises(HTTPException) as exc:
        router._with_ops_bridge({"message":"翻译", "reasoning_effort":"high"}, None)
    assert exc.value.status_code == 400


def test_cli_argument_is_scoped(monkeypatch):
    monkeypatch.setattr(claude, "_model", lambda: "my-model")
    be = claude.ClaudeBackend()
    assert "--effort" not in be._base("cli", TextRequest(prompt="a"))
    assert be._base("cli", TaskRequest(prompt="a", reasoning_effort="high"))[-4:] == [
        "--effort", "high", "--model", "my-model"]


def test_bot_priority_and_execution_log(monkeypatch):
    seen, notes = [], []

    class Backend:
        id = "engine"
        label = "Engine"

        def tuning(self, selected="", *, task=False):
            return tuning.Options(tuning.BASIC, "main", {"fast": ("low",)}, "fast")

        async def run_task(self, req):
            seen.append(req)
            return TaskResult("ok")

        async def generate(self, req):
            seen.append(req)
            yield "ok"

    be = Backend()
    monkeypatch.setattr(runner, "_engine", lambda bot, system: (be, system))
    monkeypatch.setattr(state, "event", lambda mid, kind, text, **kw: notes.append((text, kw)))
    mission = {"id": "m", "goal": "制定策略", "reasoning_effort": "adaptive"}

    async def run():
        await runner.generate("bot", "", "plan", mission=mission, stage="拆解")
        for patch in [{}, {"write": True}, {"attempts": 2}, {"deps":["a", "b"]}, {"reasoning_effort":"medium"},
                      {"reasoning_effort":"max"}, {"reasoning_effort":"default"}]:
            card = {"id": "one", "goal": "翻译这个句子", **patch}
            await runner.run_agent("bot", "", "go", cwd="", write=bool(card.get("write")), mission=mission, card=card)
        await runner.run_agent("bot", "", "go", cwd="", write=False, mission={"id":"old"}, card={"id":"one"})

    asyncio.run(run())
    assert [r.reasoning_effort for r in seen] == ["high", "low", "high", "high", "high", "medium", "high", "", ""]
    assert [r.model for r in seen] == ["", "fast"] + [""] * 7
    assert len(notes) == 8 and notes[1][1]["card"] == "one" and "fast" in notes[1][0]
    assert "不支持 max" in notes[-2][0]
    assert "默认" in tuning.resolve(object(), "high", "测试", bot=True)["reason"]
