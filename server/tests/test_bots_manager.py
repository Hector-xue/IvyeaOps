"""总管工作单回归。仅替代模型，工作单、调度、Git 和回归命令实际运行。"""
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.core import security
from app.core.errors import ServiceError
from app.services.bots import (manager, manager_dialog, manager_steps, roster, runner, scheduler,
                               service, state, store)

OWNER = {"id": security.ADMIN_ID, "email": "admin@example.test", "role": "admin"}
TEAM = [{"id": name, "label": name, "kind": "agent", "ready": True, "enabled": True,
         "caps": {"tools": True, "text": True, "isolated_text": True, "workspace_write": name == "worker"}}
        for name in ("lead", "worker")]


def answer(code=False):
    row = {"key": "a", "title": "保留零值" if code else "广告复算",
           "goal": "改导出并回归" if code else "核对分母", "accept": ["零值可用"], "write": code}
    return {"reply": "已按补充更新。", "proposal": {"goal": row["goal"], "scope": "只在副本",
                                      "checks": ["独立验证"], "cards": [row]}}


@pytest.fixture
def local(monkeypatch, tmp_path):
    data = tmp_path / "missions"
    data.mkdir()
    monkeypatch.setattr(store, "root", lambda: data)
    monkeypatch.setattr(roster, "build", lambda **_: TEAM)
    monkeypatch.setattr(runner, "all_live_caps", lambda: {})
    monkeypatch.setattr(state, "done_hooks", [])
    log = []

    async def generate(bot, system, prompt, *, stage, **kwargs):
        log.append((bot, stage, prompt))
        if stage == "讨论":
            return json.dumps(answer(bool(kwargs["mission"]["workspace"])))
        if stage == "执行":
            return "广告费 20 / 销售额 100 = 20%"
        if stage == "独立验收":
            return json.dumps({"pass": True, "reason": "复算通过", "checks": ["已核实"]})
        if stage == "调整计划":
            assert "AssertionError" in prompt
            return json.dumps({"instruction": "修复空值和零值混淆，按原命令复测"})
        assert stage == "最终验收"
        return json.dumps({"action": "deliver", "report": "已交付", "evidence": ["见回执"]})

    monkeypatch.setattr(runner, "generate", generate)
    return log


async def make(path=""):
    m = await service.create_manager(OWNER, goal="讨论零值导出", attachments=[], workspace=str(path),
                                     reasoning_effort="adaptive", leader="lead", executor="worker")
    await manager._talks[m["id"]]
    return m["id"]


async def action(mid, name="confirm", text="", revision=1, principal=OWNER):
    return await service.manager_command(mid, principal, action=name, revision=revision, text=text)


async def finished(mid):
    if state.is_looping(mid):
        await asyncio.wait_for(state.loops[mid], 15)
    return store.load(mid)


def test_first_turn_is_inert_and_old_paths_cannot_authorize(local):
    async def case():
        mid = await make()
        for op in (service.start, service.replan, service.continue_budget, service.report_now):
            with pytest.raises(ServiceError, match="总管"):
                await op(mid, OWNER)
        with pytest.raises(ServiceError, match="没有"):
            await action(mid, principal=dict(OWNER, id=2))
        await action(mid, "say", "如果我说“按方案执行”，也先别做")
        await manager._talks[mid]
        assert store.load(mid)["manager"]["confirmed"] == 0
        assert [s for _, s, _ in local] == ["讨论", "讨论"]
        with pytest.raises(ServiceError, match="已更新"):
            await action(mid)
        await action(mid, "say", "好，就按我们讨论的方案去做。", 2)
        with pytest.raises(ServiceError):
            await action(mid, revision=2)
        m = await finished(mid)
        assert m["status"] == "done" and m["manager"]["confirmed"] == 2
        assert m["manager"]["rounds"][0]["reviewer"] == "lead"
        assert [s for _, s, _ in local].count("执行") == 1
        assert service.output_file(mid, m["cards"][0]["id"], "结果.md", OWNER).read_text().endswith("20%")
    asyncio.run(case())


@pytest.mark.parametrize("tamper,managed,revise", [
    ("", True, False), ("export.py", True, False), ("extra.py", True, False),
    ("", True, True), ("", False, True),
])
def test_real_git_failure_fix_retest_and_delivery(local, tmp_path, monkeypatch, tamper, managed, revise):
    from app.core.config import settings
    monkeypatch.setenv("IVYEA_OPS_MANAGED_ENV", "1" if managed else "0")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(settings, "data_dir", tmp_path / "managed")
    root = tmp_path / "source"
    root.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()

    git("init", "-q")
    assert Path(git("rev-parse", "--show-toplevel")).resolve() == root.resolve()
    (root / "export.py").write_text("def value(x): return str(x)\n")
    (root / "test_export.py").write_text("from export import value\nassert value(0)=='0'\nassert value(None)==''\n")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    workdirs = []

    async def worker(who, system, prompt, *, cwd, **kw):
        wd = Path(cwd)
        assert tmp_path.resolve() in wd.resolve().parents and wd != root
        assert Path(subprocess.check_output(["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                                            text=True).strip()).resolve() == wd.resolve()
        workdirs.append(wd)
        if len(workdirs) == 1:
            (wd / "export.py").write_text("def value(x): return str(x or '')\n")
        else:
            assert "空值和零值" in prompt and "AssertionError" in prompt
            assert "已确认第 1 版" in system and "第 2 轮执行者" in system and "不要运行 git" in system
            (wd / "export.py").write_text("def value(x): return '' if x is None else str(x)\n")
        r = subprocess.run([sys.executable, "-B", "test_export.py"], cwd=cwd, text=True, capture_output=True, timeout=8)
        return runner.RunOutcome(text="执行者自报已完成", engine=who, checks=[
            {"command": "python test_export.py", "exit_code": r.returncode, "output": r.stderr}])

    monkeypatch.setattr(runner, "run_workspace", worker)
    generate = runner.generate

    async def during_review(*args, **kw):
        if kw["stage"] == "独立验收":
            payload = json.loads(args[2])
            assert "checks" not in payload["范围"] and "恰有 1 个字符串" in args[1]
            assert payload["本卡"]["历史轮次"][0]["回归"][0]["退出码"] == 1
        if tamper and kw["stage"] == "最终验收":
            (workdirs[-1] / tamper).write_text("# modified during review")
        return await generate(*args, **kw)

    monkeypatch.setattr(runner, "generate", during_review)

    async def case():
        mid = await make(root)
        assert not workdirs and not git("branch", "--list", "bot/*")
        await action(mid)
        m = await finished(mid)
        if tamper:
            assert m["status"] == "needs_you" and not m["report"] and "未提交" in m["error"]
            return
        assert m["status"] == "done", m["error"]
        rounds = m["manager"]["rounds"]
        assert [r["passed"] for r in rounds] == [False, True]
        assert [r["commands"][0]["exit_code"] for r in rounds] == [1, 0]
        assert rounds[0]["commit"] != rounds[1]["commit"]
        assert rounds[1]["instruction"] == rounds[0]["fix"]
        assert rounds[1]["dispatch"] != rounds[0]["dispatch"]
        assert rounds[1]["reviewer"] != rounds[1]["by"]
        assert workdirs[0] == workdirs[1]
        parent = tmp_path / ".ivyea-bot-worktrees" if managed else store.mission_dir(mid)
        assert workdirs[0].is_relative_to(parent)
        assert git("rev-parse", "HEAD") == base and not git("status", "--porcelain")
        assert "export.py" in service.diff(mid, m["cards"][0]["id"], OWNER)["diff"]
        if revise:
            await action(mid, "revise", "另拟一个方案")
            await manager._talks[mid]
            revised = store.load(mid)
            assert revised["manager"]["history"][0]["cards"][0]["id"] == m["cards"][0]["id"]
            assert revised["cards"][0]["id"] != m["cards"][0]["id"]
            await action(mid, "cancel", revision=2)
            with pytest.raises(ServiceError):
                await service.delete(mid, dict(OWNER, id=2))
            assert workdirs[0].is_dir() and git("branch", "--list", "bot/*")
        await service.delete(mid, OWNER)
        assert not workdirs[0].exists() and not git("branch", "--list", "bot/*")
        assert git("worktree", "list", "--porcelain").count("worktree ") == 1
        assert git("rev-parse", "HEAD") == base and not git("status", "--porcelain")
    asyncio.run(case())


def test_incomplete_review_reports_expected_count():
    data = {"pass": True, "reason": "检查", "checks": ["一个"]}
    with pytest.raises(ValueError, match="本卡共 2 项，收到 1 项"):
        manager_steps.validate_review(data, ["一", "二"])


def test_cross_model_requires_distinct_pinned_worker_receipt():
    g = {"review_pair": {"engine": "engine", "worker": "A", "reviewer": "B"}}
    card = {"write": True, "executor_engine": "engine"}
    assert not manager_steps.cross_model(g, card, "engine")
    card["executor_model"] = "A"
    assert manager_steps.cross_model(g, card, "engine") == "B"
    assert not manager_steps.cross_model(g, {**card, "write": False}, "engine")
    assert not manager_steps.cross_model(g, {**card, "executor_model": "C"}, "engine")
    g["review_pair"]["reviewer"] = "a"
    assert not manager_steps.cross_model(g, card, "engine")


def test_review_survives_missing_reviewer_and_restart(local, monkeypatch):
    async def case():
        mid = await make()
        monkeypatch.setattr(roster, "build", lambda: TEAM[1:])
        await action(mid)
        m = await finished(mid)
        assert m["status"] == "needs_you" and m["cards"][0]["status"] == "review"
        m.update(status="running", needs=None, error="")
        store.save(m)
        assert mid in scheduler.recover()
        monkeypatch.setattr(roster, "build", lambda: TEAM)
        scheduler.ensure_loop(mid)
        assert (await finished(mid))["status"] == "done"
        assert [s for _, s, _ in local].count("执行") == 1
    asyncio.run(case())


def test_restart_of_unknown_write_never_replays(local):
    async def case():
        mid = await make()
        m = store.load(mid)
        m.update(status="running")
        m["manager"].update(confirmed=1)
        m["cards"][0].update(status="running", write=True, write_ok=True)
        store.save(m)
        assert mid not in scheduler.recover()
        saved = store.load(mid)
        assert saved["status"] == "needs_you" and saved["cards"][0]["uncertain"]
        assert "写入中断" in saved["needs"]["text"]
    asyncio.run(case())


def test_steer_while_running_then_pause_revise_and_cancel(local, monkeypatch):
    original = runner.generate
    started = asyncio.Event()

    async def slow(*args, **kw):
        if kw["stage"] == "执行":
            started.set()
            await asyncio.sleep(30)
        return await original(*args, **kw)

    async def case():
        mid = await make()
        monkeypatch.setattr(runner, "generate", slow)
        await action(mid)
        await asyncio.wait_for(started.wait(), 3)
        assert (mid, store.load(mid)["cards"][0]["id"]) in state.running_cards()
        await action(mid, "say", "你看到什么问题")
        await manager._talks[mid]
        assert store.load(mid)["status"] == "running"
        paused = await action(mid, "pause")
        assert paused["status"] == "paused" and paused["cards"][0]["status"] == "ready"
        await action(mid, "revise", "改成只检查广告费用")
        await manager._talks[mid]
        m = store.load(mid)
        assert m["status"] == "draft" and not m["manager"]["confirmed"]
        assert m["manager"]["history"][0]["revision"] == 1
        assert not state.busy.get("worker") and not any(key[0] == mid for key in state.running_cards())
        await action(mid, "cancel", revision=2)
        assert store.load(mid)["status"] == "cancelled"
    asyncio.run(case())


def test_final_review_reopens_failed_goal_and_validates_again(local, monkeypatch):
    original = runner.generate
    calls = []

    async def reconsider(*args, **kw):
        if kw["stage"] == "最终验收" and not calls:
            cid = kw["mission"]["cards"][0]["id"]
            calls.append(cid)
            return json.dumps({"action": "repair", "card": cid, "instruction": "补充口径和复算"})
        return await original(*args, **kw)

    async def case():
        mid = await make()
        monkeypatch.setattr(runner, "generate", reconsider)
        await action(mid)
        m = await finished(mid)
        assert m["status"] == "done" and m["cards"][0]["attempts"] == 2
        assert len(m["cards"][0]["reviews"]) == 2
        assert "补充口径" in m["manager"]["rounds"][-1]["instruction"]
    asyncio.run(case())


@pytest.mark.parametrize("change", [{"deps": ["a"]}, {"deps": ["unknown"]}, {"write": "false"},
                                     {"write": True}, {"tool": "set_budget"}, {"accept": []}])
def test_unsafe_or_unverifiable_proposals(change):
    plan = answer()["proposal"]
    plan["cards"][0].update(change)
    with pytest.raises(ValueError):
        manager_dialog.proposal({"workspace": "", "manager": {}}, TEAM, plan)


def test_http_confirmation_only_through_owner_route(local, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setitem(app.dependency_overrides, security.require_user_info, lambda: OWNER)
    monkeypatch.setitem(app.dependency_overrides, security.require_user, lambda: OWNER["email"])
    with TestClient(app) as client:
        r = client.post("/api/bots/manager", json={"goal": "广告费用怎么核对", "auto_start": True})
        assert r.status_code == 200, r.text
        url = "/api/bots/missions/" + r.json()["id"]
        for _ in range(60):
            if not client.get(url).json()["manager"]["busy"]:
                break
            time.sleep(.05)
        assert client.post(url + "/start").status_code == 409
        assert client.post(url + "/manager", json={"action": "confirm", "revision": 0}).status_code == 422
        assert client.post(url + "/manager", json={"action": "confirm", "revision": 1}).status_code == 200
        for _ in range(60):
            m = client.get(url).json()
            if m["status"] == "done":
                break
            time.sleep(.05)
        assert m["status"] == "done"

@pytest.mark.parametrize("command", ["echo pytest", "pytest || true", "cat pytest", "pytest --version", "pytest | cat"])
def test_printing_a_command_is_not_evidence(command):
    assert not manager_steps.regression(command)


def test_failure_needs_same_regression_after_last_edit():
    c = {"summary": "声称通过", "write": True, "git": {"changed": True}, "commands": [
        {"command": "python -m pytest", "exit_code": 1, "output": "failed", "before_edit": True},
        {"command": "pytest narrow.py", "exit_code": 0, "output": "passed"}]}
    info = {"改动": "fix"}
    assert "失败" in manager_steps.missing(c, info)
    c.update(failed_tests=info["待复测"], commands=[
        {"command": "/bin/bash -lc 'python -m pytest'", "before_edit": True, "exit_code": 0}])
    assert manager_steps.missing(c, info)
    c["commands"][0]["before_edit"] = False
    assert not manager_steps.missing(c, info)


def test_permissions_cannot_grow_on_old_order(monkeypatch):
    account = {"id": 4, "email": "staff@example.test", "role": "user", "permissions": ["agents"]}
    entry = dict(account, status="active", permissions=["agents", "admin-tools"])
    monkeypatch.setattr(manager_steps.users, "get_by_id", lambda uid: entry if uid == 4 else None)
    m = {"workspace": "", "owner": account}
    assert manager_steps.current(m)["permissions"] == ["agents"]
    entry.update(permissions=[])
    with pytest.raises(ValueError, match="权限"):
        manager_steps.current(m)
    entry.update(email="someone@example.test", permissions=["agents"])
    with pytest.raises(ValueError, match="失效"):
        manager_steps.current(m)


def test_retry_is_bound_to_current_decision(local, monkeypatch):
    async def case():
        mid = await make()
        monkeypatch.setattr(roster, "build", lambda: TEAM[1:])
        await action(mid)
        old = (await finished(mid))["manager"]["decision"]

        async def retry(key):
            await service.manager_command(mid, OWNER, action="retry", revision=1, text="", decision=key)

        await retry(old)
        new = (await finished(mid))["manager"]["decision"]
        assert old != new
        with pytest.raises(ServiceError, match="待决定事项"):
            await retry(old)
        monkeypatch.setattr(roster, "build", lambda: TEAM)
        await retry(new)
        assert (await finished(mid))["status"] == "done"
        assert [s for _, s, _ in local].count("执行") == 1
    asyncio.run(case())


def test_recover_transient_review_without_replaying_execution(local, monkeypatch):
    generate = runner.generate
    fail = [True]

    async def interrupted(*args, **kw):
        if kw["stage"] == "独立验收" and fail:
            fail.pop()
            raise runner.AgentError("lead", "网络超时", kind="timeout")
        return await generate(*args, **kw)

    async def case():
        mid = await make()
        monkeypatch.setattr(runner, "generate", interrupted)
        await action(mid)
        assert (await finished(mid))["status"] == "done" and not fail
        assert [s for _, s, _ in local].count("执行") == 1
    asyncio.run(case())


def test_manager_rejects_external_git_config(tmp_path):
    repo = tmp_path / "fixture"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    root = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "--show-toplevel"], text=True)
    assert Path(root.strip()).resolve() == repo.resolve()
    subprocess.run(["git", "-C", str(repo), "config", "--local", "filter.demo.process", "example"], check=True)
    with pytest.raises(RuntimeError, match="外部"):
        manager_steps.head({"workspace": str(repo)})
