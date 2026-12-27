"""Bot 中控台：状态机、派活打分、提示词解析，以及用假智能体把一整个工作单从拆解跑到汇报。

假智能体按 system 提示词认是哪一步（拆解 / 验收 / 汇报），不碰真的命令行。数据目录由 conftest 隔离。
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

import pytest

from app.services.agent_backends.protocol import AgentError
from app.services.bots import assign, model, prompts, roster, runner, scheduler, service, state, store

OWNER = {"email": "alice@x", "id": 7, "role": "user", "permissions": ["agents"]}
OTHER = {"email": "bob@x", "id": 8, "role": "user"}

ROSTER = [
    {"id": "ops", "label": "IvyeaOps 程序", "kind": "program", "ready": True, "caps": {}, "primary": False,
     "role": "", "enabled": True},
    {"id": "ivyea", "label": "IvyeaAgent", "kind": "agent", "ready": True, "primary": True, "role": "运营取数",
     "enabled": True, "caps": {"text": True, "tools": True}},
    {"id": "claude", "label": "Claude Code", "kind": "agent", "ready": True, "primary": False, "role": "写代码 网页",
     "enabled": True, "caps": {"text": True, "tools": True}},
    {"id": "codex", "label": "Codex", "kind": "agent", "ready": False, "problem": "没登录", "primary": False,
     "role": "", "enabled": True, "caps": {"text": True, "tools": True}},
]


# ── 纯函数 ───────────────────────────────────────────────────────────────────

def test_runnable_respects_deps_and_write_gate():
    m = model.new_mission("目标", OWNER)
    a = model.new_card("A", accept=["x"])
    b = model.new_card("B", accept=["x"], deps=[a["id"]])
    w = model.new_card("W", accept=["x"], write=True)
    m["cards"] = [a, b, w]
    assert [c["title"] for c in model.runnable(m)] == ["A"]
    assert [c["title"] for c in model.blocked_by_write(m)] == ["W"]
    a["status"] = "done"
    w["write_ok"] = True
    assert [c["title"] for c in model.runnable(m)] == ["B", "W"]
    a["status"] = "failed"
    assert model.deps_dead(m, b) == [a["id"]]


def test_after_review_and_settled():
    c = model.new_card("A")
    c["attempts"] = 1
    assert model.after_review(c, True) == "done"
    assert model.after_review(c, False) == "ready"
    c["attempts"] = model.MAX_ATTEMPTS
    assert model.after_review(c, False) == "needs_you"
    m = model.new_mission("g", OWNER)
    assert not model.mission_settled(m)                       # 空白板不算做完
    m["cards"] = [dict(c, status="done"), dict(model.new_card("B"), status="skipped")]
    assert model.mission_settled(m)


def test_clean_deps_drops_cycles_and_unknown():
    a, b = model.new_card("A"), model.new_card("B")
    a["deps"], b["deps"] = [b["id"], "nope", a["id"]], [a["id"]]
    model.clean_deps([a, b])
    assert a["deps"] == [] and b["deps"] == []                # 成环：宁可并行也不死锁
    c = model.new_card("C", deps=[a["id"], a["id"]])
    model.clean_deps([a, c])
    assert c["deps"] == [a["id"]]


def test_mission_title_falls_back():
    assert model.new_mission("  第一行\n第二行", OWNER)["title"] == "第一行"
    assert model.new_mission("目标", OWNER, title="自定")["title"] == "自定"


def test_assign_by_capability_role_and_load():
    card = model.new_card("做一个网页看板", "生成 html")
    bot, why = assign.choose(card, ROSTER)
    assert bot == "claude" and "角色" in why                  # 角色对得上（网页）比全局智能体分高
    bot, _ = assign.choose(card, ROSTER, {"claude": 2})
    assert bot == "ivyea"                                     # 忙的扣分
    bot, _ = assign.choose(card, ROSTER, exclude=["claude", "ivyea"])
    assert bot == ""                                          # codex 没登录、ops 不接智能体活
    prog = model.new_card("拉数据", program={"tool": "market_x", "args": {}})
    assert assign.choose(prog, ROSTER)[0] == "ops"
    assert not assign.can_do(ROSTER[0], card)[0]


def test_reviewer_is_another_agent():
    assert assign.reviewer_for("claude", ROSTER)[0] == "ivyea"
    assert assign.reviewer_for("ivyea", ROSTER)[0] == "claude"
    solo = [ROSTER[1]]
    # 只剩一家：不再让它自己核自己，而是要调用方建一个「审查员」分身（ADR-0082）
    who, note = assign.reviewer_for("ivyea", solo)
    assert who == "" and note == assign.NEED_REVIEWER


def test_parse_cards_maps_keys_tools_and_complains():
    raw = [
        {"key": "c1", "title": "拉市场数据", "bot": "ops", "tool": "market_x", "args": {"kw": "chair"}, "accept": ["有月销"]},
        {"key": "c2", "title": "写结论", "deps": ["c1", "zz"], "bot": "ivyea", "accept": ["三条"]},
        {"key": "c3", "title": "改广告", "bot": "ops", "tool": "ads_write", "accept": []},
    ]
    cards, problem = prompts.parse_cards(raw, {"ops", "ivyea"}, {"market_x"})
    assert cards[0]["program"] == {"tool": "market_x", "args": {"kw": "chair"}}
    assert cards[1]["deps"] == [cards[0]["id"]]
    assert cards[2]["program"] is None and "不在可用功能里" in cards[2]["goal"]   # 程序做不了的退给智能体
    assert "改广告" in problem                                                    # 没验收标准要重拆
    assert prompts.parse_cards([], set(), set())[0] == []


def test_loads_tolerates_fences_and_chatter():
    assert prompts.parse_plan('好的：\n```json\n{"title": "t", "cards": [{"title": "a",}]}\n```')["title"] == "t"
    rv = prompts.parse_review('{"pass": true, "checks": [{"criterion": "a", "ok": false}], "reason": "r"}')
    assert rv["pass"] is False                                # 有一条没过，整体就不过
    assert prompts.parse_review("不是 JSON") is None


def test_program_result_text_prefers_report():
    assert prompts.program_result_text({"report_md": "# 报告"}) == "# 报告"
    assert prompts.program_result_text({"result": {"markdown": "md"}}) == "md"
    assert prompts.program_result_text({"a": 1}).startswith("```json")


def test_facts_table_is_computed():
    m = model.new_mission("g", OWNER)
    c = model.new_card("A|B")
    c.update(status="done", runs=2, cost_usd=0.5, outputs=[{"rel": "x"}])
    m["cards"] = [c]
    m["budget"]["runs"] = 4
    t = prompts.facts_table(m, lambda b: b or "—")
    assert "| A/B | 完成 |" in t and "之前共调用智能体 4 次" in t and "$0.50" in t


def test_output_path_cannot_escape(tmp_path):
    m = model.new_mission("g", OWNER)
    store.save(m)
    c = model.new_card("A")
    d = store.card_dir(m["id"], c["id"])
    (d / "ok.md").write_text("x", encoding="utf-8")
    assert store.output_path(m["id"], c["id"], "ok.md").name == "ok.md"
    with pytest.raises(ValueError):
        store.output_path(m["id"], c["id"], "../../mission.json")
    with pytest.raises(ValueError):
        store.mission_dir("../etc")


# ── 用假智能体跑一整个工作单 ─────────────────────────────────────────────────

class Fake:
    def __init__(self) -> None:
        self.plan: dict[str, Any] = {}
        self.reviews: list[bool] = []
        self.agent_calls: list[tuple[str, str]] = []
        self.limit_for: set[str] = set()
        self.program: dict[str, Any] = {"ok": True, "result": {"report_md": "## 市场\n月销 1234"}}
        #: 按家排好的回答（用完了回默认结果）：测提问 / 拆细标记
        self.scripted: dict[str, list[str]] = {}
        self.judge: dict[str, Any] = {}
        self.split: dict[str, Any] = {}
        self.kw: list[dict[str, Any]] = []
        self.hold: Optional[asyncio.Event] = None
        self.caps: dict[str, dict[str, bool]] = {}

    async def generate(self, bot, system, prompt, timeout=0, **kwargs):
        if "拆成任务白板" in system or "追加的任务卡" in system:
            return "```json\n" + json.dumps(self.plan, ensure_ascii=False) + "\n```"
        if "验收员" in system:
            ok = self.reviews.pop(0) if self.reviews else True
            return json.dumps({"pass": ok, "checks": [{"criterion": "x", "ok": ok, "why": "w"}],
                               "reason": "好" if ok else "少了数据", "fix": "" if ok else "补上月销"})
        if "汇报" in system:
            return "## 结论\n做完了"
        if "评委" in system:
            return json.dumps(self.judge, ensure_ascii=False)
        if "拆成几张子卡" in system:
            return json.dumps(self.split, ensure_ascii=False)
        raise AssertionError(system)

    async def run_agent(self, bot, system, prompt, *, cwd, write, on_progress=None, **kw):
        self.agent_calls.append((bot, prompt))
        self.kw.append(kw)
        if self.hold is not None:
            await self.hold.wait()
        if self.scripted.get(bot):
            return runner.RunOutcome(text=self.scripted[bot].pop(0))
        if bot in self.limit_for:
            raise AgentError(bot, f"{bot} 额度用完了", kind="limit")
        if on_progress:
            on_progress("step", "正在调用 sorftime…")
            on_progress("text", "写到一半")
        if write:
            from pathlib import Path
            Path(cwd, "看板.html").write_text("<h1>x</h1>", encoding="utf-8")
        return runner.RunOutcome(text=f"{bot} 的结果：月销 1234\n自查：满足", cost_usd=0.1)

    async def run_program(self, principal, tool, args, *, jti):
        return self.program


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(runner, "generate", f.generate)
    monkeypatch.setattr(runner, "run_agent", f.run_agent)
    monkeypatch.setattr(runner, "run_program", f.run_program)
    monkeypatch.setattr(runner, "program_tools", lambda p: [{"name": "market_x", "title": "市场", "risk": "R1"}])
    monkeypatch.setattr(runner, "label", lambda b: b)
    monkeypatch.setattr(runner, "live_caps", lambda b: f.caps.get(b, {"inject": False, "permissions": False}))
    monkeypatch.setattr(roster, "build", lambda fresh=False: [dict(b) for b in ROSTER])
    sent: list[tuple[str, str]] = []

    async def notify(event, title, body, level="info"):
        sent.append((event, title))
    monkeypatch.setattr(state, "notify", notify)
    monkeypatch.setattr(scheduler, "TICK", 0.05)
    f.sent = sent
    return f


async def _until(mid: str, pred, timeout: float = 10.0) -> dict[str, Any]:
    t = 0.0
    while t < timeout:
        m = store.load(mid)
        if m and pred(m):
            return m
        await asyncio.sleep(0.02)
        t += 0.02
    raise AssertionError(f"等不到：{store.load(mid)['status']} {[(c['title'], c['status']) for c in store.load(mid)['cards']]}")


def _plan(*cards):
    return {"title": "椅子调研", "note": "先取数再写", "cards": list(cards)}


def test_full_mission_flow(fake):
    fake.plan = _plan(
        {"key": "c1", "title": "拉市场数据", "bot": "ops", "tool": "market_x", "args": {"kw": "chair"}, "accept": ["有月销"]},
        {"key": "c2", "title": "写结论", "deps": ["c1"], "bot": "ivyea", "accept": ["引用月销"]},
        {"key": "c3", "title": "做网页看板", "deps": ["c1"], "bot": "claude", "accept": ["有 html"], "write": True},
    )
    fake.reviews = [True, False, True, True]          # c1 过；c2 第一次不过、返工后过；c3 过

    async def go():
        m = await service.create("调研露营椅市场并出看板", OWNER)
        mid = m["id"]
        m = await _until(mid, lambda x: x["status"] == "draft")
        assert m["title"] == "椅子调研" and len(m["cards"]) == 3
        c1, c2, c3 = m["cards"]
        assert c1["assignee"] == "ops" and c2["deps"] == [c1["id"]]
        assert m["budget"]["max_runs"] >= model.estimate_runs(m["cards"])
        await service.start(mid, OWNER)
        m = await _until(mid, lambda x: card_status(x, c3["id"]) == "needs_you")
        assert model.card_by_id(m, c3["id"])["needs"]["kind"] == "approve_write"
        assert any(e == "bot.needs_you" for e, _ in fake.sent)
        await service.approve_write(mid, c3["id"], OWNER)
        m = await _until(mid, lambda x: x["status"] == "done")
        return m
    m = asyncio.run(go())
    c1, c2, c3 = m["cards"]
    assert [c["status"] for c in m["cards"]] == ["done", "done", "done"]
    assert c2["attempts"] == 2 and [r["pass"] for r in c2["reviews"]] == [False, True]
    # 返工时带上了验收意见，下游带上了上游结果
    rework_prompt = [p for b, p in fake.agent_calls if "写结论" in p][-1]
    assert "补上月销" in rework_prompt and "月销 1234" in rework_prompt
    assert c2["reviews"][0]["by"] != c2["assignee"]           # 换一家验收
    assert {o["rel"] for o in c3["outputs"]} >= {"看板.html", "结果.md"}
    assert m["report"]["text"].startswith("## 各任务状态") and "## 结论" in m["report"]["text"]
    assert any(e == "bot.report" for e, _ in fake.sent)
    kinds = [e["kind"] for e in store.events(m["id"])]
    assert {"plan", "start", "step", "result", "rework", "pass", "report"} <= set(kinds)


def card_status(m, cid):
    return model.card_by_id(m, cid)["status"]


def test_limit_reassigns_to_another_agent(fake):
    fake.plan = _plan({"key": "c1", "title": "做网页", "bot": "claude", "accept": ["有结果"]})
    fake.limit_for = {"claude"}

    async def go():
        m = await service.create("做个网页", OWNER, auto_start=True)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    c = m["cards"][0]
    assert c["assignee"] == "ivyea" and "额度用完" in c["assign_reason"]
    assert c["attempts"] == 1                                 # 撞额度那次不算
    assert [b for b, _ in fake.agent_calls] == ["claude", "ivyea"]


def test_program_change_goes_to_you_with_link(fake):
    fake.plan = _plan({"key": "c1", "title": "拉数据", "bot": "ops", "tool": "market_x", "accept": ["有数"]})
    fake.program = {"ok": False, "error": "not_allowed", "detail": "要人在页面上做", "page": "/store"}

    async def go():
        m = await service.create("拉个数据", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["status"] == "needs_you")
        c = m["cards"][0]
        assert c["needs"]["kind"] == "denied" and c["needs"]["link"] == "/store"
        items = service.inbox_items(OWNER["email"], False)
        assert items and items[0]["link"].startswith(f"/bots/{m['id']}?card=")
        assert service.inbox_items(OTHER["email"], False) == []
        # 你决定跳过 → 工作单收尾
        await service.reply(m["id"], c["id"], "我自己去做", "skip", OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert m["cards"][0]["status"] == "skipped" and m["cards"][0]["notes"][0]["text"] == "我自己去做"


@pytest.mark.parametrize("success", [True, False])
def test_image_card_waits_for_file_and_does_not_repeat(fake, monkeypatch, tmp_path, success):
    monkeypatch.setattr(store, "root", lambda: tmp_path)
    fake.plan = _plan({"key":"c1", "title":"生成主图", "bot":"ops", "tool":"image_generate",
                       "args":{"prompt":"一只水杯"}, "accept":["有成图"]})
    fake.program = {"ok": True, "result":{"task_id":"draw_0123"}}
    monkeypatch.setattr(runner, "program_tools", lambda p: [{"name":"image_generate", "title":"作图", "risk":"R1"}])
    calls = []
    async def collect(task, folder):
        from app.core.security import current_user
        assert current_user.get()["id"] == OWNER["id"]
        calls.append(task)
        if not success:
            raise ValueError("本次没有返回图片")
        (folder / "成图-1.png").write_bytes(b"image")
        return {"images":["成图-1.png"], "text":"已保存成图"}
    monkeypatch.setattr(runner, "collect_images", collect)

    async def go():
        m = await service.create("请画一只水杯", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["status"] == "needs_you")
        card = m["cards"][0]
        assert calls == ["draw_0123"]
        assert card["needs"]["kind"] == ("review" if success else "failed")
        assert not card.get("image_task")
        assert ("成图-1.png" in str(card["outputs"])) == success
    asyncio.run(go())


def test_rework_exhausted_then_manual_pass(fake):
    fake.plan = _plan({"key": "c1", "title": "写结论", "bot": "ivyea", "accept": ["x"]})
    fake.reviews = [False, False, False]

    async def go():
        m = await service.create("写个结论", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["status"] == "needs_you")
        c = m["cards"][0]
        assert c["needs"]["kind"] == "rework" and c["attempts"] == model.MAX_ATTEMPTS
        await service.reply(m["id"], c["id"], "", "pass", OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert m["cards"][0]["reviews"][-1]["by"] == "you"


def test_budget_stops_and_continue(fake, monkeypatch):
    # 上限压到每次只够 2 次调用：A 执行 + 验收后就到顶，B 得等你点「继续」
    monkeypatch.setattr(scheduler, "budget_for", lambda cards: 2)
    monkeypatch.setattr(service, "budget_for", lambda cards: 2)
    fake.plan = _plan({"key": "c1", "title": "A", "bot": "ivyea", "accept": ["x"]},
                      {"key": "c2", "title": "B", "deps": ["c1"], "bot": "ivyea", "accept": ["x"]})

    async def go():
        m = await service.create("分两步做完", OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "draft")
        await service.start(m["id"], OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "needs_you" and x.get("needs"))
        assert m["needs"]["kind"] == "budget"
        assert [c["status"] for c in m["cards"]] == ["done", "ready"]
        assert any(i["id"].endswith(":budget") for i in service.inbox_items(OWNER["email"], False))
        await service.continue_budget(m["id"], OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    asyncio.run(go())


def test_followup_appends_cards_and_reopens(fake):
    fake.plan = _plan({"key": "c1", "title": "A", "bot": "ivyea", "accept": ["x"]})

    async def go():
        m = await service.create("一步做完的事", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["status"] == "done")
        fake.plan = {"note": "补一张", "cards": [{"key": "n1", "title": "补竞品", "deps": [m["cards"][0]["id"]],
                                                  "bot": "ivyea", "accept": ["3 个"]}]}
        m = await service.followup(m["id"], "再补三个竞品", OWNER)
        assert m["status"] == "draft" and len(m["cards"]) == 2
        assert m["cards"][1]["deps"] == [m["cards"][0]["id"]]
        await service.start(m["id"], OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert [c["status"] for c in m["cards"]] == ["done", "done"]


def test_plan_failure_is_explained(fake):
    async def bad(bot, system, prompt, timeout=0, **kwargs):
        return "我不想输出 JSON"
    import app.services.bots.runner as r
    r.generate = bad  # fixture 的 monkeypatch 结束时会还原

    async def go():
        m = await service.create("目标一句", OWNER)
        return await _until(m["id"], lambda x: x["status"] == "failed")
    m = asyncio.run(go())
    assert "用不了" in m["error"] and m["budget"]["runs"] == 2


def test_ownership_and_limits(fake):
    fake.plan = _plan({"key": "c1", "title": "A", "bot": "ivyea", "accept": ["x"]})

    async def go():
        m = await service.create("目标一句", OWNER)
        from app.core.errors import ServiceError
        with pytest.raises(ServiceError) as e:
            service.get(m["id"], OTHER)
        assert e.value.status_code == 404
        assert service.get(m["id"], {"email": "root", "role": "admin"})["id"] == m["id"]
        assert service.list_missions(OTHER)["items"] == []
        with pytest.raises(ServiceError):
            await service.create("短", OWNER)
        await _until(m["id"], lambda x: x["status"] == "draft")
    asyncio.run(go())


def test_recover_puts_running_cards_back(fake):
    m = model.new_mission("g", OWNER)
    c = model.new_card("A")
    c.update(status="running", attempts=1)
    m["cards"] = [c]
    m["status"] = "running"
    store.save(m)
    p = model.new_mission("g2", OWNER)
    store.save(p)                                             # planning
    resume = scheduler.recover()
    assert resume == [m["id"]]
    assert store.load(m["id"])["cards"][0]["status"] == "ready"
    assert store.load(m["id"])["cards"][0]["attempts"] == 0
    assert store.load(p["id"])["status"] == "failed"


def test_routes_order_and_gate():
    """/followup、/cards 不能被通配的 /{action} 截走；路由挂在「智能体会话」门后。"""
    from fastapi.testclient import TestClient

    from app.core import security as sec
    from app.main import app
    app.dependency_overrides[sec.require_user_info] = lambda: dict(OWNER)
    app.dependency_overrides[sec.require_user] = lambda: OWNER["email"]
    try:
        cl = TestClient(app)
        r = cl.post("/api/bots/missions/m0123456789/followup", json={"text": "再补"})
        assert r.status_code == 404 and "工作单" in r.json()["detail"]
        r = cl.post("/api/bots/missions/m0123456789/nope")
        assert r.status_code == 404
    finally:
        app.dependency_overrides.pop(sec.require_user_info, None)
        app.dependency_overrides.pop(sec.require_user, None)
    gated = [r for r in app.routes if getattr(r, "path", "").startswith("/api/bots")]
    assert gated


# ── 跑着的时候的交互（ADR-0081）──────────────────────────────────────────────

def test_ask_marker_parks_then_answer_resumes(fake):
    fake.plan = _plan({"key": "c1", "title": "写文案", "bot": "ivyea", "accept": ["x"]})
    fake.scripted = {"ivyea": ['[[ASK]]{"question": "卖美国站还是英国站？", "options": ["美国", "英国"]}']}

    async def go():
        m = await service.create("写一段文案", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["status"] == "needs_you")
        c = m["cards"][0]
        assert c["needs"]["kind"] == "question" and c["needs"]["options"] == ["美国", "英国"]
        assert c["attempts"] == 0                                   # 问话不算一次返工
        assert any("在问你" in t for _, t in fake.sent)
        with pytest.raises(Exception):
            await service.reply(m["id"], c["id"], "", "answer", OWNER)   # 空回答不行
        await service.reply(m["id"], c["id"], "美国", "answer", OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    c = m["cards"][0]
    assert c["qa"][0]["a"] == "美国"
    assert "答：美国" in fake.agent_calls[-1][1]


def test_split_marker_makes_children_and_integrator(fake):
    fake.plan = _plan({"key": "c1", "title": "全站分析", "bot": "ivyea", "accept": ["x"]})
    fake.scripted = {"ivyea": ['[[SPLIT]]{"cards": [{"key": "s1", "title": "美国站", "goal": "g", "accept": ["a"]},'
                               ' {"key": "s2", "title": "英国站", "goal": "g", "accept": ["a"], "deps": ["s1"]}]}']}

    async def go():
        m = await service.create("分析全部站点", OWNER, auto_start=True)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    parent, s1, s2 = m["cards"]
    assert parent["integrator"] and set(parent["deps"]) == {s1["id"], s2["id"]}
    assert s1["parent"] == parent["id"] and s1["depth"] == 1 and s2["deps"] == [s1["id"]]
    assert all(c["status"] == "done" for c in m["cards"])
    last = [p for b, p in fake.agent_calls if "全站分析" in p][-1]
    assert "汇总" in last and "美国站" in last                     # 父卡最后带着子卡结果汇总


def test_user_split_runs_planner(fake):
    fake.plan = _plan({"key": "c1", "title": "大活", "bot": "ivyea", "accept": ["x"]})
    fake.split = {"cards": [{"key": "a", "title": "一", "accept": ["x"]}, {"key": "b", "title": "二", "accept": ["x"]}]}

    async def go():
        m = await service.create("一件大活", OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "draft")
        r = await service.split(m["id"], m["cards"][0]["id"], OWNER)
        return r
    r = asyncio.run(go())
    assert r["n"] == 2 and [c["title"] for c in r["mission"]["cards"]] == ["大活", "一", "二"]


def test_race_judge_picks_winner(fake):
    fake.plan = _plan({"key": "c1", "title": "起标题", "bot": "ivyea", "accept": ["x"]})
    fake.judge = {"winner": "claude", "pass": True, "reason": "更贴合", "fix": "", "ranking": ["claude", "ivyea"]}
    roster_more = [*ROSTER, {"id": "grok", "label": "Grok", "kind": "agent", "ready": True, "primary": False, "role": "",
                             "enabled": True, "caps": {"text": True, "tools": True}}]

    async def go():
        roster.build = lambda fresh=False: [dict(b) for b in roster_more]
        m = await service.create("起三个标题", OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "draft")
        cid = m["cards"][0]["id"]
        await service.edit_card(m["id"], cid, {"race": ["ivyea", "claude"]}, OWNER)
        await service.start(m["id"], OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    c = m["cards"][0]
    assert {b for b, _ in fake.agent_calls if "起标题" in _} == {"ivyea", "claude"}
    assert c["race_winner"] == "claude" and c["summary"].startswith("claude")
    assert c["reviews"][-1]["by"] == "grok"                     # 评委不在参赛名单里
    assert len(c["race_entries"]) == 2


def test_race_user_pick_when_no_judge(fake):
    fake.plan = _plan({"key": "c1", "title": "起标题", "bot": "ivyea", "accept": ["x"]})

    async def go():
        m = await service.create("起三个标题", OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "draft")
        cid = m["cards"][0]["id"]
        await service.edit_card(m["id"], cid, {"race": ["ivyea", "claude"]}, OWNER)
        await service.start(m["id"], OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "needs_you")
        assert m["cards"][0]["needs"]["kind"] == "race_pick"
        await service.reply(m["id"], cid, "", "pick", OWNER, bot="ivyea")
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert m["cards"][0]["race_winner"] == "ivyea" and m["cards"][0]["reviews"][-1]["by"] == "you"


def test_steer_restarts_when_agent_cannot_inject(fake):
    fake.plan = _plan({"key": "c1", "title": "写报告", "bot": "ivyea", "accept": ["x"]})

    async def go():
        fake.hold = asyncio.Event()
        m = await service.create("写一份报告", OWNER, auto_start=True)
        mid = m["id"]
        m = await _until(mid, lambda x: x["cards"] and x["cards"][0]["status"] == "running")
        cid = m["cards"][0]["id"]
        await asyncio.sleep(0.05)
        r = await service.steer(mid, cid, "只写美国站", OWNER)
        assert r["how"] == "restarted"
        fake.hold.set()
        return await _until(mid, lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert "只写美国站" in fake.agent_calls[-1][1] and len(fake.agent_calls) == 2
    assert m["cards"][0]["attempts"] == 1                       # 插话重跑不算返工


def test_steer_injects_when_supported(fake):
    fake.plan = _plan({"key": "c1", "title": "写报告", "bot": "claude", "accept": ["x"]})
    fake.caps = {"claude": {"inject": True, "permissions": False}}
    got: list[str] = []

    async def go():
        fake.hold = asyncio.Event()
        m = await service.create("写一份报告", OWNER, auto_start=True)
        mid = m["id"]
        m = await _until(mid, lambda x: x["cards"] and x["cards"][0]["status"] == "running")
        cid = m["cards"][0]["id"]
        for _ in range(100):
            if fake.kw and fake.kw[-1].get("inbox") is not None:
                break
            await asyncio.sleep(0.01)
        inbox = fake.kw[-1]["inbox"]

        async def drain():
            text, ack = await inbox.get()
            got.append(text)
            ack(True)
        t = asyncio.ensure_future(drain())
        r = await service.steer(mid, cid, "加上英国站", OWNER)
        await t
        assert r["how"] == "injected"
        fake.hold.set()
        return await _until(mid, lambda x: x["status"] == "done")
    asyncio.run(go())
    assert got == ["加上英国站"] and len(fake.agent_calls) == 1


def test_step_approval_waits_and_resolves(fake):
    fake.plan = _plan({"key": "c1", "title": "改网页", "bot": "claude", "accept": ["x"], "write": True})
    fake.caps = {"claude": {"inject": False, "permissions": True}}
    seen: list[dict] = []
    orig = fake.run_agent

    async def run_agent(bot, system, prompt, *, cwd, write, on_progress=None, **kw):
        if kw.get("ask"):
            seen.append(await kw["ask"]({"kind": "permission", "id": "p1", "tool": "Write", "title": "写 index.html", "input": {}}))
        return await orig(bot, system, prompt, cwd=cwd, write=write, on_progress=on_progress, **kw)
    runner.run_agent = run_agent

    async def go():
        m = await service.create("改个网页", OWNER)
        mid = m["id"]
        m = await _until(mid, lambda x: x["status"] == "draft")
        cid = m["cards"][0]["id"]
        await service.edit_card(mid, cid, {"step_approve": True}, OWNER)
        await service.approve_write(mid, cid, OWNER)
        await service.start(mid, OWNER)
        for _ in range(300):
            if state.live(mid).get(cid, {}).get("asks"):
                break
            await asyncio.sleep(0.02)
        assert state.live(mid)[cid]["asks"][0]["title"] == "写 index.html"
        assert any("批准一步操作" in it["title"] for it in service.inbox_items(OWNER["email"], False))
        service.resolve_permission(mid, cid, "p1", "approve", OWNER)
        return await _until(mid, lambda x: x["status"] == "done")
    asyncio.run(go())
    assert seen == [{"allow": True, "message": ""}]
    assert fake.kw[-1]["approve_writes"] is True


def test_attachments_go_into_prompts(fake, tmp_path, monkeypatch):
    from app.services import video_digest as vd
    fake.plan = _plan({"key": "c1", "title": "看视频", "bot": "ivyea", "accept": ["x"]})
    monkeypatch.setattr(vd, "root", lambda: tmp_path)
    job = vd.new_job("开箱.mp4", OWNER["email"])
    job.status, job.meta = "done", {"dossier": "【视频档案】开箱.mp4\n[00:03] 打开盒子"}
    job.save()

    async def go():
        m = await service.create("看看这段视频讲了啥", OWNER, auto_start=True,
                                 attachments=[{"kind": "video", "video": job.id}, {"kind": "doc", "name": "说明.txt", "text": "卖点：防水"}])
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    assert [a["kind"] for a in m["attachments"]] == ["video", "doc"]
    p = fake.agent_calls[-1][1]
    assert "[00:03] 打开盒子" in p and "卖点：防水" in p


def test_attachment_video_of_someone_else_refused(fake, tmp_path, monkeypatch):
    from app.core.errors import ServiceError
    from app.services import video_digest as vd
    monkeypatch.setattr(vd, "root", lambda: tmp_path)
    job = vd.new_job("x.mp4", OTHER["email"])

    async def go():
        await service.create("看看这段视频讲了啥", OWNER, attachments=[{"kind": "video", "video": job.id}])
    with pytest.raises(ServiceError):
        asyncio.run(go())


def test_card_codes_roundtrip():
    m = {"id": "m0123456789", "cards": [{"id": "c1"}, {"id": "c2"}]}
    assert model.card_code(m, "c2") == "6789-2"
    assert model.find_code([m], "6789-2")[1]["id"] == "c2"
    assert model.find_code([m], "6789-9") == (m, None)
    assert model.find_code([m], "zz") == (None, None)


def test_marker_parsers():
    assert prompts.parse_ask('[[ASK]]{"question": "哪个站？"}') == {"question": "哪个站？", "options": []}
    assert prompts.parse_ask("结论……" + "字" * 500 + '[[ASK]]{"question": "x"}') is None   # 不在开头附近不算
    assert prompts.parse_ask("普通结果") is None
    assert len(prompts.parse_split('[[SPLIT]]{"cards": [{"title": "a"}, {"title": "b"}]}')) == 2
    assert prompts.parse_judge('{"winner": "x", "pass": true}', ["a"]) is None


def test_plan_switches_writer_when_global_agent_hits_limit(fake, monkeypatch):
    """全局那家拆任务时撞上限（2026-12-17 Grok 免费档）：换下一家接着拆，工作单照样拆好，动态里写清换了谁。"""
    fake.plan = _plan({"key": "c1", "title": "拉市场数据", "bot": "ops", "tool": "market_x", "args": {}, "accept": ["有月销"]})
    asked: list[str] = []
    plain = fake.generate

    async def gen(bot, system, prompt, timeout=0, **kwargs):
        asked.append(bot)
        if bot == "ivyea":
            raise AgentError("ivyea", "IvyeaAgent 的额度用完了", kind="limit")
        return await plain(bot, system, prompt, timeout)
    monkeypatch.setattr(runner, "generate", gen)

    async def go():
        m = await service.create("调研露营椅市场", OWNER)
        return await _until(m["id"], lambda x: x["status"] in ("draft", "failed"))
    m = asyncio.run(go())
    assert m["status"] == "draft" and len(m["cards"]) == 1
    assert asked == ["ivyea", "claude"]
    texts = [e["text"] for e in store.events(m["id"])]
    assert "ivyea 额度用完了，换一家" in texts and "claude 正在拆任务…" in texts


def test_plan_does_not_switch_on_plain_errors(fake, monkeypatch):
    async def gen(bot, system, prompt, timeout=0, **kwargs):
        raise AgentError(bot, f"{bot} 出错了", kind="failed")
    monkeypatch.setattr(runner, "generate", gen)

    async def go():
        m = await service.create("调研露营椅市场", OWNER)
        return await _until(m["id"], lambda x: x["status"] in ("draft", "failed"))
    m = asyncio.run(go())
    assert m["status"] == "failed" and "ivyea 出错了" in m["error"]


@pytest.mark.parametrize("outcome", ["partial", "unknown", "submitted", "pending"])
def test_program_unconfirmed_stays_out_of_review(fake, monkeypatch, tmp_path, outcome):
    monkeypatch.setattr(store, "root", lambda: tmp_path)
    fake.plan = _plan({"key": "c1", "title": "取数", "bot": "ops", "tool": "market_collect_data",
                       "args": {"query": "desk"}, "accept": ["回执"]})
    monkeypatch.setattr(runner, "program_tools", lambda p: [{"name": "market_collect_data", "title": "取数", "risk": "R1"}])
    calls = []
    async def submit(*a, **kw):
        calls.append(1)
        return {"ok": outcome in ("pending", "submitted"), "state": outcome, "detail": "需核实",
                "result": {"job_id": "local-1", "known": 0}}
    monkeypatch.setattr(runner, "run_program", submit)
    async def go():
        m = await service.create("请取市场数据", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["status"] == "needs_you")
        card = m["cards"][0]
        assert card["status"] == "needs_you" and card["receipt_state"] == outcome
        assert "local-1" in card["summary"] and calls == [1]
    asyncio.run(go())


@pytest.mark.parametrize("status", ["partial", "cancelled", "unknown", "disconnected"])
def test_image_receipt_preserves_original_id(fake, monkeypatch, tmp_path, status):
    from app.services import assistant_media as media, image_model
    from app.core.errors import ServiceError
    monkeypatch.setattr(store, "root", lambda: tmp_path)
    fake.plan = _plan({"key": "c1", "title": "作图", "bot": "ops", "tool": "image_generate",
                       "args": {"prompt": "杯子"}, "accept": ["一张"]})
    fake.program = {"ok": True, "state": "submitted", "result": {"task_id": "draw_0123"}}
    monkeypatch.setattr(runner, "program_tools", lambda p: [{"name": "image_generate", "title": "作图", "risk": "R1"}])
    calls = []

    async def query(tid):
        calls.append(tid)
        if status == "disconnected":
            raise ServiceError(502, "等待超时")
        return {"status": status, "images": ["fixture"] if status == "partial" else []}

    async def source(name):
        return b"synthetic-file"

    monkeypatch.setattr(media, "image_status", query)
    monkeypatch.setattr(media, "source_image", source)
    monkeypatch.setattr(media, "_sniff_image", lambda data: ("png", None))
    monkeypatch.setattr(image_model, "_validate", lambda data: data)

    async def go():
        m = await service.create("请画杯子", OWNER, auto_start=True)
        m = await _until(m["id"], lambda x: x["status"] == "needs_you")
        card = m["cards"][0]
        assert card["receipt_state"] == ("unknown" if status == "disconnected" else status)
        assert calls == [card["image_task"]] == ["draw_0123"]
        assert ("成图-1.png" in str(card["outputs"])) == (status == "partial")
    asyncio.run(go())
