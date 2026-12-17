"""互转（ADR-0084）：存进知识库、对话存成 Bot、任务台对话做成工作单；两个新模板。"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest

from app.services.bots import convert, memory, personas, runner, service, state, store
from app.services.bots.model import new_card, new_mission
from test_bots import OWNER
import test_bots

fake = test_bots.fake


@pytest.fixture(autouse=True)
def _clean():
    def wipe():
        for d in store.root().iterdir():
            shutil.rmtree(d, ignore_errors=True)
        personas._path().unlink(missing_ok=True)
        personas._resolved.clear()
        state.busy.clear()
    wipe()
    yield
    wipe()


def _done_mission():
    m = new_mission("调研露营椅", OWNER)
    c = new_card("竞品表", goal="列 10 个竞品", accept=["有月销"])
    c["summary"] = "| ASIN | 月销 |\n| B01 | 1234 |"
    m["cards"] = [c, new_card("没做的")]
    m["report"] = {"text": "## 结论\n能做"}
    m["status"] = "done"
    store.save(m)
    return m


def test_knowledge_doc():
    m = _done_mission()
    title, text = convert.knowledge_doc(m)
    assert title == "调研露营椅" and "## 结论" in text and m["id"] in text
    t2, c_text = convert.knowledge_doc(m, m["cards"][0]["id"])
    assert t2.startswith("竞品表") and "B01" in c_text and "- 有月销" in c_text
    with pytest.raises(convert.ConvertError):
        convert.knowledge_doc(m, m["cards"][1]["id"])           # 没结果
    with pytest.raises(convert.ConvertError):
        convert.knowledge_doc({**m, "report": None})
    assert convert._filename("a/b c?d") == "a-b-c-d.md"


def test_save_to_knowledge_calls_brain(monkeypatch):
    from app.services import brain_front
    got = {}

    def up(filename, data, category, title, import_after_save):
        got.update(filename=filename, text=data.decode("utf-8"), category=category, title=title)
        return {"ok": True}
    monkeypatch.setattr(brain_front, "upload_knowledge", up)
    m = _done_mission()
    r = asyncio.run(convert.save_to_knowledge(m))
    assert r["ok"] and got["category"] == "bot" and got["filename"] == "调研露营椅.md" and "能做" in got["text"]

    def boom(*a):
        raise RuntimeError("知识库挂了")
    monkeypatch.setattr(brain_front, "upload_knowledge", boom)
    with pytest.raises(convert.ConvertError, match="知识库挂了"):
        asyncio.run(convert.save_to_knowledge(m))


def test_distill(fake, monkeypatch):
    with pytest.raises(convert.ConvertError):
        asyncio.run(convert.distill("太短"))

    async def gen(bot, system, prompt, timeout=0):
        assert "提炼" in system and "补货" in prompt
        return json.dumps({"name": "补货员小助手超长名字", "role": "算补货", "brief": "你负责补货；先看可售天数",
                           "memory": ["他只做美国站", "", "目标库存 60 天"]}, ensure_ascii=False)
    monkeypatch.setattr(runner, "generate", gen)
    r = asyncio.run(convert.distill("用户：帮我算一下 B07X 要补多少货，按 60 天算\n助手：……" * 3))
    d = r["draft"]
    assert d["name"] == "补货员小助手超长名字"[:12] and d["memory"] == ["他只做美国站", "目标库存 60 天"]
    assert r["by"] == "ivyea"
    assert convert.parse_distill("{}") is None


def test_from_draft_creates_persona_with_memory(fake):
    from app.routers import bots as rb
    admin = {**OWNER, "role": "admin"}
    out = rb.persona_from_draft(rb.DraftBody(name="补货员", role="算补货", brief="你负责补货", engine="ivyea",
                                             memory=["他只做美国站"]), admin)
    pid = out["persona"]["id"]
    assert personas.get(pid)["name"] == "补货员"
    assert [x["text"] for x in memory.items(admin, pid)] == ["他只做美国站"]


def test_new_templates():
    keys = {t["key"] for t in personas.TEMPLATES}
    assert {"rootcause", "patroller"} <= keys
    assert all(t["name"] and t["role"] and t["brief"] for t in personas.TEMPLATES)


def test_mission_from_console_session_attributed(fake):
    from app.routers import bots as rb
    fake.plan = test_bots._plan({"key": "c1", "title": "x", "bot": "ivyea", "accept": ["x"]})
    body = rb.MissionBody(goal="把刚才聊的补货方案做成表", from_session="ext-ivyea-abc",
                          attachments=[rb.AttachmentBody(name="任务台对话.md", text="用户：…\n助手：…")])
    m = asyncio.run(rb.mission_create(body, OWNER))
    assert m["requested_by"] == {"kind": "console", "name": "任务台对话", "id": "ext-ivyea-abc"}
    assert m["attachments"][0]["name"] == "任务台对话.md"
    assert service.get(m["id"], OWNER)["requested_by"]["kind"] == "console"
