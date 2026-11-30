"""跑测试不许停掉 / 升级 / 写入这台机器上真的在跑的 IvyeaAgent（见 conftest 第七件）。"""
import subprocess

import pytest


@pytest.mark.parametrize("action", ["update", "service-stop", "service-start"])
def test_agent_control_commands_are_blocked(action):
    with pytest.raises(RuntimeError, match="不许控制"):
        subprocess.run(["/root/.local/bin/ivyea", "self", action], capture_output=True)
    with pytest.raises(RuntimeError, match="不许控制"):
        subprocess.run(f"ivyea self {action}", shell=True, capture_output=True)


def test_agent_address_is_not_the_real_one():
    from app.services import ivyea_agent_service as svc
    assert ":8765" not in svc.base_url()


def test_request_urls_with_tokens_do_not_reach_the_log(monkeypatch):
    import logging

    from app.core import obs
    root, log = logging.getLogger(), logging.getLogger("httpx")
    handlers, level, old = list(root.handlers), root.level, log.level
    monkeypatch.setattr(obs, "_configured", False)
    try:
        log.setLevel(logging.NOTSET)
        obs.configure_logging()
        assert not log.isEnabledFor(logging.INFO) and log.isEnabledFor(logging.WARNING)
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
        log.setLevel(old)
