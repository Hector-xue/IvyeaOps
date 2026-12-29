"""app_version() prefers the git tag on a checkout, so a stale VERSION file
never makes a freshly-pulled server think it is behind."""
from __future__ import annotations

import app.core.version as v


def test_prefers_git_tag_over_version_file(monkeypatch):
    v._CACHED = None
    monkeypatch.setattr(v, "_git_tag", lambda root: "v9.9.9")
    assert v.app_version() == "v9.9.9"


def test_falls_back_to_version_file_without_git(monkeypatch, tmp_path):
    v._CACHED = None
    (tmp_path / "VERSION").write_text("v1.2.3", encoding="utf-8")
    monkeypatch.setattr(v, "runtime_root", lambda: tmp_path)
    monkeypatch.setattr(v, "_git_tag", lambda root: "")
    assert v.app_version() == "v1.2.3"


def test_dev_when_nothing_available(monkeypatch, tmp_path):
    v._CACHED = None
    monkeypatch.setattr(v, "runtime_root", lambda: tmp_path)
    monkeypatch.setattr(v, "_git_tag", lambda root: "")
    assert v.app_version() == "dev"


def test_mac_bundle_unifies_resource_paths(tmp_path, monkeypatch):
    from app.core import config, skill_paths
    from app.services import setup_service

    contents = tmp_path / "IvyeaOps.app" / "Contents"
    binary = contents / "MacOS" / "IvyeaOps"
    binary.parent.mkdir(parents=True)
    binary.touch()
    resources = contents / "Resources"
    (resources / "client" / "dist").mkdir(parents=True)
    (resources / "VERSION").write_text("v2.4.1", encoding="ascii")
    monkeypatch.setattr(v.sys, "frozen", True, raising=False)
    monkeypatch.setattr(v.sys, "platform", "darwin")
    monkeypatch.setattr(v.sys, "executable", str(binary))
    monkeypatch.setattr(v, "_CACHED", None)
    monkeypatch.delenv("IVYEA_OPS_ROOT", raising=False)
    monkeypatch.delenv("IVYEA_OPS_BUNDLED_SKILLS", raising=False)
    assert v.app_version() == "v2.4.1"
    assert config._detect_root() == setup_service._runtime_root() == v.runtime_root() == resources.resolve()
    assert skill_paths._bundled_skills_root() == resources.resolve() / "skills"
    monkeypatch.setenv("IVYEA_OPS_ROOT", str(tmp_path))
    monkeypatch.setenv("IVYEA_OPS_BUNDLED_SKILLS", str(tmp_path / "custom"))
    assert config._detect_root() == tmp_path.resolve()
    assert skill_paths._bundled_skills_root() == tmp_path / "custom"
    assert v.runtime_root() == resources.resolve()


def test_windows_bundle_keeps_executable_root(tmp_path, monkeypatch):
    from app.core import config, skill_paths

    folder = tmp_path / "MacOS"
    folder.mkdir()
    (tmp_path / "Resources" / "client").mkdir(parents=True)
    monkeypatch.setattr(v.sys, "frozen", True, raising=False)
    monkeypatch.setattr(v.sys, "platform", "win32")
    monkeypatch.setattr(v.sys, "executable", str(folder / "IvyeaOpsServer.exe"))
    monkeypatch.delenv("IVYEA_OPS_ROOT", raising=False)
    monkeypatch.delenv("IVYEA_OPS_BUNDLED_SKILLS", raising=False)
    assert config._detect_root() == v.runtime_root() == folder.resolve()
    assert skill_paths._bundled_skills_root() == folder.resolve() / "skills"


def test_container_release_pair_and_runtime_assets():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    lock = json.loads((root / ".github/agent-release.json").read_text(encoding="utf-8"))
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    recipe = (root / "Dockerfile").read_text(encoding="utf-8")
    for option, key in (("IVYEA_AGENT_REF", "tag"), ("IVYEA_AGENT_SHA", "sha")):
        assert f"{option}: ${{{option}:-{lock[key]}}}" in compose
    assert "COPY .github/agent-release.json" in recipe
    assert 'git+${IVYEA_AGENT_REPO}@${IVYEA_AGENT_SHA}' in recipe
    assert 'd["vcs_info"]["commit_id"]' in recipe
    runtime = recipe.rsplit("FROM ubuntu:24.04", 1)[1]
    for files in ("COPY VERSION ./VERSION", "COPY skills/ ./skills/", "COPY docs/*.md ./docs/"):
        assert files in runtime
    ignored = (root / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ignored.index("*.md") < ignored.index("!docs/*.md")
    assert ignored.index("*.md") < ignored.index("!skills/**/*.md")
