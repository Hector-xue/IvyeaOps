"""自建 Bot（分身）+ 结构化步骤（ADR-0082）。

* 步骤：工具调用 → 人话（按工具名认，不按是哪一家）、结果对回到那一步、步骤记录落进卡片；
* 分身：建 / 同名复用 / 上限、落到哪个引擎（指定的用不了时退回）、名册上一行、runner 拼上它的说明；
* 验收找人：先另一家引擎 → 同引擎的另一个分身（照实写明）→ 自动建「审查员」；
* 占位按引擎算、同引擎分身不许赛跑、@ 点名；
* 只剩一家智能体时：拆任务自建分身，验收交给分身而不是自己核自己（端到端，假智能体）。
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.core.errors import ServiceError
from app.services.agent_backends import steps
from app.services.agent_backends.protocol import AgentError
from app.services.bots import (
    assign, execution, model, personas, prompts, roster, runner, scheduler, service, state, store, trace,
)

OWNER = {"email": "alice@x", "id": 7, "role": "user", "permissions": ["agents"]}

PROG = {"id": "ops", "label": "IvyeaOps 程序", "kind": "program", "ready": True, "caps": {}, "primary": False,
        "role": "", "enabled": True, "engine": "ops"}
IVYEA = {"id": "ivyea", "label": "IvyeaAgent", "kind": "agent", "ready": True, "primary": True, "role": "",
         "enabled": True, "caps": {"text": True, "tools": True}, "engine": "ivyea"}
CLAUDE = {"id": "claude", "label": "Claude Code", "kind": "agent", "ready": True, "primary": False, "role": "",
          "enabled": True, "caps": {"text": True, "tools": True}, "engine": "claude"}


@pytest.fixture(autouse=True)
def _fresh_personas():
    """分身存在数据目录的一个文件里：每条测试从空的开始。"""
    import shutil
    from app.services.bots import store

    def wipe_missions():            # 留下进行中的工作单会挡住后面文件的建单（每人进行中有上限）
        for d in store.root().iterdir():
            shutil.rmtree(d, ignore_errors=True)
    path = personas._path()
    path.unlink(missing_ok=True)
    personas._resolved.clear()
    yield
    path.unlink(missing_ok=True)
    personas._resolved.clear()
    wipe_missions()


def twin(pid: str, name: str, engine: str = "ivyea", role: str = "") -> dict[str, Any]:
    return {"id": pid, "label": name, "kind": "agent", "ready": True, "primary": False, "role": role, "enabled": True,
            "caps": {"text": True, "tools": True}, "engine": engine, "persona": {"brief": ""}}


# ── 步骤：工具调用 → 人话 ────────────────────────────────────────────────────

def test_describe_reads_paths_relative_and_counts_edits():
    r = steps.describe("Read", {"file_path": "/work/repo/src/todos.mjs"}, cwd="/work/repo")
    assert (r["label"], r["target"]) == ("读取", "src/todos.mjs")
    e = steps.describe("Edit", {"file_path": "/work/repo/src/a.ts", "old_string": "a\nb\nc", "new_string": "x"},
                       cwd="/work/repo")
    assert (e["verb"], e["add"], e["del"]) == ("edit", 1, 3)
    m = steps.describe("MultiEdit", {"file_path": "a.ts", "edits": [{"old_string": "a", "new_string": "b\nc"},
                                                                    {"old_string": "d", "new_string": "e"}]})
    assert (m["add"], m["del"]) == (3, 2)
    w = steps.describe("Write", {"file_path": "/elsewhere/deep/x/y/z.md", "content": "1\n2\n"})
    assert w["label"] == "新建" and w["add"] == 2 and w["target"] == "…/x/y/z.md"   # 工作目录外只留最后三段


def test_describe_patch_shell_search_data_and_unknown():
    patch = "*** Begin Patch\n*** Update File: src/export.ts\n@@\n-old\n+new\n+more\n*** End Patch"
    p = steps.describe("apply_patch", {"input": patch})
    assert (p["target"], p["add"], p["del"]) == ("src/export.ts", 2, 1)
    fc = steps.describe("file_change", {"changes": [{"path": "/r/a.ts"}, {"path": "/r/b.ts"}]}, cwd="/r")
    assert fc["target"] == "a.ts 等 2 个文件"
    sh = steps.describe("shell", {"command": "pnpm test export\nsecond line"})
    assert (sh["label"], sh["target"]) == ("运行", "pnpm test export")
    sh2 = steps.describe("Bash", {"command": ["bash", "-lc", "ls"]})
    assert sh2["target"] == "bash -lc ls"
    g = steps.describe("Grep", {"pattern": "TODO", "path": "/r/src"}, cwd="/r")
    assert g["target"] == "TODO · src"
    d = steps.describe("mcp__ivyea-ops__ivyea_datasource_call", {"source": "sorftime"})
    assert d["verb"] == "data" and "sorftime" in d["target"]
    u = steps.describe("weird_tool", {"x": 1})
    assert (u["label"], u["target"]) == ("调用", "weird_tool")
    assert len(steps.describe("Bash", {"command": "x" * 500})["target"]) <= steps.TARGET_MAX


def test_result_note_only_test_counts():
    assert steps.result_note("== 24 passed in 1.2s ==", True) == "24 passed"
    assert steps.result_note("3 failed, 8 passed", False) == "8 passed · 3 failed"
    assert steps.result_note("whatever secret output", True) == ""
    assert steps.result_note("boom", False) == "出错了"


def test_relay_sends_legacy_step_and_structured_tool():
    got: list[tuple[str, str]] = []
    steps.relay(lambda k, t: got.append((k, t)), [
        {"type": "tool_use", "name": "Read", "input": {"file_path": "a.py"}, "id": "t1"},
        {"type": "tool_result", "tool_use_id": "t1", "is_error": False, "content": "5 passed"},
    ], legacy=lambda n: f"调用了 {n}")
    assert got[0] == ("step", "调用了 Read")                 # 任务台照旧收到老的一行
    assert json.loads(got[1][1])["target"] == "a.py"
    assert json.loads(got[2][1]) == {"result_of": "t1", "status": "ok", "note": "5 passed"}
    steps.relay(None, [{"type": "tool_use", "name": "Read"}])  # 没人看进度：不报错


# ── 步骤记录 ─────────────────────────────────────────────────────────────────

def test_trace_matches_results_by_id_and_closes_previous_step():
    tr: list[dict[str, Any]] = []
    tr = trace.apply(tr, steps.describe("Read", {"file_path": "a"}, sid="1"))
    tr = trace.apply(tr, steps.describe("Bash", {"command": "pytest"}, sid="2"))
    assert tr[0]["status"] == "ok"                              # 新一步开始 = 上一步做完
    tr = trace.apply(tr, {"result_of": "2", "status": "error", "note": "1 failed"})
    assert (tr[1]["status"], tr[1]["note"]) == ("error", "1 failed")
    tr = trace.apply(tr, steps.describe("Edit", {"file_path": "a", "old_string": "x", "new_string": "y\nz"}))
    tr = trace.apply(tr, {"result_of": "", "status": "ok"})      # 不带编号的结果落到最近还在跑的那步
    assert tr[2]["status"] == "ok"
    assert trace.apply(tr, None) == tr and trace.apply(tr, {"foo": 1}) == tr
    assert trace.totals(tr) == {"files": 1, "add": 2, "del": 1, "steps": 3}


def test_trace_race_keeps_each_racer_apart_and_caps_length():
    tr = trace.apply([], steps.describe("Read", {"file_path": "a"}), by="claude")
    tr = trace.apply(tr, steps.describe("Read", {"file_path": "b"}), by="codex")
    assert [s["status"] for s in tr] == ["run", "run"]           # 两家各跑各的，互不收尾
    long = []
    for i in range(trace.TRACE_MAX + 15):
        long = trace.apply(long, steps.describe("Read", {"file_path": f"f{i}"}))
    assert len(long) == trace.TRACE_MAX and long[-1]["target"] == f"f{trace.TRACE_MAX + 14}"
    done = trace.finish([{"status": "run"}, {"status": "error"}], ok=True)
    assert [s["status"] for s in done] == ["ok", "error"]
    assert trace.finish([{"status": "run"}], ok=False)[0]["status"] == "error"


# ── 分身 ─────────────────────────────────────────────────────────────────────

def test_persona_create_dedupes_and_limits():
    a = personas.create("审查 员", "核对", "严格")
    assert a["id"].startswith(personas.PREFIX) and a["name"] == "审查员" and not a["auto"]
    assert personas.create("审查员")["id"] == a["id"]          # 同名（忽略空格）复用
    with pytest.raises(ValueError):
        personas.create("  ")
    for i in range(personas.MAX_PERSONAS - 1):
        personas.create(f"分身{i}")
    with pytest.raises(ValueError):
        personas.create("再来一个")
    with pytest.raises(ValueError):
        personas.update(a["id"], name="分身0")                 # 改名撞名
    assert personas.delete(a["id"]) and not personas.delete(a["id"])


def test_persona_ensure_caps_auto_and_reuses():
    personas.create("文案")
    made = personas.ensure([{"name": "文案"}, {"name": "调研员", "role": "取数"}, {"name": "a"}, {"name": "b"},
                            {"name": "c"}, {"name": "d"}], created_by="ivyea")
    assert set(made) == {"文案", "调研员", "a", "b"}             # 只看前 MAX_AUTO 个声明
    assert sum(1 for p in personas.all_personas() if p["auto"]) == 3   # 「文案」是人建的，不算自建
    p = personas.get(made["调研员"])
    assert p["created_by"] == "ivyea" and p["role"] == "取数"
    personas.update(made["a"], role="改了")
    assert not personas.get(made["a"])["auto"]                   # 人改过就算人的


def test_pick_engine_falls_back_to_what_works():
    assert personas.pick_engine({"engine": "claude"}, ["ivyea", "claude"], "ivyea") == ("claude", "")
    eng, note = personas.pick_engine({"engine": "codex"}, ["ivyea"], "ivyea")
    assert eng == "ivyea" and "跟随全局" in note
    eng, note = personas.pick_engine({"engine": ""}, ["claude"], "ivyea")
    assert eng == "claude" and "全局智能体现在用不了" in note   # 全局自己也挂了：别跟着一起不能用
    assert personas.pick_engine({"engine": ""}, [], "ivyea") == ("ivyea", "")


def test_roster_lists_personas_on_their_engine(monkeypatch):
    from app.services.agent_backends import registry
    from app.services.agent_backends.protocol import Capabilities

    class D:
        def __init__(self, i, label, ready):
            self.id, self.label, self.ready = i, label, ready
            self.problem, self.fix, self.model, self.provider = ("" if ready else "没登录"), "", "m-" + i, ""
            self.capabilities = Capabilities(text=True, tools=True)
    monkeypatch.setattr(registry, "detect_all", lambda fresh=False: [D("ivyea", "IvyeaAgent", True), D("codex", "Codex", False)])
    monkeypatch.setattr(registry, "current_id", lambda: "ivyea")
    p1 = personas.create("审查员")
    p2 = personas.create("写手", engine="codex")
    rs = roster.build()
    by = {b["id"]: b for b in rs}
    assert by["ivyea"]["engine"] == "ivyea" and by["ops"]["engine"] == "ops"
    r1, r2 = by[p1["id"]], by[p2["id"]]
    assert r1["kind"] == "agent" and r1["engine"] == "ivyea" and r1["ready"] and r1["caps"]["tools"]
    assert r2["engine"] == "ivyea" and r2["persona"]["engine"] == "codex" and r2["persona"]["engine_note"]
    assert roster.engine_of(p2["id"], rs) == "ivyea"
    assert personas.resolve(p2["id"])[0] == "ivyea"             # 执行用名册记下的那一家，和派活看到的一致


def test_runner_adds_persona_brief_and_refuses_deleted(monkeypatch):
    from app.services.agent_backends import registry
    seen: dict[str, Any] = {}

    class B:
        label = "IvyeaAgent"

        async def generate(self, req):
            seen["system"] = req.system
            yield "好"
    monkeypatch.setattr(registry, "get", lambda i: B())
    monkeypatch.setattr(registry, "current_id", lambda: "ivyea")
    p = personas.create("调研员", "取数", "数据要标来源")
    assert asyncio.run(runner.generate(p["id"], "原系统", "问")) == "好"
    assert seen["system"].startswith("原系统") and "调研员" in seen["system"] and "数据要标来源" in seen["system"]
    assert runner.label(p["id"]) == "调研员"
    personas.delete(p["id"])
    with pytest.raises(AgentError):
        asyncio.run(runner.generate(p["id"], "s", "p"))
    assert runner.label(p["id"]) == "（已删的分身）"


# ── 验收找人 / 派活 / 赛跑 ───────────────────────────────────────────────────

def test_reviewer_prefers_other_engine_then_twin_then_asks_for_one():
    rs = [PROG, IVYEA, CLAUDE, twin("p-1", "调研员")]
    assert assign.reviewer_for("p-1", rs) == ("claude", "")      # 另一家引擎（分身的引擎是 ivyea）
    assert assign.reviewer_for("ivyea", rs)[0] == "claude"
    solo = [PROG, IVYEA, twin("p-1", "调研员"), twin("p-2", "审查员", role="核对结果")]
    who, note = assign.reviewer_for("p-1", solo)
    assert who == "p-2" and note == assign.SAME_ENGINE_NOTE       # 像审查的优先，照实写明
    who, note = assign.reviewer_for("ivyea", [PROG, IVYEA, twin("p-9", "文案")])
    assert who == "p-9" and note == assign.SAME_ENGINE_NOTE
    assert assign.reviewer_for("ivyea", [PROG, IVYEA]) == ("", assign.NEED_REVIEWER)
    assert assign.reviewer_for("ops", [PROG, IVYEA])[0] == "ivyea"
    assert assign.reviewer_for("", [PROG])[0] == ""


def test_choose_counts_busy_by_engine():
    card = model.new_card("写点东西")
    rs = [PROG, IVYEA, twin("p-1", "文案"), CLAUDE]
    # ivyea 引擎正忙：它的分身也该让给 claude
    bot, _ = assign.choose(card, rs, {"ivyea": 1})
    assert bot == "claude"


def test_mentions_longest_match_and_leading_only():
    rs = [IVYEA, twin("p-1", "审查"), twin("p-2", "审查员"), CLAUDE]
    assert [b["id"] for b in prompts.mentioned("让 @审查员 看看，再请 @Claude Code 改", rs)] == ["p-2", "claude"]
    assert prompts.leading_mention("@审查 重看一遍", rs)["id"] == "p-1"
    assert prompts.leading_mention("请 @审查员 看", rs) is None
    assert prompts.leading_mention("@没有这个人 看", rs) is None


def test_plan_prompt_offers_self_bots_only_when_asked_and_binds_names():
    _, p0 = prompts.plan_prompt("目标 @审查员", [IVYEA, twin("p-2", "审查员")], [])
    assert "new:名字" not in p0 and "@审查员 = p-2" in p0
    _, p1 = prompts.plan_prompt("目标", [IVYEA], [], self_bots=4)
    assert "new:名字" in p1 and "最多 4 个" in p1
    assert prompts.engines_ready([PROG, IVYEA, twin("p-1", "x")]) == 1
    assert prompts.engines_ready([IVYEA, CLAUDE]) == 2
    cards = [{"bot": "new:调研员"}, {"bot": "审查员"}, {"bot": "new:不存在"}, {"bot": "ivyea"}]
    bound = prompts.bind_new_bots(cards, {"调研员": "p-a", "审查员": "p-b"})
    assert [c["bot"] for c in bound] == ["p-a", "p-b", "", "ivyea"]
    assert prompts.declared_bots({"bots": [{"name": " 文案 ", "role": "写"}, {"role": "没名字"}, "x"]}) == \
        [{"name": "文案", "role": "写", "brief": ""}]


# ── 用假智能体跑：只剩一家时 ─────────────────────────────────────────────────

class Solo:
    """只有 IvyeaAgent 能用的一台机器。拆任务时它声明要两个分身。"""

    def __init__(self) -> None:
        self.reviewers: list[str] = []
        self.ran: list[str] = []
        self.plan = {"title": "椅子文案", "note": "分工", "bots": [{"name": "调研员", "role": "取数"}],
                     "cards": [{"key": "c1", "title": "取数", "bot": "new:调研员", "accept": ["有月销"]}]}

    async def generate(self, bot, system, prompt, timeout=0, **kwargs):
        if "拆成任务白板" in system:
            return json.dumps(self.plan, ensure_ascii=False)
        if "验收员" in system:
            self.reviewers.append(bot)
            return json.dumps({"pass": True, "checks": [], "reason": "好", "fix": ""})
        if "汇报" in system:
            return "## 结论\n好"
        raise AssertionError(system)

    async def run_agent(self, bot, system, prompt, *, cwd, write, on_progress=None, **kw):
        self.ran.append(bot)
        if on_progress:
            on_progress("tool", json.dumps(steps.describe("Bash", {"command": "pytest"}, sid="s1")))
            on_progress("tool", json.dumps({"result_of": "s1", "status": "ok", "note": "8 passed"}))
        return runner.RunOutcome(text="月销 1234")


@pytest.fixture
def solo(monkeypatch):
    f = Solo()
    monkeypatch.setattr(runner, "generate", f.generate)
    monkeypatch.setattr(runner, "run_agent", f.run_agent)
    monkeypatch.setattr(runner, "program_tools", lambda p: [])
    monkeypatch.setattr(runner, "label", lambda b: b)
    monkeypatch.setattr(runner, "live_caps", lambda b: {"inject": False, "permissions": False})

    def build(fresh=False):
        agents = [dict(IVYEA)]
        return [dict(PROG), *agents, *roster._persona_rows(agents, "ivyea", {})]
    monkeypatch.setattr(roster, "build", build)

    async def notify(*a, **k):
        return None
    monkeypatch.setattr(state, "notify", notify)
    monkeypatch.setattr(scheduler, "TICK", 0.05)
    return f


async def _until(mid, pred, timeout=10.0):
    t = 0.0
    while t < timeout:
        m = store.load(mid)
        if m and pred(m):
            return m
        await asyncio.sleep(0.02)
        t += 0.02
    raise AssertionError(store.load(mid))


def test_solo_machine_builds_its_own_bots_and_never_self_reviews(solo):
    async def go():
        m = await service.create("给露营椅取数", OWNER, auto_start=True)
        waiting = await _until(m["id"], lambda x: x["status"] == "needs_you")
        card = waiting["cards"][0]
        assert card["needs"]["kind"] == "review" and card["reviews"][0]["advisory"]
        assert not card["reviews"][0]["independent"] and card["status"] != "done"
        await service.reply(m["id"], card["id"], "", "pass", OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    researcher = next(p for p in personas.all_personas() if p["name"] == "调研员")
    assert researcher["created_by"] == "ivyea" and researcher["auto"]
    c = m["cards"][0]
    assert c["assignee"] == researcher["id"] and solo.ran == [researcher["id"]]
    # 验收：没有别的引擎 → 同一引擎换个角色（IvyeaAgent 本身，用验收员的提示词、新开上下文），不是执行者自己
    assert solo.reviewers == ["ivyea"]
    assert c["reviews"][0]["by"] == "ivyea" and c["reviews"][0]["note"] == assign.SAME_ENGINE_NOTE
    # 步骤记录落进了卡片
    assert c["trace"][0]["label"] == "运行" and c["trace"][0]["note"] == "8 passed" and c["trace"][0]["status"] == "ok"
    texts = [e["text"] for e in store.events(m["id"])]
    assert any("给自己建了分身：调研员" in t for t in texts)


def test_solo_machine_without_bots_creates_a_reviewer(solo):
    solo.plan = {"title": "椅子", "cards": [{"key": "c1", "title": "取数", "bot": "ivyea", "accept": ["有月销"]}]}

    async def go():
        m = await service.create("给露营椅取数", OWNER, auto_start=True)
        waiting = await _until(m["id"], lambda x: x["status"] == "needs_you")
        card = waiting["cards"][0]
        assert card["needs"]["kind"] == "review" and card["reviews"][0]["advisory"]
        assert not card["reviews"][0]["independent"] and card["status"] != "done"
        await service.reply(m["id"], card["id"], "", "pass", OWNER)
        return await _until(m["id"], lambda x: x["status"] == "done")
    m = asyncio.run(go())
    reviewer = next(p for p in personas.all_personas() if p["name"] == "审查员")
    assert solo.ran == ["ivyea"] and solo.reviewers == [reviewer["id"]]   # 不再让 IvyeaAgent 自己核自己
    assert m["cards"][0]["reviews"][0]["note"] == assign.SAME_ENGINE_NOTE
    assert any("建了一个「审查员」分身" in e["text"] for e in store.events(m["id"]))


def test_race_between_twins_refused(solo):
    async def go():
        m = await service.create("给露营椅写一套标题", OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "draft")
        p = personas.create("写手")
        with pytest.raises(ServiceError) as e:
            await service.edit_card(m["id"], m["cards"][0]["id"], {"race": ["ivyea", p["id"]]}, OWNER)
        return e.value
    err = asyncio.run(go())
    assert "同一个引擎" in str(err.detail)


def test_steer_with_leading_mention_hands_off(solo):
    async def go():
        m = await service.create("给露营椅写一套标题", OWNER)
        m = await _until(m["id"], lambda x: x["status"] == "draft")
        p = personas.create("写手")
        r = await service.steer(m["id"], m["cards"][0]["id"], "@写手 换你来，口吻轻松点", OWNER)
        return r, p
    r, p = asyncio.run(go())
    c = r["mission"]["cards"][0]
    assert r["how"] == "handed" and c["assignee"] == p["id"] and c["assign_reason"] == "你在插话里点名"
    assert c["notes"][-1]["text"].startswith("@写手")


def test_summary_and_roster_show_the_current_step(solo):
    m = model.new_mission("目标", OWNER)
    c = model.new_card("跑测试")
    c["status"] = "running"
    m["cards"] = [c]
    store.save(m)
    state.live_tail[(m["id"], c["id"])] = {"text": "", "step": "", "trace": [steps.describe("Bash", {"command": "pnpm test"})]}
    try:
        assert service.summary(m)["now"] == "运行 pnpm test" and service.summary(m)["running"] == 1
    finally:
        state.live_tail.pop((m["id"], c["id"]), None)


# ── 守卫 ─────────────────────────────────────────────────────────────────────

def test_only_runner_resolves_personas_to_engines():
    """分身落到哪家只在 runner 里解析（personas.resolve），别的模块只认 bot id、不按分身分叉。"""
    root = Path(__file__).resolve().parents[1] / "app" / "services" / "bots"
    offenders = [p.name for p in root.glob("*.py")
                 if p.name not in ("runner.py", "personas.py") and "personas.resolve(" in p.read_text(encoding="utf-8")]
    assert not offenders, offenders
    touch = [p.name for p in root.glob("*.py")
             if p.name not in ("runner.py",) and "registry.get(" in p.read_text(encoding="utf-8")]
    assert not touch, f"只有 runner 调智能体：{touch}"


def test_execution_progress_turns_tool_events_into_trace():
    key = ("m-x", "c-x")

    async def go():
        state.live_tail[key] = {"text": "", "step": "", "trace": []}
        on = execution.progress("m-x", "c-x")
        on("tool", json.dumps(steps.describe("Read", {"file_path": "a.py"}, sid="1")))
        on("tool", "不是 JSON")
        return [s["target"] for s in state.live_tail[key]["trace"]]
    try:
        assert asyncio.run(go()) == ["a.py"]
    finally:
        state.live_tail.pop(key, None)



def test_review_unparsable_keeps_what_it_said(solo):
    """验收回了读不出来的东西（2026-12-16 生产真跑遇到，原文没留下查不了）：「需要你」里带上它回的开头。"""
    assert prompts.snippet("  第一行\n第二行  ") == "第一行 第二行"
    assert prompts.snippet("x" * 100, 10) == "x" * 10 + "…"
    assert prompts.snippet("") == "（空）"
    solo.plan = {"title": "椅子", "cards": [{"key": "c1", "title": "取数", "bot": "ivyea", "accept": ["有月销"]}]}
    plain = solo.generate

    async def chatty(bot, system, prompt, timeout=0, **kwargs):
        if "验收员" in system:
            return "我看了一下，整体没问题，可以通过。"
        return await plain(bot, system, prompt, timeout)
    solo.generate = chatty
    runner.generate = chatty    # monkeypatch 已经接管 runner.generate，测试结束会还原

    async def go():
        m = await service.create("给露营椅取数", OWNER, auto_start=True)
        return await _until(m["id"], lambda x: x["cards"] and x["cards"][0]["status"] == "needs_you")
    m = asyncio.run(go())
    c = m["cards"][0]
    assert c["needs"]["kind"] == "review"
    assert "读不出来" in c["needs"]["text"] and "我看了一下，整体没问题" in c["needs"]["text"]
