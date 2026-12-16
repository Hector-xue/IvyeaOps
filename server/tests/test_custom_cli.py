"""通用命令行智能体（ADR-0081）：参数模板、探测核对、真跑一个假命令行、按配置动态注册进智能体列表。"""
from __future__ import annotations

import asyncio
import stat
import sys

import pytest

from app.core import hub_settings
from app.services import custom_agents
from app.services.agent_backends import custom_cli, registry
from app.services.agent_backends.protocol import AgentError, TaskRequest, TextRequest


#: 假命令行是 sh 脚本（带 shebang），Windows 上跑不起来；参数模板 / 解析这类纯函数用例照常在 Windows 上跑
needs_sh = pytest.mark.skipif(sys.platform == "win32", reason="假命令行是 sh 脚本，Windows 上不能直接执行")


def _fake_cli(tmp_path, body: str):
    p = tmp_path / "fakeagent"
    p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


HELP_BODY = """case "$1" in
  --version) echo "fakeagent 1.2.3";;
  --help) echo "usage: fakeagent --ask <prompt> [--yes]";;
  --ask) shift; echo "收到：$1"; [ "$2" = "--yes" ] && echo "可以写" ; pwd;;
  *) echo "bad" >&2; exit 2;;
esac
"""


@pytest.fixture(autouse=True)
def _reset():
    hub_settings.save({"custom_agents": []})
    registry.invalidate()
    yield
    hub_settings.save({"custom_agents": []})
    registry.invalidate()


def test_argv_and_spec_parsing():
    spec = custom_cli.PRESETS["gemini"]
    assert custom_cli.build_argv(spec, "/bin/gemini", "你好", write=False) == ["/bin/gemini", "-p", "你好"]
    assert custom_cli.build_argv(spec, "/bin/gemini", "你好", write=True)[-1] == "--yolo"
    assert custom_cli.spec_from_dict({"key": "Bad Name", "bin": "x", "args": ["{prompt}"]}) is None
    assert custom_cli.spec_from_dict({"key": "ok", "bin": "x", "args": ["no-placeholder"]}) is None
    got = custom_cli.configured([{"preset": "gemini"}, {"preset": "qwen", "enabled": False},
                                 {"key": "mine", "bin": "x", "args": ["{prompt}"]}, {"preset": "gemini"}])
    assert [s.id for s in got] == ["x-gemini", "x-mine"]
    assert custom_cli.help_ok(spec, "  -p, --prompt <text>") and not custom_cli.help_ok(spec, "usage: gemini")


@needs_sh
def test_probe_and_real_run(tmp_path):
    bin_ = _fake_cli(tmp_path, HELP_BODY)
    spec = custom_cli.Spec("fake", "假智能体", bin_, ("--ask", "{prompt}"), ("--yes",), "--ask")
    det = custom_cli.probe(spec)
    assert det.ready and det.version == "fakeagent 1.2.3"
    bad = custom_cli.Spec("fake2", "假2", bin_, ("--ask", "{prompt}"), (), "--nope")
    d2 = custom_cli.probe(bad)
    assert not d2.ready and "对不上" in d2.problem
    assert not custom_cli.probe(custom_cli.Spec("gone", "没装", "/nonexistent/x", ("{prompt}",))).installed
    b = custom_cli.CustomCliBackend(spec)
    work = tmp_path / "work"
    work.mkdir()
    seen: list[str] = []
    res = asyncio.run(b.run_task(TaskRequest(prompt="做个表", cwd=str(work), write=True,
                                             on_progress=lambda k, t: seen.append(t))))
    assert "收到：做个表" in res.text and "可以写" in res.text and str(work) in res.text and seen
    text = asyncio.run(_collect(b.generate(TextRequest(prompt="写一句"))))
    assert "收到：写一句" in text and "可以写" not in text           # 写字不带改文件的参数
    # 很长的提示词落进工作目录的文件
    long = "长" * 30000
    res = asyncio.run(b.run_task(TaskRequest(prompt=long, cwd=str(work))))
    assert (work / custom_cli.PROMPT_FILE).read_text(encoding="utf-8").endswith(long)
    assert custom_cli.PROMPT_FILE in res.text


@needs_sh
def test_failure_says_why(tmp_path):
    bin_ = _fake_cli(tmp_path, 'echo "You have hit your usage limit" >&2; exit 1\n')
    b = custom_cli.CustomCliBackend(custom_cli.Spec("fake", "假", bin_, ("{prompt}",)))
    with pytest.raises(AgentError) as e:
        asyncio.run(b.run_task(TaskRequest(prompt="x", cwd=str(tmp_path))))
    assert e.value.kind == "limit"


@needs_sh
def test_registry_picks_up_configured(tmp_path):
    bin_ = _fake_cli(tmp_path, HELP_BODY)
    assert "x-mine" not in registry.ids()
    out = custom_agents.save([{"key": "mine", "label": "我的", "bin": bin_, "args": ["--ask", "{prompt}"], "check": "--ask"},
                              {"preset": "gemini", "enabled": False}])
    assert out["custom"][0]["id"] == "x-mine" and any(p["key"] == "gemini" for p in out["presets"])
    assert "x-mine" in registry.ids() and "x-gemini" not in registry.ids()
    det = registry.detect("x-mine", fresh=True)
    assert det.ready and registry.get("x-mine").capabilities().tools
    from app.core.errors import ServiceError
    with pytest.raises(ServiceError):
        custom_agents.save([{"key": "gemini", "bin": "x", "args": ["{prompt}"]}])     # 和预设重名
    custom_agents.save([])
    assert "x-mine" not in registry.ids()


async def _collect(gen):
    return "".join([c async for c in gen])


def test_presets_have_help_check():
    for s in custom_cli.PRESETS.values():
        assert "{prompt}" in " ".join(s.args) and s.check, s.key
