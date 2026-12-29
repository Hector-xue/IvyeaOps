"""Conflict between final message and process exit, plus missing structured replies."""
import json
from types import SimpleNamespace

import pytest

from app.services.agent_backends import antigravity, claude, grok
from app.services.agent_backends.protocol import AgentError


@pytest.mark.parametrize("driver", [grok, antigravity, claude])
@pytest.mark.parametrize("code", [0, 7, -15])
def test_conflicting_process_exit_is_not_confirmed(driver, code):
    events = claude._StreamJson() if driver is claude else driver._Events()
    reply = {"type": "result", "subtype": "success", "result": "done", "is_error": False}
    if driver is antigravity:
        reply["result"] = {"status": "SUCCESS", "response": "done"}
        reply["event"] = "result"
    events.feed(json.dumps(reply))
    run = SimpleNamespace(returncode=code, stderr="")
    if not code:
        events.raise_if_failed(run)
    else:
        with pytest.raises(AgentError, match="核对") as failure:
            events.raise_if_failed(run)
        assert failure.value.kind == "unconfirmed"


@pytest.mark.parametrize("driver", [grok, antigravity])
def test_truncated_stream_has_followup(driver):
    with pytest.raises(AgentError, match="核对") as failure:
        driver._Events().raise_if_failed(SimpleNamespace(returncode=0, stderr=""))
    assert failure.value.kind == "unconfirmed"
