"""Projects show paths a user can open directly on the local Git branch."""
import asyncio
from pathlib import Path
import subprocess

import pytest

from app.agents import git_service


@pytest.mark.parametrize("name", ["lamp.txt", "灯 2.txt", "table -> USD.txt"])
def test_status_filename_can_open_diff(tmp_path, name, monkeypatch):
    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, capture_output=True,
                              text=True, check=True, timeout=10).stdout.strip()

    git("init")
    assert Path(git("rev-parse", "--show-toplevel")).resolve() == tmp_path.resolve()
    assert not git("remote")
    monkeypatch.setattr(git_service, "_actual_project_path", lambda pid: str(tmp_path))
    (tmp_path / name).write_text("price = 4\n", encoding="utf8")
    status = asyncio.run(git_service.status("p5"))
    assert status["untracked"] == [name]
    detail = asyncio.run(git_service.file_with_diff("p5", status["untracked"][0]))
    assert detail["currentContent"] == "price = 4\n"
    git("add", "--", name)
    assert asyncio.run(git_service.status("p5"))["added"] == [name]
    nested = tmp_path / "prices"
    nested.mkdir()
    git("mv", "--", name, "prices/" + name)
    assert asyncio.run(git_service._resolve_repo_file(str(tmp_path), name)) == (str(tmp_path), "prices/" + name)
