"""A partial stream cannot complete a skill or a saved run."""
import asyncio
from types import SimpleNamespace

import pytest

from app.services import ivyea_agent_service, skill_tools, skill_runs


@pytest.mark.parametrize(("tail", "done"), [
    ([], False),
    ([("cancelled", {})], False),
    ([("error", {"detail": "refused"})], False),
    ([("final", {"pending": True})], False),
    ([("final", {"ok": False})], False),
    ([("final", {"readonly_blocked": True})], False),
    ([("step", {"id": "1", "status": "error"}), ("final", {"text": "ok"})], False),
    ([("step", {"id": "1", "name": "mcp_call_tool", "status": "ok"}), ("final", {})], False),
    ([("step", {"id": "1", "status": "running"}), ("final", {})], False),
    ([("final", {"text": "part"}), ("cancelled", {})], False),
    ([("final", {}), ("final", {"text": "ok"})], False),
    ([("final", {})], True),
    ([("step", {"id": "1", "status": "running"}),
      ("step", {"id": "1", "status": "ok"}), ("final", {"text": "part"})], True),
])
def test_skill_terminal_and_saved_state(tmp_path, monkeypatch, tail, done):
    name = "custom/qa"
    monkeypatch.setattr(skill_runs, "STUDIO_ROOT", tmp_path)
    detail = SimpleNamespace(name=name, frontmatter={}, content_body="synthetic")
    monkeypatch.setattr(skill_tools.skill_repo, "get_skill", lambda *_: detail)
    monkeypatch.setattr(skill_tools.agent_skills, "skill_dir", lambda *_: "")
    monkeypatch.setattr(ivyea_agent_service, "ensure_available", lambda: {"available": True})
    calls = []

    def stream(payload):
        calls.append(payload)
        yield "token", {"text": "part"}
        yield from tail

    monkeypatch.setattr(ivyea_agent_service, "chat_stream_events", stream)

    async def run():
        return [ev async for ev in skill_tools.run_events(name, {}, "qa")]

    events = asyncio.run(run())
    row, = skill_tools.list_runs(name)
    assert len(calls) == 1 and calls[0]["plan_mode"] is True
    assert [e["type"] for e in events] == ["phase", "token", "done" if done else "error"]
    assert row["status"] == ("done" if done else "error")
    assert row["preview"] == "part" and bool(row["error"]) is not done
    if done:
        assert events[-1]["run_id"] == row["id"]
    else:
        assert row["error"] == events[-1]["detail"]
