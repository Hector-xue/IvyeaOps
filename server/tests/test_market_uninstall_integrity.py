"""能力市场卸载必须进入可恢复的回收站。异常不能上报成功或移除安装记录。"""
from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from app.core import audit, skill_paths
from app.core.config import settings
from app.core.errors import ServiceError
from app.services import skill_market, skill_market_remote, skill_repo, skill_tools, trash


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    audit.init_db()
    root = tmp_path / "skills"
    monkeypatch.setattr(skill_paths, "SKILLS_ROOT", root)
    monkeypatch.setattr(skill_repo, "SKILLS_ROOT", root)
    monkeypatch.setattr(trash, "TRASH_DIR", tmp_path / "bin")
    slug = "amazon/qa-budget"
    dest = root / "community" / slug
    dest.mkdir(parents=True)
    (dest / "SKILL.md").write_text("---\nname: qa-budget\ndescription: QA\n---\n\ncheck 0\n", encoding="utf-8")
    (dest / "my-edits.md").write_text("QA 85", encoding="utf-8")
    skill_market.record_install(slug, version="1", sha256="fixture", source="qa", skill_class="A")
    assert any(t.name == "community/" + slug for t in skill_tools.list_tools().tools)
    return skill_market_remote.UninstallBody(slug=slug), dest


@pytest.mark.parametrize("fault", ["no_space", "rename_denied", "copy_only"])
def test_failed_uninstall_preserves_record_and_user_edits(installed, monkeypatch, fault):
    body, directory = installed
    before = skill_market.installed()
    mkdir = Path.mkdir
    rename = os.rename
    rmtree = trash.shutil.rmtree

    def make(p, *args, **kwargs):
        if p == trash.TRASH_DIR and fault == "no_space":
            raise OSError(errno.ENOSPC, "QA full")
        return mkdir(p, *args, **kwargs)

    def move(src, dst, *args, **kwargs):
        if Path(src) == directory:
            raise OSError(errno.EXDEV if fault == "copy_only" else errno.EACCES, "QA denied")
        return rename(src, dst, *args, **kwargs)

    def remove(src, *args, **kwargs):
        if Path(src) == directory and fault == "copy_only":
            if kwargs.get("ignore_errors"):
                return
            raise PermissionError("QA denied")
        return rmtree(src, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "mkdir", make)
        mp.setattr(os, "rename", move)
        mp.setattr(trash.shutil, "rmtree", remove)
        try:
            result = skill_market_remote.uninstall(body)
        except ServiceError as exc:
            assert exc.status_code >= 400 and "回收站" in exc.detail
            result = {"ok": False}
    assert (directory / "my-edits.md").is_file(), result
    assert (directory / "my-edits.md").read_text(encoding="utf-8") == "QA 85"
    assert not result["ok"] and skill_market.installed() == before


def test_market_uninstall_removes_runtime_availability_and_is_recoverable(installed):
    body, directory = installed
    result = skill_market_remote.uninstall(body)
    assert result["ok"] and result["to_trash"]
    assert not directory.exists() and body.slug not in skill_market.installed()
    name = "community/" + body.slug
    assert not any(t.name == name for t in skill_tools.list_tools().tools)
    with pytest.raises(ServiceError) as exc:
        skill_tools.run_events(name, {}, "qa")
    assert exc.value.status_code == 404
    entry, = trash.list_trash()
    assert entry.original_name == name and trash.restore_from_trash(entry.id) == name
    assert (directory / "my-edits.md").read_text(encoding="utf-8") == "QA 85"
    assert any(t.name == name for t in skill_tools.list_tools().tools)


def test_sidecar_full_preserves_runtime_and_allows_retry(installed, monkeypatch):
    body, directory = installed
    before = skill_market.installed()
    path_open = Path.open

    def open_sidecar(p, mode="r", *args, **kwargs):
        if p.name.startswith(".trash") and ("w" in mode or "x" in mode):
            raise OSError(errno.ENOSPC, "QA full")
        return path_open(p, mode, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "open", open_sidecar)
        with pytest.raises(ServiceError) as err:
            skill_market_remote.uninstall(body)
        assert err.value.status_code == 503
    assert (directory / "my-edits.md").read_text(encoding="utf-8") == "QA 85"
    assert not (directory / ".trash.json").exists()
    assert skill_market.installed() == before and trash.list_trash() == []
    assert skill_market_remote.uninstall(body)["to_trash"]


@pytest.mark.parametrize("fault", ["rename_denied", "remove_denied", "cross_fs"])
def test_restore_reports_incomplete_move_and_preserves_original_name(installed, monkeypatch, fault):
    body, directory = installed
    name = "community/" + body.slug
    entry = trash.trash_skill(name)
    source = trash.TRASH_DIR / entry.id
    rename = os.rename
    rmtree = trash.shutil.rmtree

    def move(src, dst, *args, **kwargs):
        if Path(src) == source:
            raise OSError(errno.EACCES if fault == "rename_denied" else errno.EXDEV, "QA")
        return rename(src, dst, *args, **kwargs)

    def remove(src, *args, **kwargs):
        if Path(src) == source and fault == "remove_denied":
            if kwargs.get("ignore_errors"):
                return
            raise PermissionError("QA denied")
        return rmtree(src, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(os, "rename", move)
        mp.setattr(trash.shutil, "rmtree", remove)
        if fault == "cross_fs":
            assert trash.restore_from_trash(entry.id) == name
            assert not source.exists() and not (directory / ".trash.json").exists()
            assert (directory / "my-edits.md").read_text(encoding="utf-8") == "QA 85"
            return
        with pytest.raises(ServiceError) as err:
            trash.restore_from_trash(entry.id)
        assert err.value.status_code == 503
    assert trash.list_trash()[0].original_name == name
    assert (source / "my-edits.md").read_text(encoding="utf-8") == "QA 85"
    if fault == "rename_denied":
        assert not directory.exists()
        assert trash.restore_from_trash(entry.id) == name


def test_failed_partial_restore_does_not_expose_or_block_retry(tmp_path,monkeypatch):
    skills=tmp_path/"skills"
    monkeypatch.setattr(trash,"TRASH_DIR",tmp_path/"trash")
    monkeypatch.setattr(skill_repo,"SKILLS_ROOT",skills)
    folder=skills/"qa5"/"lamp"
    folder.mkdir(parents=True)
    (folder/"SKILL.md").write_text("---\nname: lamp\ndescription: QA5\n---\n\ntest\n")
    (folder/"prices.csv").write_text("currency,price\nUSD,19\n")
    entry=trash.trash_skill("qa5/lamp")
    moved=tmp_path/"trash"/entry.id
    rename=os.rename
    copytree=trash.shutil.copytree

    def cross(src,dst,*args,**kwargs):
        if Path(src)==moved:
            raise OSError(errno.EXDEV,"synthetic different filesystem")
        return rename(src,dst,*args,**kwargs)

    def partial(src,dst,*args,**kwargs):
        if Path(src)==moved:
            Path(dst).mkdir(exist_ok=True,parents=True)
            trash.shutil.copyfile(moved/"SKILL.md",Path(dst)/"SKILL.md")
            raise OSError(errno.ENOSPC,"synthetic size limit")
        return copytree(src,dst,*args,**kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(os,"rename",cross)
        mp.setattr(trash.shutil,"copytree",partial)
        with pytest.raises(ServiceError) as problem:
            trash.restore_from_trash(entry.id)
        assert problem.value.status_code>=400
    assert (moved/"prices.csv").is_file()
    assert not any(t.name=="qa5/lamp" for t in skill_tools.list_tools().tools)
    assert not folder.exists()
    assert trash.restore_from_trash(entry.id)=="qa5/lamp"
    assert "USD,19" in (folder/"prices.csv").read_text()
    assert any(t.name=="qa5/lamp" for t in skill_tools.list_tools().tools)
