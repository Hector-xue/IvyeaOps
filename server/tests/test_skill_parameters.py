"""技能历史、执行入参及只读协议必须保留有效的零值和布尔开关。"""
import asyncio
from types import SimpleNamespace

from app.services import ivyea_agent_service, skill_tools


def test_explicit_zero_and_false_survive_skill_execution(monkeypatch):
    name = "amazon/budget-check"
    params = {"task": "核对支出", "budget": 0, "cap": 0.0, "auto": False,
              "site": "US", "empty": "", "unset": None}
    request = skill_tools.RunToolBody(skill_name=name, params=params)
    captured = []

    def stream(payload):
        captured.append(payload)
        yield "final", {"text": "checked"}

    detail = SimpleNamespace(name=name, frontmatter={}, content_body="独立核算")
    monkeypatch.setattr(skill_tools.skill_repo, "get_skill", lambda *_: detail)
    monkeypatch.setattr(skill_tools.agent_skills, "skill_dir", lambda *_: "")
    monkeypatch.setattr(ivyea_agent_service, "ensure_available", lambda: {"available": True})
    monkeypatch.setattr(ivyea_agent_service, "chat_stream_events", stream)

    async def run():
        return [ev async for ev in skill_tools.run_events(request.skill_name, request.params, "qa")]

    events = asyncio.run(run())
    assert events[-1]["type"] == "done"
    record = skill_tools.get_run(events[-1]["run_id"], name)
    assert record["status"] == "done" and record["output"] == "checked"
    assert record["params"] == params
    payload, = captured
    assert payload["plan_mode"] and not payload["persist"]
    message = payload["message"]
    assert "核对支出" in message and "site: US" in message
    assert "empty:" not in message and "unset:" not in message
    assert "budget: 0" in message and "cap: 0.0" in message and "auto: False" in message


def test_llm_only_text_and_vision_keep_explicit_values(monkeypatch):
    from app.services import ai_synthesis_service
    prompts = []

    async def stream(message, *images):
        prompts.append((message, images))
        yield "fixture", "checked"

    monkeypatch.setattr(ai_synthesis_service, "stream_text", stream)
    monkeypatch.setattr(ai_synthesis_service, "stream_vision", stream)
    image = "data:image/png;base64,fixture"

    async def run():
        for attachment in ({}, {"photo": image}):
            spec = SimpleNamespace(content_body="核对 {{site}}")
            params = {"site": "US", "cap": 0, "auto": False, "empty": "", "unset": None, **attachment}
            assert [p async for p in skill_tools._run_llm_only(spec, params)] == [("fixture", "checked")]

    asyncio.run(run())
    assert [p[1] for p in prompts] == [(), ([image],)]
    for prompt, _ in prompts:
        assert "核对 US" in prompt and "empty:" not in prompt and "unset:" not in prompt
        assert image not in prompt and "cap: 0" in prompt and "auto: False" in prompt
