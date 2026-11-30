"""服务监控：只展示机器上真实存在的 systemd 单元，名字要对得上真实单元名。

回归背景：品牌改名把 ``ops-hub`` 批量替换成了 ``IvyeaOps``，systemd 里没有这个
单元，于是监控页一直说 IvyeaOps 自己「inactive」，还挂着一个去启动不存在服务的按钮。
"""
from __future__ import annotations

import subprocess

import pytest

from app.routers import monitor


def _fake_show(states: dict[str, tuple[str, str]]):
    """模拟 ``systemctl show -p Id -p LoadState -p ActiveState -- a.service ...``。"""

    def run(cmd, **_kw):
        units = [c for c in cmd if c.endswith(".service")]
        blocks = []
        for unit in units:
            name = unit[: -len(".service")]
            load, active = states.get(name, ("not-found", "inactive"))
            blocks.append(f"Id={unit}\nLoadState={load}\nActiveState={active}")
        return subprocess.CompletedProcess(cmd, 0, stdout="\n\n".join(blocks) + "\n", stderr="")

    return run


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(monitor, "_WINDOWS", False)
    monkeypatch.delenv("IVYEA_OPS_MONITOR_SERVICES", raising=False)


def test_core_service_names_are_real_unit_names():
    # 这一条直接钉死改名事故：候选里必须是 systemd 的真实单元名。
    assert monitor._CORE_SERVICES[0] == "ivyea-ops"
    assert "IvyeaOps" not in monitor._candidate_services()
    assert "ivyea-agent" in monitor._candidate_services()


def test_missing_units_are_hidden_and_stopped_units_shown(linux, monkeypatch):
    from app.core import proc
    monkeypatch.setattr(proc, "run", _fake_show({
        "ivyea-ops": ("loaded", "active"),
        "ivyea-agent": ("loaded", "active"),
        "nginx": ("loaded", "active"),
        "warp-svc": ("loaded", "inactive"),
        # xray / agents-ui 等：not-found
    }))
    rows = {r.name: r for r in monitor.services("admin")}
    assert set(rows) == {"ivyea-ops", "ivyea-agent", "nginx", "warp-svc"}
    assert rows["ivyea-ops"].active is True
    assert rows["ivyea-ops"].category == "critical"
    assert rows["warp-svc"].active is False
    assert rows["warp-svc"].sub_state == "inactive"


def test_order_core_first(linux, monkeypatch):
    from app.core import proc
    monkeypatch.setattr(proc, "run", _fake_show({
        "xray": ("loaded", "active"),
        "nginx": ("loaded", "active"),
        "ivyea-ops": ("loaded", "active"),
    }))
    assert [r.name for r in monitor.services("admin")] == ["ivyea-ops", "nginx", "xray"]


def test_extra_services_from_env(linux, monkeypatch):
    from app.core import proc
    monkeypatch.setenv("IVYEA_OPS_MONITOR_SERVICES", "redis, bad name;rm, postgresql")
    names = monitor._candidate_services()
    assert "redis" in names and "postgresql" in names
    assert not any(";" in n or " " in n for n in names)
    monkeypatch.setattr(proc, "run", _fake_show({"redis": ("loaded", "active")}))
    rows = monitor.services("admin")
    assert [r.name for r in rows] == ["redis"]
    assert rows[0].description == "系统服务"


def test_systemctl_failure_returns_empty(linux, monkeypatch):
    from app.core import proc

    def boom(*_a, **_k):
        raise FileNotFoundError("systemctl")

    monkeypatch.setattr(proc, "run", boom)
    assert monitor.services("admin") == []


def test_start_stop_reject_bad_service_names():
    bad = monitor.ProcessAction(service="nginx; rm -rf /")
    assert monitor.start_process(bad, "admin")["ok"] is False
    assert monitor.stop_process(bad, "admin")["ok"] is False
