"""各家自己的默认模型：没在 ops 里指定时，模型位显示它配置文件里的那个（只读，不改它的配置）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.agent_backends import antigravity, claude, codex


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    return tmp_path


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_reads_each_agents_own_config(home):
    _write(home / ".claude" / "settings.json", json.dumps({"model": "opus"}))
    _write(home / ".codex" / "config.toml", 'model = "gpt-5.5"\nmodel_reasoning_effort = "xhigh"\n')
    _write(home / ".gemini" / "antigravity-cli" / "settings.json", json.dumps({"model": "Gemini 3.8 Flash (High)"}))
    assert claude.own_default_model() == "opus"
    assert codex.own_default_model() == "gpt-5.5"
    assert antigravity.own_default_model() == "Gemini 3.8 Flash (High)"


def test_missing_or_broken_config_is_empty_not_error(home):
    assert claude.own_default_model() == codex.own_default_model() == antigravity.own_default_model() == ""
    _write(home / ".claude" / "settings.json", "{oops")
    _write(home / ".codex" / "config.toml", "model = ")
    _write(home / ".gemini" / "antigravity-cli" / "settings.json", "[]")
    assert claude.own_default_model() == codex.own_default_model() == antigravity.own_default_model() == ""


def test_config_dir_env_overrides(home, tmp_path_factory, monkeypatch):
    other = tmp_path_factory.mktemp("cfg")
    _write(other / "settings.json", json.dumps({"model": "sonnet"}))
    _write(other / "config.toml", 'model = "o5"\n')
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(other))
    monkeypatch.setenv("CODEX_HOME", str(other))
    assert (claude.own_default_model(), codex.own_default_model()) == ("sonnet", "o5")
