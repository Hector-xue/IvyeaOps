"""盯 PR 检查（ADR-0084）：没过 → 日志带回卡片进「需要你」；让它修 → 同一分支重做、验收过了再推、接着盯。

gh / git 推送都替换掉（gitwork.gh / gitwork.push），不碰网络。
"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest

from app.services.bots import ci, external, gitwork, service, state, store
from app.services.bots.model import new_card, new_mission
from test_bots import OWNER, _until
import test_bots

fake = test_bots.fake


@pytest.fixture(autouse=True)
def _clean():
    def wipe():
        for d in store.root().iterdir():
            shutil.rmtree(d, ignore_errors=True)
        state.busy.clear()
    wipe()
    yield
    wipe()


def test_verdict_and_runs():
    assert ci.verdict([]) == "none"
    assert ci.verdict([{"bucket": "pass"}, {"bucket": "skipping"}]) == "passed"
    assert ci.verdict([{"bucket": "pass"}, {"bucket": "pending"}]) == "pending"
    assert ci.verdict([{"bucket": "pending"}, {"bucket": "fail"}]) == "failed"
    rows = [{"bucket": "fail", "link": "https://github.com/o/r/actions/runs/77/job/1"},
            {"bucket": "fail", "link": "https://github.com/o/r/actions/runs/77/job/2"},
            {"bucket": "pass", "link": "https://github.com/o/r/actions/runs/88/job/3"}]
    assert ci.failed_runs(rows) == ["77"]
    assert ci.clip_log("x" * 10, 4) == "…（前面略）\nxxxx"
    assert "test_a 挂了" in ci.fix_note({"failed": ["test"], "log": "test_a 挂了"})


def _mission_with_pr() -> tuple[str, str]:
    m = new_mission("修导出按钮", OWNER)
    m["workspace"] = "/repo"
    m["status"] = "done"
    c = new_card("修导出", accept=["x"], assignee="ivyea", write=True)
    c["status"] = "done"
    c["summary"] = "改好了"
    c["write_ok"] = True                      # 当初批准过写文件
    c["git"] = {"branch": "bot/m/c", "base": "b0", "path": "/wt", "commit": "c1", "files": [], "changed": True,
                "merged": "", "pr": "https://github.com/o/r/pull/5", "ci": ci.initial()}
    m["cards"] = [c]
    store.save(m)
    return m["id"], c["id"]


class FakeGh:
    def __init__(self):
        self.checks: list[dict] = [{"name": "test", "bucket": "pending", "link": ""}]
        self.calls: list[tuple] = []
        self.view: dict = {"state": "OPEN", "author": {"login": "bot-account"}, "reviews": [], "comments": []}
        self.inline: list[dict] = []

    def __call__(self, workspace, *args, timeout=120):
        self.calls.append(args)
        if args[:2] == ("pr", "checks"):
            return (8 if any(c["bucket"] != "pass" for c in self.checks) else 0), json.dumps(self.checks), ""
        if args[:2] == ("run", "view"):
            return 0, "AssertionError: 导出的 CSV 少了一列", ""
        if args[:2] == ("pr", "view"):
            return 0, json.dumps(self.view), ""
        if args[0] == "api" and args[1].endswith("/pulls/5/comments"):
            return 0, json.dumps(self.inline), ""
        return 0, "", ""


def test_failed_check_parks_card_then_fix_pushes_and_rewatches(fake, monkeypatch, tmp_path):
    gh = FakeGh()
    pushed: list[str] = []
    monkeypatch.setattr(gitwork, "gh", gh)
    monkeypatch.setattr(gitwork, "push", lambda ws, br: pushed.append(br))
    mid, cid = _mission_with_pr()

    async def go():
        assert await ci.sweep() == 1
        c = store.load(mid)["cards"][0]
        assert c["git"]["ci"]["state"] == "pending" and c["status"] == "done"          # 还在跑：接着等
        gh.checks = [{"name": "test", "bucket": "fail", "link": "https://github.com/o/r/actions/runs/77/job/1"},
                     {"name": "lint", "bucket": "pass", "link": ""}]
        await ci.sweep()
        m = store.load(mid)
        c = m["cards"][0]
        assert c["status"] == "needs_you" and c["needs"]["kind"] == "ci" and c["needs"]["link"].endswith("/pull/5")
        assert c["git"]["ci"]["failed"] == ["test"] and "少了一列" in c["git"]["ci"]["log"]
        assert m["status"] == "needs_you"
        assert any(e == "bot.ci" for e, _ in fake.sent)

        # 让它修：它在同一个分支上重做，验收过了以后推上去、接着盯
        async def commit(mid_, c_, g, workdir):
            return {**g, "commit": "c2", "files": [], "changed": True, "merged": "", "pr": ""}
        monkeypatch.setattr("app.services.bots.execution._git_commit", commit)

        async def git_dir(mid_, m_, c_, suffix=""):
            return {"path": str(tmp_path), "branch": "bot/m/c", "base": "b0"}
        monkeypatch.setattr("app.services.bots.execution._git_dir", git_dir)
        await service.ci_fix(mid, cid, OWNER)
        m = await _until(mid, lambda x: x["status"] == "done")
        c = m["cards"][0]
        assert "少了一列" in fake.agent_calls[-1][1]                                   # 日志交给它了
        assert c["git"]["pr"].endswith("/pull/5") and c["git"]["ci"]["state"] == "fixing"  # PR 和盯的状态没丢
        await ci.sweep()
        c = store.load(mid)["cards"][0]
        assert pushed == ["bot/m/c"] and c["git"]["ci"]["state"] == "pending" and c["git"]["ci"]["pushed"] == "c2"
        gh.checks = [{"name": "test", "bucket": "pass", "link": ""}]
        await ci.sweep()
        assert store.load(mid)["cards"][0]["git"]["ci"]["state"] == "passed"
        assert await ci.sweep() == 1                                                    # 检查过了还看评审
        gh.view["state"] = "MERGED"
        await ci.sweep()
        assert store.load(mid)["cards"][0]["git"]["ci"]["state"] == "closed"
        assert await ci.sweep() == 0                                                    # 合并了就不盯了
    asyncio.run(go())


def test_feedback_of_filters_author_old_and_bare_approvals():
    view = {"author": {"login": "me"}, "reviews": [
        {"author": {"login": "amy"}, "state": "CHANGES_REQUESTED", "body": "", "submittedAt": "2026-12-16T10:00:00Z"},
        {"author": {"login": "bob"}, "state": "APPROVED", "body": "", "submittedAt": "2026-12-16T10:01:00Z"},
        {"author": {"login": "me"}, "state": "COMMENTED", "body": "我自己说的", "submittedAt": "2026-12-16T10:02:00Z"},
        {"author": {"login": "amy"}, "state": "COMMENTED", "body": "旧的", "submittedAt": "2026-12-01T10:00:00Z"}],
        "comments": [{"author": {"login": "cat"}, "body": "导出要带表头", "createdAt": "2026-12-16T10:03:00Z"}]}
    inline = [{"user": {"login": "amy"}, "body": "这里少判空", "path": "src/a.ts", "line": 12, "created_at": "2026-12-16T10:04:00Z"}]
    since = ci._ts("2026-12-15T00:00:00Z")
    got = ci.feedback_of(view, inline, since)
    assert [(x["who"], x["kind"]) for x in got] == [("amy", "changes"), ("cat", "comment"), ("amy", "line")]
    assert got[0]["text"] == "要求修改" and got[2]["where"] == "src/a.ts:12"
    txt = ci.fix_note({"state": "changes", "feedback": got})
    assert "src/a.ts:12" in txt and "导出要带表头" in txt and external.OPEN in txt         # 意见按外来内容包起来
    assert ci.feedback_of(view, inline, ci._ts("2026-12-17T00:00:00Z")) == []


def test_review_feedback_parks_card_and_fix_hands_it_over(fake, monkeypatch, tmp_path):
    gh = FakeGh()
    gh.checks = [{"name": "test", "bucket": "pass", "link": ""}]
    monkeypatch.setattr(gitwork, "gh", gh)
    monkeypatch.setattr(gitwork, "push", lambda ws, br: None)
    mid, cid = _mission_with_pr()

    async def go():
        await ci.sweep()
        assert store.load(mid)["cards"][0]["git"]["ci"]["state"] == "passed"
        gh.inline = [{"user": {"login": "amy"}, "body": "金额要保留两位小数", "path": "src/x.ts", "line": 3,
                      "created_at": "2099-01-01T00:00:00Z"}]
        gh.view["comments"] = [{"author": {"login": "bot-account"}, "body": "我自己的评论不算", "createdAt": "2099-01-01T00:00:00Z"}]
        await ci.sweep()
        m = store.load(mid)
        c = m["cards"][0]
        assert c["status"] == "needs_you" and c["needs"]["kind"] == "ci" and "1 条新的评审意见" in c["needs"]["text"]
        assert c["git"]["ci"]["state"] == "changes" and [x["who"] for x in c["git"]["ci"]["feedback"]] == ["amy"]
        await ci.sweep()                                                                 # 看过的不再算新的
        assert len(store.load(mid)["cards"][0]["git"]["ci"]["feedback"]) == 1

        async def commit(mid_, c_, g, workdir):
            return {**g, "commit": "c2", "files": [], "changed": True, "merged": "", "pr": ""}
        monkeypatch.setattr("app.services.bots.execution._git_commit", commit)

        async def git_dir(mid_, m_, c_, suffix=""):
            return {"path": str(tmp_path), "branch": "bot/m/c", "base": "b0"}
        monkeypatch.setattr("app.services.bots.execution._git_dir", git_dir)
        await service.ci_fix(mid, cid, OWNER)
        await _until(mid, lambda x: x["status"] == "done")
        assert "金额要保留两位小数" in fake.agent_calls[-1][1] and "src/x.ts:3" in fake.agent_calls[-1][1]
    asyncio.run(go())


def test_stop_watching(fake, monkeypatch):
    gh = FakeGh()
    gh.checks = [{"name": "test", "bucket": "fail", "link": ""}]
    monkeypatch.setattr(gitwork, "gh", gh)
    mid, cid = _mission_with_pr()

    async def go():
        await ci.sweep()
        assert store.load(mid)["status"] == "needs_you"
        v = await service.ci_stop(mid, cid, OWNER)
        assert v["cards"][0]["git"]["ci"]["state"] == "off" and v["cards"][0]["status"] == "done"
        assert store.load(mid)["status"] == "done"
        assert await ci.sweep() == 0
        from app.core.errors import ServiceError
        with pytest.raises(ServiceError):
            await service.ci_fix(mid, cid, OWNER)
    asyncio.run(go())


def test_no_checks_gives_up_after_a_while(fake, monkeypatch):
    def gh(workspace, *args, timeout=120):
        return 1, "", "no checks reported on the 'x' branch"
    monkeypatch.setattr(gitwork, "gh", gh)
    mid, cid = _mission_with_pr()

    def age(x):
        x["cards"][0]["git"]["ci"]["since"] = 1.0
    m = store.load(mid)
    age(m)
    store.save(m)
    asyncio.run(ci.sweep())
    assert store.load(mid)["cards"][0]["git"]["ci"]["state"] == "none"
