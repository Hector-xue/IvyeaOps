"""Bot 的长期记忆 + 每个 Bot 的「家」会话（ADR-0084）。

* 记忆解析 / 整理 / 拼提示词是纯函数，直接测；
* 执行卡片：系统提示带上它记下的、回答里的记忆段收下来并从结果里剥掉；按人分，别人的工作单看不到；
* 家会话：一人一 Bot 一条，任务台会话桥的扩展点给它补系统提示、收尾剥记忆段；换了引擎开新的。
"""
from __future__ import annotations

import asyncio
import shutil

import pytest

from app.services.bots import home, memory, service, state, store, triggers
from app.services.console_bridge import extensions
from test_bots import OWNER, _plan, _until
import test_bots

fake = test_bots.fake

OTHER = {"email": "bob@x", "id": 8, "role": "user", "permissions": ["agents"]}


@pytest.fixture(autouse=True)
def _clean():
    from app.core.config import settings
    from pathlib import Path

    def wipe():
        from app.services import console_sessions
        from app.services.console_bridge import store as ext
        for sid in list((home._load().get("by_session") or {})):     # 开过的家会话：别留给别的测试看见
            ext.delete(sid)
            console_sessions.forget_session(sid)
        for d in store.root().iterdir():
            shutil.rmtree(d, ignore_errors=True)
        triggers._path().unlink(missing_ok=True)
        shutil.rmtree(Path(settings.data_dir) / "bots" / "memory", ignore_errors=True)
        (Path(settings.data_dir) / "bots" / "home.json").unlink(missing_ok=True)
        state.busy.clear()
    wipe()
    yield
    wipe()


# ── 纯函数 ───────────────────────────────────────────────────────────────────

def test_parse_strips_block_and_caps_items():
    text = "结论：月销 1234\n\n<<<MEMORY\n- 他只看美国站\n- 利润按 FBA 算\n- 广告 ACOS 目标 25%\n- 第四条不该收\n>>>"
    body, found = memory.parse(text)
    assert body == "结论：月销 1234"
    assert found == ["他只看美国站", "利润按 FBA 算", "广告 ACOS 目标 25%"]
    assert memory.parse("没有记忆段") == ("没有记忆段", [])
    assert memory.parse("<<<MEMORY\n- ok\n>>>")[1] == []                  # 太短的不收


def test_tidy_dedups_and_keeps_newest():
    rows = [{"id": "a", "text": "他只看美国站", "at": 1}, {"id": "b", "text": "他只看美国站。", "at": 2},
            {"id": "c", "text": "利润按 FBA 算", "at": 3}, {"id": "d", "text": "利润按 FBA 算，运费另计", "at": 4}]
    out = memory.tidy_items(rows)
    assert [r["id"] for r in out] == ["b", "d"]                           # 同一件事留最新、包含关系留长的
    many = [{"id": str(i), "text": f"第 {i} 条规矩是这样的", "at": i} for i in range(50)]
    out = memory.tidy_items(many, keep=40)
    assert len(out) == 40 and out[0]["id"] == "10" and out[-1]["id"] == "49"


def test_block_newest_first_and_bounded():
    rows = [{"text": "旧的", "at": 1}, {"text": "新的", "at": 2}]
    b = memory.block(rows)
    assert b.index("新的") < b.index("旧的")
    assert memory.block([]) == ""
    long = [{"text": "x" * 290 + str(i), "at": i} for i in range(20)]
    assert len(memory.block(long)) < memory.PROMPT_CHARS + 200


def test_store_is_per_person():
    memory.add(OWNER, "ivyea", ["他只看美国站"])
    memory.add(OWNER, "ivyea", ["他只看美国站"])                          # 重复不记
    assert len(memory.items(OWNER, "ivyea")) == 1
    assert memory.items(OTHER, "ivyea") == []
    assert "他只看美国站" in memory.for_prompt(OWNER, "ivyea")
    assert "他只看美国站" not in memory.for_prompt(OTHER, "ivyea")
    with pytest.raises(ValueError):
        memory.add(OWNER, "..", ["x" * 10])


# ── 执行卡片时 ───────────────────────────────────────────────────────────────

def test_card_run_uses_and_learns_memory(fake, monkeypatch):
    memory.add(OWNER, "ivyea", ["他只看美国站"])
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "ivyea", "accept": ["x"]})
    fake.scripted = {"ivyea": ["结论：可以做\n自查：满足\n<<<MEMORY\n- 他的店利润按 FBA 算\n>>>"]}
    systems: list[str] = []
    orig = fake.run_agent

    async def spy(bot, system, prompt, **kw):
        systems.append(system)
        return await orig(bot, system, prompt, **kw)
    monkeypatch.setattr("app.services.bots.runner.run_agent", spy)

    async def go():
        m = await service.create("写个结论给我", OWNER, auto_start=True)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert "他只看美国站" in systems[0] and "<<<MEMORY" in systems[0]
    c = m["cards"][0]
    assert "<<<MEMORY" not in c["summary"] and "结论：可以做" in c["summary"]
    texts = [x["text"] for x in memory.items(OWNER, "ivyea")]
    assert "他的店利润按 FBA 算" in texts
    assert memory.items(OTHER, "ivyea") == []
    assert any("记下了 1 条" in e["text"] for e in store.events(m["id"]))


def test_memory_api_roundtrip():
    r = service.memory_add("ivyea", "报价一律用美元", OWNER)
    assert r["items"][0]["text"] == "报价一律用美元"
    iid = r["items"][0]["id"]
    assert service.get_roster(principal=OWNER)["bots"][1]["memory"] == 1
    assert service.memory_remove("ivyea", iid, OWNER)["items"] == []
    service.memory_add("ivyea", "他只看美国站", OWNER)
    service.memory_add("ivyea", "他只看美国站，不看欧洲", OWNER)
    assert service.memory_tidy("ivyea", OWNER)["removed"] == 1
    assert service.memory_clear("ivyea", OWNER)["items"] == []
    from app.core.errors import ServiceError
    with pytest.raises(ServiceError):
        service.memory_add("nobody", "随便写一句话", OWNER)


# ── 家会话 ───────────────────────────────────────────────────────────────────

def _rs(engine: str = "ivyea"):
    return [{"id": "ops", "label": "程序", "kind": "program", "ready": True},
            {"id": "ivyea", "label": "IvyeaAgent", "kind": "agent", "ready": True, "engine": engine}]


def test_home_session_one_per_person_and_bot():
    a = home.open_home("ivyea", OWNER, _rs())
    assert a["new"] and a["session_id"].startswith("ext-ivyea-")
    b = home.open_home("ivyea", OWNER, _rs())
    assert not b["new"] and b["session_id"] == a["session_id"]
    c = home.open_home("ivyea", OTHER, _rs())
    assert c["session_id"] != a["session_id"]
    d = home.open_home("ivyea", OWNER, _rs(engine="claude"))              # 换了引擎：开一条新的
    assert d["new"] and d["session_id"].startswith("ext-claude-")
    with pytest.raises(home.HomeError):
        home.open_home("ops", OWNER, _rs())
    with pytest.raises(home.HomeError):
        home.open_home("ivyea", OWNER, [{**_rs()[1], "ready": False, "problem": "没登录"}])


def test_employee_homes_are_distinct_with_shared_engine_and_respect_disabled_state():
    rows = [{**_rs()[1], "id": "p-" + name, "label": name} for name in ("scout", "ads")]
    scout = home.open_home("p-scout", OWNER, rows)
    ads = home.open_home("p-ads", OWNER, rows)
    assert scout["session_id"] != ads["session_id"]
    assert home.open_home("p-scout", OWNER, rows)["session_id"] == scout["session_id"]
    rows[0]["enabled"] = False
    with pytest.raises(home.HomeError, match="已停用"):
        home.open_home("p-scout", OWNER, rows)
    assert home.open_home("p-ads", OWNER, rows)["session_id"] == ads["session_id"]


def test_home_extension_adds_memory_and_strips_block():
    home.register()
    memory.add(OWNER, "ivyea", ["他只看美国站"])
    sid = home.open_home("ivyea", OWNER, _rs())["session_id"]
    sys_part = extensions.system_for(sid, OWNER["email"])
    assert "他只看美国站" in sys_part and "固定对话" in sys_part
    assert extensions.system_for(sid, OTHER["email"]) == ""                # 别人的身份不补
    assert extensions.system_for("ext-ivyea-unknown", OWNER["email"]) == ""
    body = extensions.answer_for(sid, OWNER["email"], "好的\n<<<MEMORY\n- 周报发周一早上\n>>>")
    assert body == "好的"
    assert "周报发周一早上" in [x["text"] for x in memory.items(OWNER, "ivyea")]


def test_extension_errors_do_not_break_turns():
    def boom(*a):
        raise RuntimeError("x")
    extensions.register(extensions.Extension("test.boom", boom, boom))
    try:
        assert extensions.system_for("s", "w") == "" or "固定对话" not in extensions.system_for("s", "w")
        assert extensions.answer_for("s", "w", "原样") == "原样"
    finally:
        extensions._EXT.pop("test.boom", None)
