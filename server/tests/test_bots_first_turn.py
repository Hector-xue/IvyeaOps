"""从总管入口到模型适配。只使用临时目录、合成模型和结构化回执。"""
import asyncio
import json

import pytest

from app.core.errors import ServiceError
from app.services.agent_backends import codex, tuning
from app.services.agent_backends.protocol import AgentError
from app.services.bots import manager, manager_research, manager_steps, roster, runner, service, state, store, scheduler

OWNER = {"id": "admin", "email": "demo@example.test", "role": "admin"}
QUESTION = "Orca 是怎么实现多台电脑协同的，IvyeaOps 是否可行？"
TEAM = [{"id": name, "label": name, "kind": "agent", "ready": True, "primary": name == "main",
         "caps": {"tools": True, "text": True, "isolated_text": True, "public_research": name == "main"}}
        for name in ("peer", "main")]


@pytest.fixture
def models(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "root", lambda: tmp_path)
    monkeypatch.setattr(roster, "build", lambda: TEAM)
    monkeypatch.setattr(runner, "all_live_caps", lambda: {})
    calls = []

    async def generate(bot, system, prompt, **kwargs):
        calls.append((bot, prompt))
        return json.dumps({"reply": "请看可行性比较", "proposal": {"invalid": "忽略意外提案"}})

    monkeypatch.setattr(runner, "generate", generate)
    return calls


async def create(**options):
    return await service.create_manager(OWNER, goal=QUESTION, attachments=[], workspace="",
                                        reasoning_effort="adaptive", leader=options.pop("leader", ""),
                                        executor="", **options)


def test_consultation_sees_sources_and_honors_model(models, monkeypatch):
    terms = []

    async def search(m, query):
        terms.append(query)
        return "公开内容 https://example.org/guide"

    monkeypatch.setattr(runner, "public_research", search)

    async def scenario():
        for fields in [{"public_query": "leak"}, {"public_query": "a@example.org", "public_research": True},
                       {"public_query": "x", "leader": "peer", "public_research": True}]:
            with pytest.raises(ServiceError):
                await create(**fields)
        m = await create(public_query="mobile workspace", public_research=True)
        mid = m["id"]
        assert service.summary(store.load(mid))["manager_busy"]
        await manager._talks[mid]
        result = store.load(mid)
        assert result["manager"]["leader_source"] == "global"
        assert result["manager"]["leader"] == "main"
        assert terms == ["mobile workspace"]
        assert not result["cards"] and result["manager"]["proposal"] is None and not result["error"]
        assert not service.summary(result)["manager_busy"] and service.summary(result)["manager_discussion"]
        assert "https://orca.dev/docs/mobile" in models[0][1] and "example.org/guide" in models[0][1]
        assert "可请教的 Bot" not in models[0][1]
        assert models[0][0] == "main"
        await manager.command(mid, OWNER, "say", 1, "请补充可行性分析", 8)
        await manager._talks[mid]
        assert terms == ["mobile workspace"]
    asyncio.run(scenario())


def test_lead_route_preserves_user_model_and_explicit_effort(monkeypatch):
    class Backend:
        id = "main"
        label = "Main"

        def tuning(self, selected="", *, task=False):
            levels = ("medium", "high", "max")
            return tuning.Options(levels, "preferred", {"preferred": levels, "everyday": ("medium",)},
                                  standard="everyday", default_effort="max")
    events = []
    monkeypatch.setattr(state, "event", lambda *args, **fields: events.append(fields))
    m = {"id": "m", "goal": QUESTION, "reasoning_effort": "adaptive"}
    for stage in ("讨论", "拆解"):
        result = asyncio.run(runner._route(Backend(), "main", m, None, stage))
        assert result == {"model": "preferred", "reasoning_effort": "max"}
        assert events[-1]["stage"] == stage and events[-1]["effort"] == "max" and events[-1]["model"] == "preferred"
    m["reasoning_effort"] = "medium"
    assert asyncio.run(runner._route(Backend(), "main", m, None, "讨论"))["reasoning_effort"] == "medium"
    assert "余额不足" in manager_research.failure(AgentError("peer", "HTTP 402 Insufficient Balance xyz"))
    assert "xyz" not in manager_research.failure(AgentError("peer", "HTTP 402 Insufficient Balance xyz"))


def test_followup_queue_is_revision_and_owner_bound(models, monkeypatch):
    async def scenario():
        resume = asyncio.Event()
        original = runner.generate

        async def waiting(*args, **kwargs):
            await resume.wait()
            return await original(*args, **kwargs)
        monkeypatch.setattr(runner, "generate", waiting)
        mid = (await create())["id"]
        task = manager._talks[mid]

        async def send(action, text="", principal=OWNER, rev=1):
            return await manager.command(mid, principal, action, rev, text, 8)
        with pytest.raises(ServiceError):
            await send("enqueue", "确认执行")
        with pytest.raises(ServiceError):
            await send("enqueue", "bad", {"id": "other"})
        with pytest.raises(ServiceError):
            await send("enqueue", "stale", rev=0)
        await send("enqueue", "first")
        with pytest.raises(ServiceError):
            await send("enqueue", "duplicate")
        await send("dequeue")
        await send("enqueue", "比较双方可行性")
        resume.set()
        await task
        if mid in manager._talks:
            await manager._talks[mid]
        m = store.load(mid)
        g = m["manager"]
        assert g["revision"] == 2 and not g.get("queue") and not g.get("busy")
        assert [e["role"] for e in g["messages"]] == ["user", "manager", "user", "manager"]
        assert "比较双方可行性" in models[1][1] and "first" not in models[1][1]
        assert not m["cards"] and not g["confirmed"]
        g.update(queue="重启问题", busy="进行中", turn="x")
        assert not manager_steps.restore(m)
        assert store.load(mid)["manager"]["messages"][-1]["text"] == "重启问题"
    asyncio.run(scenario())


def test_exploratory_direct_plan_rejects_implementation(models, monkeypatch):
    async def scenario():
        m = manager.new_mission(QUESTION, OWNER)
        store.save(m)
        seen = []

        async def plan(bot, system, prompt, **kwargs):
            assert "https://orca.dev/docs/mobile" in prompt
            seen.append(bot)
            card = {"title": "比较", "goal": "回答", "accept": ["附资料"], "write": len(seen) == 1}
            return json.dumps({"cards": [card]})
        monkeypatch.setattr(runner, "generate", plan)
        monkeypatch.setattr(runner, "program_tools", lambda *_: pytest.fail("无需查询本机店铺或设备"))
        monkeypatch.setattr(scheduler, "_limited", lambda _: False)
        await scheduler.plan(m["id"])
        final = store.load(m["id"])
        assert seen == ["main", "main"] and final["status"] == "draft"
        assert not final["cards"][0]["write"] and not final["cards"][0]["program"]
    asyncio.run(scenario())


@pytest.mark.parametrize("event,ok", [("web_search", True), ("command_execution", False), (None, False)])
def test_public_lookup_needs_search_receipt_and_no_local_access(tmp_path, monkeypatch, event, ok):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "private"))
    monkeypatch.setattr(codex, "_model", lambda: "")
    engine = codex.CodexBackend()
    monkeypatch.setattr(engine, "_binary", lambda: "fake")

    async def stream(run):
        assert 'web_search="live"' in run.argv and 'features.shell_tool=false' in run.argv
        assert "--ephemeral" in run.argv and "--ignore-user-config" in run.argv and "mcp_servers={}" in run.argv
        assert "read-only" in run.argv and QUESTION.encode() not in run.stdin_data
        if event:
            yield json.dumps({"type": "item.completed", "item": {"type": event, "query": "widgets", "id": "w1"}})
        yield json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "https://example.org/x"}})
        yield json.dumps({"type": "turn.completed"})
        run.returncode = 0

    monkeypatch.setattr(codex.CliRun, "lines", stream)
    def call():
        return asyncio.run(engine.search_public("widgets", model="", reasoning_effort=""))
    if ok:
        assert "example.org" in call()
    else:
        with pytest.raises(AgentError):
            call()
