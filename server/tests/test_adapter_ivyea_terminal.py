"""命令行适配器只交付已完成的 IvyeaAgent 报告，兼容旧版纯文本。"""
import asyncio
import json

import pytest

from app.services.agent_backends import cli_stream, ivyea, ivyea_cli, locate
from app.services.agent_backends.protocol import AgentError, TaskRequest


def _task(tmp_path, monkeypatch, final=None, *, rc=0, legacy=None):
    monkeypatch.setattr(locate, "find", lambda _: str(tmp_path / "fixture"))
    monkeypatch.setattr(ivyea_cli, "chat_help", lambda _: "--output-format" if legacy is None else "")

    async def frames(run):
        if legacy is None:
            assert "--output-format" in run.argv
            yield json.dumps({"type": "system", "subtype": "init", "session_id": "sid"})
            yield json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "尚未完成"}]}})
            if final is not None:
                yield json.dumps({"type": "result", **final})
        else:
            assert "--output-format" not in run.argv
            yield legacy
        if rc:
            run._keep_stderr("transport interrupted")
        run.returncode = rc

    monkeypatch.setattr(cli_stream.CliRun, "lines", frames)
    return asyncio.run(ivyea.IvyeaBackend().run_task(TaskRequest(prompt="对账", cwd=str(tmp_path))))


@pytest.mark.parametrize("rc,final,reason", [
    (1, {"subtype": "error_during_execution", "is_error": True, "result": "服务未配置"}, "服务未配置"),
    (0, {"subtype": "success", "is_error": True, "result": "取数失败"}, "取数失败"),
    (0, {"subtype": "cancelled", "is_error": False, "cancelled": True, "result": ""}, "取消"),
    (0, {"subtype": "pending", "result": "仍在处理"}, "pending"),
    (7, None, "transport interrupted"),
    (0, None, "未确认"),
])
def test_no_delivery_on_missing_or_negative_receipt(tmp_path, monkeypatch, rc, final, reason):
    with pytest.raises(AgentError, match=reason) as exc:
        _task(tmp_path, monkeypatch, final, rc=rc)
    assert exc.value.kind == "unconfirmed"
    assert "尚未完成" not in str(exc.value)


def test_completed_receipt_keeps_currency_and_session(tmp_path, monkeypatch):
    result = _task(tmp_path, monkeypatch, {"subtype": "success", "is_error": False, "result": "合计 0 EUR",
                                          "total_cost_cny": 0.08})
    assert result.text == "合计 0 EUR" and result.session_id == "sid"
    assert result.cost_cny == 0.08 and result.cost_usd is None


def test_legacy_plain_text_needs_clean_exit(tmp_path, monkeypatch):
    assert _task(tmp_path, monkeypatch, legacy="合计 0 EUR").text == "合计 0 EUR"
    with pytest.raises(AgentError, match="transport interrupted"):
        _task(tmp_path, monkeypatch, legacy="半截报告", rc=7)
