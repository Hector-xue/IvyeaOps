"""Config self-check probes + IvyeaAgent upgrade-from-IvyeaOps."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.services import settings_test as st
from app.services import ivyea_agent_service as svc


def test_catchall_is_graceful_not_scary(monkeypatch):
    monkeypatch.setattr(st, "_hub_get", lambda k: "")
    # a setting with no online test + a value → soft-ok, never "未知配置项"
    r = asyncio.run(st.test_value("ivyea_agent_auto_start", "True"))
    assert r["ok"] is True and "未知配置项" not in r["detail"]
    # empty → clear "not configured"
    r2 = asyncio.run(st.test_value("whatever_key", ""))
    assert r2["ok"] is False and "未配置" in r2["detail"]


def test_self_check_returns_matrix(monkeypatch):
    from app.services import image_model
    monkeypatch.setattr(image_model._hs, "load", lambda: {"image_source": "api"})
    monkeypatch.setattr(st, "_hub_get", lambda k: "https://img.example/v1" if k == "image_base_url" else "")

    async def probe(base=""):
        return {"ok": True, "detail": "接口可达"}
    monkeypatch.setattr(st, "_probe_image_gen", probe)
    res = asyncio.run(st.self_check())
    assert res["total"] == len(st._SELF_CHECK_KEYS)
    by_key = {r["key"]: r for r in res["results"]}
    assert by_key["image_base_url"]["status"] == "ok"
    assert by_key["sorftime_key"]["status"] == "skip"   # not configured


def test_upgrade_agent_prefers_self_update_and_restarts(monkeypatch):
    # **必须钉死**：upgrade_agent 会去 GitHub API 取最新 release tag，取不到就直接
    # ok=False 中止。不钉的话这条用例的成败取决于跑测试时的网络和 API 限流 ——
    # 实测 macOS runner 上被限流，同一个 PR 里 ubuntu/windows 全过、macOS 两条齐挂。
    monkeypatch.setattr(svc, "latest_agent_version", lambda: "v1.15.0")
    monkeypatch.setattr(svc, "_find_ivyea_cli", lambda: "/root/.local/bin/ivyea")
    monkeypatch.setattr(svc, "_venv_python", lambda cli: "/usr/bin/python")
    versions = iter(["1.0.23", "1.0.24"])
    # version now comes from the installed package (not the possibly-stale serve)
    monkeypatch.setattr(svc, "_installed_agent_version", lambda py: next(versions))
    ran = []

    def fake_run(cmd, timeout=300.0):
        ran.append(cmd)
        return {"cmd": " ".join(cmd[:4]), "returncode": 0, "stdout": "", "stderr": ""}
    monkeypatch.setattr(svc, "_run_step", fake_run)
    monkeypatch.setattr(svc, "start_local_service", lambda: {"ok": True})

    r = svc.upgrade_agent()
    assert r["ok"] is True and r["before"] == "1.0.23" and r["after"] == "1.0.24"
    assert ran[0][-2:] == ["self", "update"]              # updater 自选 git pull/pip
    assert not any("pip" in " ".join(c) for c in ran)     # 成功则不再碰 pip
    assert any("service-stop" in " ".join(c) for c in ran)  # serve restart


def test_upgrade_agent_falls_back_to_pip_when_self_update_unavailable(monkeypatch):
    monkeypatch.setattr(svc, "latest_agent_version", lambda: "v1.15.0")   # 同上，别出网
    monkeypatch.setattr(svc, "_find_ivyea_cli", lambda: "/root/.local/bin/ivyea")
    monkeypatch.setattr(svc, "_venv_python", lambda cli: "/usr/bin/python")
    versions = iter(["1.0.23", "1.0.24"])
    monkeypatch.setattr(svc, "_installed_agent_version", lambda py: next(versions))
    ran = []

    def fake_run(cmd, timeout=300.0):
        ran.append(cmd)
        # 老版本 agent 不认识 self update → 非零退出，触发 pip 回退
        rc = 2 if cmd[-2:] == ["self", "update"] else 0
        return {"cmd": " ".join(cmd[:4]), "returncode": rc, "stdout": "", "stderr": ""}
    monkeypatch.setattr(svc, "_run_step", fake_run)
    monkeypatch.setattr(svc, "start_local_service", lambda: {"ok": True})

    r = svc.upgrade_agent()
    assert r["ok"] is True and r["before"] == "1.0.23" and r["after"] == "1.0.24"
    pip_cmd = " ".join(ran[1])
    assert "pip" in pip_cmd and "--no-cache-dir" in pip_cmd and "--force-reinstall" in pip_cmd


def test_upgrade_agent_no_cli(monkeypatch):
    monkeypatch.setattr(svc, "_find_ivyea_cli", lambda: "")
    r = svc.upgrade_agent()
    assert r["ok"] is False and "未找到" in r["error"]


def test_auto_sync_skips_editable_install(monkeypatch):
    monkeypatch.setattr(svc, "_agent_is_editable", lambda: True)
    called = []
    monkeypatch.setattr(svc, "upgrade_agent", lambda: called.append(1) or {})
    svc.maybe_sync_agent_on_upgrade()
    import time
    time.sleep(0.1)
    assert called == []  # dev/source install must never be auto-clobbered


def test_auto_sync_runs_once_on_version_change(monkeypatch, tmp_path):
    import time
    from app.core import hub_settings
    from app.core.config import settings as ops_settings
    import app.core.version as ver
    monkeypatch.setattr(svc, "_agent_is_editable", lambda: False)
    monkeypatch.setattr(hub_settings, "get", lambda k=None: True)
    monkeypatch.setattr(ver, "app_version", lambda: "v1.1.69")
    monkeypatch.setattr(ops_settings, "data_dir", tmp_path)
    calls = []
    monkeypatch.setattr(svc, "upgrade_agent",
                        lambda: calls.append(1) or {"ok": True, "before": "1.0.19", "after": "1.0.24"})

    svc.maybe_sync_agent_on_upgrade()
    marker = tmp_path / "agent_sync.json"
    for _ in range(200):  # up to 10s — daemon thread can be starved under full-suite load
        if marker.exists():
            break
        time.sleep(0.05)
    assert marker.exists() and len(calls) == 1
    # same version on next boot → no-op
    svc.maybe_sync_agent_on_upgrade()
    time.sleep(0.15)
    assert len(calls) == 1


@pytest.mark.parametrize("failure", ["pip", "update_message", "stop", "start"])
def test_upgrade_agent_stops_at_failed_step(monkeypatch, failure):
    """实际安装路径都用替身，失败后不得继续对服务发命令。"""
    monkeypatch.setenv("IVYEA_AGENT_REF", "v1.17.2")
    monkeypatch.setattr(svc, "_find_ivyea_cli", lambda: "/test/ivyea")
    monkeypatch.setattr(svc, "_venv_python", lambda cli: "/test/python")
    monkeypatch.setattr(svc, "_installed_agent_version", lambda py: "1.17.1")
    steps = []
    progress = []

    def command(cmd, timeout):
        if cmd[1:] == ["self", "update"]:
            steps.append("update")
            if failure == "update_message":
                return {"returncode": 1, "stdout": "更新完成", "stderr": "校验失败"}
            return {"returncode": 2 if failure == "pip" else 0}
        if cmd[1:4] == ["-m", "pip", "install"]:
            steps.append("pip")
            return {"returncode": -1, "error": "timeout"}
        assert cmd[1:] == ["self", "service-stop"]
        steps.append("stop")
        return {"returncode": 1 if failure == "stop" else 0}

    def start():
        steps.append("start")
        return {"ok": False, "returncode": 1}

    monkeypatch.setattr(svc, "_run_step", command)
    monkeypatch.setattr(svc, "start_local_service", start)
    result = svc.upgrade_agent(progress=lambda phase, pct: progress.append((phase, pct)))
    assert result["ok"] is False and result["error"]
    assert progress[-1] == ("error", 100)
    assert steps == {"pip": ["update", "pip"], "update_message": ["update"],
                     "stop": ["update", "stop"], "start": ["update", "stop", "start"]}[failure]
    if failure in ("pip", "update_message"):
        assert ("restarting", 80) not in progress and result["install"]["returncode"] != 0


@pytest.mark.parametrize("previous", [None, {"ops_version": "v1.1.68", "agent": "1.17.1"}])
def test_auto_sync_failure_keeps_previous_receipt_and_retries_on_boot(monkeypatch, tmp_path, previous):
    from types import SimpleNamespace
    from app.core import hub_settings, version

    monkeypatch.setattr(svc, "_agent_is_editable", lambda: False)
    monkeypatch.setattr(hub_settings, "get", lambda k=None: True)
    monkeypatch.setattr(version, "app_version", lambda: "v1.1.69")
    monkeypatch.setattr(svc.ops_settings, "data_dir", tmp_path)
    # 只替换服务模块持有的引用，让后台回调同步执行，避免用 sleep 推断失败。
    monkeypatch.setattr(svc, "threading", SimpleNamespace(
        Thread=lambda target, daemon: SimpleNamespace(start=target)))
    marker = tmp_path / "agent_sync.json"
    if previous:
        marker.write_text(json.dumps(previous), encoding="utf-8")
    calls = []

    def upgrade():
        calls.append(1)
        return {"ok": len(calls) == 2, "after": "1.17.2"}

    monkeypatch.setattr(svc, "upgrade_agent", upgrade)
    svc.maybe_sync_agent_on_upgrade()
    assert (json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else None) == previous
    svc.maybe_sync_agent_on_upgrade()
    assert json.loads(marker.read_text(encoding="utf-8")) == {"ops_version": "v1.1.69", "agent": "1.17.2"}
    svc.maybe_sync_agent_on_upgrade()
    assert len(calls) == 2


def test_auto_sync_skipped_with_other_startup_tasks(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.core.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setenv("IVYEA_OPS_SKIP_STARTUP_TASKS", "1")
    calls = []
    monkeypatch.setattr(svc, "maybe_sync_agent_on_upgrade", lambda: calls.append(1))
    with TestClient(app):
        pass
    assert calls == []
