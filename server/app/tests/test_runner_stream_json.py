"""IvyeaAgent 命令行（``ivyea chat -p``）：stream-json 增量解析 + 审批档参数。

2026-12-09 起审计不再自己拼命令行、自己解析输出，都在 IvyeaAgent 适配器里（agent_backends/ivyea_cli）。"""
from __future__ import annotations

import json

from app.services.agent_backends import ivyea_cli


def _ndjson(*events) -> str:
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n"


_INIT = {"type": "system", "subtype": "init", "session_id": "sid-1", "model": "deepseek-chat",
         "tools": ["run_patrol"], "permissionMode": "acceptEdits"}
_TOOL = {"type": "assistant", "session_id": "sid-1", "message": {"role": "assistant", "content": [
    {"type": "tool_use", "id": "c1", "name": "run_patrol", "input": {"asin": "B0X"}}]}}
_TOOL_RES = {"type": "user", "session_id": "sid-1", "message": {"role": "user", "content": [
    {"type": "tool_result", "tool_use_id": "c1", "content": "巡检完成", "is_error": False}]}}
_FINAL = {"type": "assistant", "session_id": "sid-1", "message": {"role": "assistant", "content": [
    {"type": "text", "text": "# 报告\n结论"}]}}
_RESULT = {"type": "result", "subtype": "success", "is_error": False, "result": "# 报告\n结论",
           "session_id": "sid-1", "total_cost_cny": 0.0149,
           "usage": {"input_tokens": 100, "output_tokens": 50}}


def _parse(raw: str) -> ivyea_cli.StreamJsonParser:
    p = ivyea_cli.StreamJsonParser()
    p.feed(raw)
    p.close()
    return p


def test_parse_stream_json_output():
    p = _parse(_ndjson(_INIT, _TOOL, _TOOL_RES, _FINAL, _RESULT))
    assert p.result_event is not None
    assert p.final_text == "# 报告\n结论"
    assert p.cost_cny == 0.0149
    assert p.session_id == "sid-1"
    assert [e["type"] for e in p.events] == ["tool_use", "tool_result", "text"]
    assert p.events[0]["name"] == "run_patrol"


def test_plain_text_is_not_mistaken_for_stream_json():
    """旧版 ivyea 的纯文本输出：没有结果事件，适配器按纯文本收。"""
    p = _parse("# 报告\n这是纯文本输出")
    assert p.result_event is None and not p.saw_json


def test_parse_tolerates_noise_lines():
    """stderr 混入的非 JSON 行（告警/traceback）不影响解析。"""
    p = _parse("WARNING: something\n" + _ndjson(_INIT) + "垃圾行\n" + _ndjson(_FINAL, _RESULT))
    assert p.result_event is not None and p.final_text == "# 报告\n结论"


def test_no_result_event_when_process_died_midway():
    """有 init 但进程中途死掉没 result → 没有结果事件（适配器退回原文）。"""
    assert _parse(_ndjson(_INIT, _TOOL)).result_event is None


def test_parser_incremental_progress():
    """增量喂 chunk：tool_use 事件实时更新 progress（供 job.progress 展示）。"""
    p = ivyea_cli.StreamJsonParser()
    raw = _ndjson(_INIT, _TOOL, _TOOL_RES, _RESULT)
    mid = len(raw) // 2
    p.feed(raw[:mid])
    p.feed(raw[mid:])
    p.close()
    assert p.progress == "正在调用 run_patrol…"
    assert p.session_id == "sid-1"
    assert p.result_event is not None and p.cost_cny == 0.0149


def test_permission_args_per_write_and_cli_version(monkeypatch):
    """只读 → default 档（写工具一出现就终止）；许写 → approve-all；老版本不认 --permission-mode 时退回。"""
    monkeypatch.delenv("IVYEA_OPS_IVYEA_PERMISSION_MODE", raising=False)
    monkeypatch.setattr(ivyea_cli, "chat_help", lambda b: "--output-format {text,stream-json} --permission-mode")
    assert ivyea_cli.permission_args("/usr/bin/ivyea", write=False) == ["--permission-mode", "default"]
    assert ivyea_cli.permission_args("/usr/bin/ivyea", write=True) == ["--approve-all"]
    assert ivyea_cli.stream_json_supported("/usr/bin/ivyea")
    monkeypatch.setattr(ivyea_cli, "chat_help", lambda b: "old help without new flags")
    assert ivyea_cli.permission_args("/usr/bin/ivyea", write=False) == []
    assert ivyea_cli.permission_args("/usr/bin/ivyea", write=True) == ["--approve-all"]
    assert not ivyea_cli.stream_json_supported("/usr/bin/ivyea")


def test_permission_args_policy_mode_env(monkeypatch):
    monkeypatch.setattr(ivyea_cli, "chat_help",
                        lambda b: "--output-format --permission-mode {default,policy,approve-all}")
    monkeypatch.setenv("IVYEA_OPS_IVYEA_PERMISSION_MODE", "policy")
    assert ivyea_cli.permission_args("/usr/bin/ivyea", write=True) == ["--permission-mode", "policy"]
