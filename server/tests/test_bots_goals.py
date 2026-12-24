"""任务台交付给 Bot，执行时开启目标自检，保留原任务权限和独立验收。"""

import asyncio
from types import SimpleNamespace

import pytest

from app.services.agent_backends import cli_stream, ivyea, ivyea_cli, locate
from app.services.agent_backends.protocol import TaskRequest
from app.services.bots import execution, model, prompts, runner, store


def test_tasks_default_to_goal_and_keep_their_permission(monkeypatch):
    calls = []

    async def run(backend, req):
        calls.append(req)
        return SimpleNamespace(text="ok", cost_usd=0, cost_cny=0)

    async def chat(req):
        calls.append(req)
        yield {"kind": "done", "text": "ok"}

    monkeypatch.setattr(runner.limits, "run_task", run)
    monkeypatch.setattr(
        runner, "_engine", lambda bot, system: (SimpleNamespace(id="engine1", chat=chat), system)
    )
    card = model.new_card("取数", accept=["仅查 US"])
    system, prompt = prompts.exec_prompt(model.new_mission("工作单", {}), card, [], workdir=".")
    assert card["goal_mode"] and "目标模式" in system and "仅查 US" in prompt
    for inbox in (None, object()):
        out = asyncio.run(runner.run_agent("bot", system, prompt, cwd=".", write=False, inbox=inbox))
        assert out.engine == "engine1" and out.text == "ok"
    assert len(calls) == 2 and all(req.goal_mode and not req.write for req in calls)


@pytest.mark.parametrize("supported", [True, False])
def test_cli_goal_flag_never_grants_write(monkeypatch, tmp_path, supported):
    calls = []

    class FakeRun:
        returncode = 0
        def __init__(self, agent, label, argv, **kw):
            calls.append(argv)

        async def lines(self):
            yield "结果\n"

    monkeypatch.setattr(locate, "find", lambda *a: "testcmd")
    monkeypatch.setattr(cli_stream, "CliRun", FakeRun)
    monkeypatch.setattr(cli_stream, "build_env", lambda *a: {})
    monkeypatch.setattr(
        ivyea_cli, "chat_help", lambda b: "--permission-mode " + ("--goal" if supported else "--goal-other")
    )
    backend = ivyea.IvyeaBackend()
    asyncio.run(backend.run_task(TaskRequest("hello", cwd=str(tmp_path), goal_mode=True)))
    assert ("--goal" in calls[0]) is supported
    assert "--approve-all" not in calls[0] and "default" in calls[0]


def test_persona_rebinding_cannot_change_executor_at_review(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "root", lambda: tmp_path)
    card = model.new_card("调研", assignee="p-a")
    m = model.new_mission("案例", {})
    m.update(cards=[card], status="running")
    card.update(status="review", executor_engine="old", summary="US")
    store.save(m)
    seen = []

    async def generate(bot, *a, **kw):
        seen.append(bot)
        return '{"pass": true, "reason": "checked"}'

    monkeypatch.setattr(runner, "generate", generate)
    rs = [
        {"id": k, "label": k, "engine": engine, "kind": "agent", "ready": True,
         "caps": {"text": True}, "primary": k == "old"}
        for k, engine in [("old", "old"), ("p-a", "new"), ("new", "new")]
    ]
    asyncio.run(execution._review(m["id"], card["id"], rs))
    assert seen == ["new"]
    saved = store.load(m["id"])["cards"][0]
    assert saved["status"] == "done" and saved["reviews"][-1]["independent"]
