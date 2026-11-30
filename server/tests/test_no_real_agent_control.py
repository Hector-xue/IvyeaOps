"""跑测试不许停掉 / 升级 / 写入这台机器上真的在跑的 IvyeaAgent（见 conftest 第七件）。"""
import subprocess
import sys
from pathlib import Path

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


def test_request_urls_with_tokens_do_not_reach_the_log():
    """放子进程里跑：configure_logging 改的是进程级的 logging，会连累后面的测试。"""
    code = ("import logging\nfrom app.core import obs\nobs.configure_logging()\nlog = logging.getLogger('httpx')\n"
            "assert not log.isEnabledFor(logging.INFO) and log.isEnabledFor(logging.WARNING)")
    subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], check=True)
