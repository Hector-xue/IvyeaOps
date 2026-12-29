"""统一报告任务的内存引用与用户文件夹保持一致。"""
import asyncio
from types import SimpleNamespace

import pytest

from app.services.insight import jobs


@pytest.fixture
def job_env(monkeypatch, tmp_path):
    async def run(ctx, params):
        await asyncio.sleep(0.02)
        return {"doc": {"title": "fixture", "sections": []}}

    monkeypatch.setitem(jobs.KINDS, "sample", jobs.Kind(
        key="sample", label="sample", group="market", steps=[],
        run=run, estimate=lambda _: 0, title=lambda p: p["title"]))
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    owner = [a]
    monkeypatch.setattr(jobs, "root_dir", lambda: owner[0])
    monkeypatch.setattr(jobs, "uuid", SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="a1" * 16)))
    return owner, b


def test_job_cancel_cannot_cross_owner_even_with_same_id(job_env):
    owner, b = job_env

    async def check():
        a = owner[0]
        jid = jobs.create("sample", {"title": "A"})["id"]
        await asyncio.sleep(0)
        owner[0] = b
        assert jobs.create("sample", {"title": "B"})["id"] == jid
        await asyncio.sleep(0)
        owner[0] = a
        assert jobs.cancel(jid)
        await asyncio.sleep(0.05)
        assert jobs.get(jid)["status"] == "cancelled"
        owner[0] = b
        assert jobs.get(jid)["status"] == "done"
        assert jobs.get(jid)["title"] == "B"

    asyncio.run(check())


def test_deleted_job_not_recreated_by_cancel_callback(job_env):
    async def check():
        jid = jobs.create("sample", {"title": "A"})["id"]
        await asyncio.sleep(0)
        assert jobs.delete(jid)
        await asyncio.sleep(0.05)
        assert jobs.get(jid) is None
        assert jobs.list_jobs() == []

    asyncio.run(check())


def test_job_id_collision_does_not_replace_report(job_env):
    async def check():
        jid = jobs.create("sample", {"title": "A"})["id"]
        assert (await jobs.wait(jid))["status"] == "done"
        with pytest.raises(ValueError, match="编号"):
            jobs.create("sample", {"title": "B"})
        assert jobs.get(jid)["title"] == "A"

    asyncio.run(check())


@pytest.fixture
def protected(monkeypatch, tmp_path):
    from app.core import security, users
    from app.core.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(security.settings, "data_dir", tmp_path)
    monkeypatch.setattr(users, "_DB", tmp_path / "users.sqlite3")
    users.init_db()
    uid = users.create_user("report@example.invalid", "synthetic")["id"]
    users.set_status(uid, "active")
    users.set_permissions(uid, "", ["tools"])
    cookie = security.issue_session(uid, "user")
    actor = users.get_by_id(uid)
    owner = security.current_user.set(actor)
    session = security.current_session.set(security.session_digest(cookie))
    try:
        yield uid, cookie, actor
    finally:
        security.current_user.reset(owner)
        security.current_session.reset(session)


def _probe(monkeypatch, run):
    monkeypatch.setitem(jobs.KINDS, "probe", jobs.Kind(
        key="probe", label="probe", group="market", steps=[], run=run,
        estimate=lambda _: 0, title=lambda _: "probe", extra={"module": "tools"}))


def test_queued_logout_prevents_execution(protected, monkeypatch):
    from app.core import security

    _, cookie, _ = protected
    called = []

    async def run(ctx, params):
        called.append(True)
        return {"doc": {"title": "restricted", "sections": []}}

    async def check():
        _probe(monkeypatch, run)
        jid = jobs.create("probe", {})["id"]
        security.revoke_session(cookie)
        assert (await jobs.wait(jid))["status"] == "failed"
        assert called == []

    asyncio.run(check())


def test_revoked_during_work_never_publishes(protected, monkeypatch):
    from app.core import users

    uid, _, _ = protected

    async def run(ctx, params):
        users.set_permissions(uid, "", [])
        return {"doc": {"title": "restricted", "sections": []}}

    async def check():
        _probe(monkeypatch, run)
        jid = jobs.create("probe", {})["id"]
        result = await jobs.wait(jid)
        assert result["status"] == "failed"
        assert not result["report_md"] and result["result"] is None
        assert not (jobs.root_dir() / jid / "result.json").exists()

    asyncio.run(check())


def test_other_process_skips_live_jobs_and_retired_kind_stays_private(protected, monkeypatch):
    import os
    from pathlib import Path
    import subprocess
    import sys

    from fastapi import HTTPException
    from app.core import security
    from app.routers import insight

    _, _, actor = protected

    async def run(ctx, params):
        subprocess.run([sys.executable, "-B", "-c", "from app.services.insight.jobs import "
                        "sweep_interrupted; assert sweep_interrupted() == 0"],
                       env={**os.environ, "IVYEA_OPS_DATA_DIR": str(security.settings.data_dir)},
                       cwd=Path(__file__).resolve().parents[1], timeout=15, check=True)
        return {"doc": {"title": "restricted", "sections": []}}

    async def check():
        _probe(monkeypatch, run)
        jid = jobs.create("probe", {})["id"]
        assert (await jobs.wait(jid))["status"] == "done"
        assert (await insight.download(jid, fmt="md", cu=actor)).body
        del jobs.KINDS["probe"]
        for handler in (insight.get_job, insight.download, insight.delete_job, insight.cancel_job):
            with pytest.raises(HTTPException) as denied:
                await handler(jid, cu=actor)
            assert denied.value.status_code in (403, 404, 409)
        assert jobs.get(jid)["status"] == "done"

    asyncio.run(check())


def test_agent_keyword_lookup_cannot_read_another_module(protected, monkeypatch):
    from app.core import users
    from app.core.errors import ServiceError
    from app.services import ivyea_ops_tools

    uid, _, _ = protected

    async def run(ctx, params):
        return {"doc": {"title": "restricted", "sections": []}}

    async def check():
        _probe(monkeypatch, run)
        jid = jobs.create("probe", {})["id"]
        assert (await jobs.wait(jid))["report_md"]
        users.set_permissions(uid, "", ["playbook"])
        with pytest.raises(ServiceError) as rejected:
            await ivyea_ops_tools._keyword_strategy({"job_id": jid})
        assert rejected.value.status_code == 404
        assert "restricted" not in rejected.value.detail

    asyncio.run(check())


def test_job_history_and_restart_ignore_other_owners_links(tmp_path, monkeypatch):
    import json
    from app.core.config import settings

    root = tmp_path / "owner"
    jobs_dir = root / "insight"
    jobs_dir.mkdir(parents=True)
    monkeypatch.setattr(settings, "data_dir", root)
    monkeypatch.setattr(jobs, "root_dir", lambda: jobs_dir)
    source = tmp_path / "other"
    source.mkdir()
    meta = source / "meta.json"
    meta.write_text(json.dumps({"id": "job1", "status": "running", "title": "other"}))
    (jobs_dir / "job1").symlink_to(source, target_is_directory=True)
    assert jobs.sweep_interrupted() == 0
    assert json.loads(meta.read_text())["status"] == "running"
    assert jobs.get("job1") is None and jobs.list_jobs() == []
    assert not jobs.delete("job1")
    own = jobs_dir / "job2"
    own.mkdir()
    (own / "meta.json").write_text(json.dumps({"id": "job2", "status": "done"}))
    (own / "report.md").symlink_to(meta)
    (own / "result.json").symlink_to(meta)
    assert not jobs.get("job2")["report_md"] and jobs.get("job2")["result"] is None
    assert meta.is_file() and (jobs_dir / "job1").is_symlink()


@pytest.mark.parametrize("broken", [b'["private-value"]', b'{"status":"running","steps":["private-value"]}'])
def test_restart_preserves_malformed_file_and_reconciles_other_tasks(tmp_path, monkeypatch, caplog, broken):
    import json
    from app.core.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    base = tmp_path / "insight"
    monkeypatch.setattr(jobs, "root_dir", lambda: base)
    bad = base / "bad" / "meta.json"
    good = base / "good" / "meta.json"
    bad.parent.mkdir(parents=True)
    good.parent.mkdir()
    bad.write_bytes(broken)
    good.write_text(json.dumps({"id": "good", "status": "running", "steps": [{"status": "pending"}]}))
    assert jobs.sweep_interrupted() == 1
    assert jobs.sweep_interrupted() == 0
    assert jobs.get("bad") is None and bad.read_bytes() == broken
    assert jobs.get("good")["status"] == "failed"
    assert jobs.get("good")["steps"][0]["status"] == "skipped"
    assert [item["id"] for item in jobs.list_jobs()] == ["good"]
    assert "报告文件无法核验" in caplog.text and "private-value" not in caplog.text
