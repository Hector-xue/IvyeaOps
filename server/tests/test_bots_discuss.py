"""群聊讨论（ADR-0084）：轮流发言、后说的看得到前面的、主持人收束、一键变工作单（纪要当材料）。"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest

from app.services.bots import discuss, memory, runner, state, store
from test_bots import OWNER, ROSTER, _plan, _until
import test_bots

fake = test_bots.fake

RS = [*ROSTER]


@pytest.fixture(autouse=True)
def _clean():
    from pathlib import Path

    from app.core.config import settings

    def wipe():
        for d in store.root().iterdir():
            shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(Path(settings.data_dir) / "bots" / "discuss", ignore_errors=True)
        shutil.rmtree(Path(settings.data_dir) / "bots" / "memory", ignore_errors=True)
        state.busy.clear()
    wipe()
    yield
    wipe()


def _agents():
    return [b["id"] for b in RS if b["kind"] == "agent" and b.get("ready")]


def test_validation():
    bots = _agents()
    with pytest.raises(discuss.DiscussError):
        discuss.start(OWNER, "短", bots[:2], 2, "", RS)
    with pytest.raises(discuss.DiscussError):
        discuss.start(OWNER, "露营椅值不值得做", bots[:1], 2, "", RS)
    with pytest.raises(discuss.DiscussError):
        discuss.start(OWNER, "露营椅值不值得做", [bots[0], "ops"], 2, "", RS)       # 程序 Bot 不能讨论
    assert discuss.calls_needed(3, 2) == 7


def test_parse_summary_and_minutes():
    s = discuss.parse_summary(json.dumps({"conclusion": "值得做", "disagreements": ["定价", ""], "goal": "做竞品表"},
                                         ensure_ascii=False))
    assert s == {"conclusion": "值得做", "disagreements": ["定价"], "goal": "做竞品表"}
    assert discuss.parse_summary("{}") is None
    d = {"topic": "t", "summary": s, "entries": [{"round": 1, "bot": "a", "text": "我觉得行", "error": ""},
                                                  {"round": 1, "bot": "b", "text": "", "error": "超时"}]}
    md = discuss.minutes(d, lambda x: x.upper())
    assert "## 结论\n值得做" in md and "第 1 轮 · A" in md and "第 1 轮 · B" not in md


def test_full_discussion_then_mission(fake, monkeypatch):
    bots = _agents()[:2]
    memory.add(OWNER, bots[1], ["他只做美国站"])
    seen: list[tuple[str, str, str]] = []

    async def gen(bot, system, prompt, timeout=0, **kwargs):
        if "你是这场讨论的主持人" in system:
            return json.dumps({"conclusion": "可以小量试", "disagreements": ["预算"], "goal": "做一份露营椅竞品表"},
                              ensure_ascii=False)
        if "讨论" in system:
            seen.append((bot, system, prompt))
            return f"{bot} 第 {len(seen)} 次发言"
        return await fake.generate(bot, system, prompt, timeout)
    monkeypatch.setattr(runner, "generate", gen)
    fake.plan = _plan({"key": "c1", "title": "竞品表", "bot": "ivyea", "accept": ["x"]})

    async def go():
        d = discuss.start(OWNER, "露营椅值不值得做？", bots, 2, bots[1], RS)
        assert d["calls"] == 5
        for _ in range(200):
            d = discuss.load(OWNER, d["id"])
            if d["status"] != "running":
                break
            await asyncio.sleep(0.02)
        assert d["status"] == "done" and len(d["entries"]) == 4
        assert d["summary"]["goal"] == "做一份露营椅竞品表" and d["done_calls"] == 5
        m = await discuss.to_mission(OWNER, d["id"])
        with pytest.raises(discuss.DiscussError):
            await discuss.to_mission(OWNER, d["id"])
        return d, await _until(m["id"], lambda x: x["status"] == "draft")
    d, m = asyncio.run(go())
    assert "你第一个发言" in seen[0][2]
    assert f"{bots[0]} 第 1 次发言" in seen[1][2]                         # 后说的看得到前面的
    assert "他只做美国站" in seen[1][1]                                     # 带着自己的记忆
    assert "最后一轮" in seen[-1][1]
    assert m["attachments"][0]["name"] == "讨论纪要.md" and "可以小量试" in m["attachments"][0]["text"]
    assert discuss.list_for(OWNER)[0]["mission"] == m["id"]
    assert discuss.list_for({"email": "bob@x"}) == []


def test_cancel(fake, monkeypatch):
    bots = _agents()[:2]
    hold: asyncio.Event = None  # type: ignore[assignment]  # py3.9：在 go() 里建

    async def gen(bot, system, prompt, timeout=0, **kwargs):
        await hold.wait()
        return "x"
    monkeypatch.setattr(runner, "generate", gen)

    async def go():
        nonlocal hold
        hold = asyncio.Event()
        d = discuss.start(OWNER, "露营椅值不值得做？", bots, 1, "", RS)
        await asyncio.sleep(0.05)
        discuss.cancel(OWNER, d["id"])
        await asyncio.sleep(0.05)
        assert discuss.load(OWNER, d["id"])["status"] == "cancelled"
        with pytest.raises(discuss.DiscussError):
            discuss.cancel(OWNER, d["id"])
        discuss.delete(OWNER, d["id"])
        assert discuss.load(OWNER, d["id"]) is None
    asyncio.run(go())


@pytest.mark.parametrize("empty", [True, False])
def test_missing_or_malformed_discussion_cannot_become_a_mission(fake, monkeypatch, empty):
    async def gen(bot, system, prompt, *args, **kwargs):
        if "主持人" in system and "你是这场讨论的主持人" in system:
            return json.dumps({"conclusion": "ok", "disagreements": [] if empty else "no", "goal": "start"})
        return "   " if empty else "my input"

    monkeypatch.setattr(runner, "generate", gen)

    async def go():
        bots = _agents()[:2]
        did = discuss.start(OWNER, "核对利润指标的来源", bots, 1, bots[0], RS)["id"]
        for _ in range(200):
            d = discuss.load(OWNER, did)
            if d["status"] != "running":
                break
            await asyncio.sleep(0.02)
        assert d["status"] == "failed" and d["error"]
        with pytest.raises(discuss.DiscussError):
            await discuss.to_mission(OWNER, did, "override")

    asyncio.run(go())
