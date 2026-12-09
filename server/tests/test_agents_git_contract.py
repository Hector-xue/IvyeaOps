"""agents/git（照搬 claudecodeui 的 Node 接口）错误格式契约。

2026-12-08 解耦整改：逻辑挪到 app/agents/git_service.py，失败改为抛 ContractError，由 main 的
处理器原样输出 —— 前端读的是 ``data.error``（字符串）和 ``data.details``，形状必须与以前逐字一致。
还要守住一处容易漏的：原来 ``return _err(400, ...)`` 写在 ``try/except Exception`` 里，改成抛出后
不能被那个 except 吞成 500。
"""
from __future__ import annotations

import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents import git_service as G
from app.agents.routers import git as R
from app.core.errors import ContractError


@pytest.fixture()
def client():
    from app.main import _contract_error_handler
    app = FastAPI()
    app.add_exception_handler(ContractError, _contract_error_handler)
    app.include_router(R.router, prefix="/git")
    return TestClient(app)


def test_missing_params_are_400_with_node_shape(client):
    r = client.post("/git/checkout", json={})
    assert r.status_code == 400 and r.json() == {"error": "Project id and branch are required"}
    r = client.get("/git/status")
    assert r.status_code == 400 and r.json() == {"error": "Project id is required"}


def test_err_inside_try_is_not_swallowed_into_500(client, tmp_path, monkeypatch):
    if subprocess.run(["git", "--version"], capture_output=True).returncode != 0:
        pytest.skip("no git")
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    (repo / "sub" / "a.txt").write_text("x", encoding="utf-8")
    # 临时目录里的独立仓库，显式 cwd，碰不到真实仓库
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.setattr(G, "_actual_project_path", lambda pid: str(repo))
    r = client.get("/git/file-with-diff", params={"project": "p", "file": "sub"})
    assert r.status_code == 400 and r.json() == {"error": "Cannot show diff for directories"}


def test_git_failure_keeps_error_and_details(client, monkeypatch):
    def boom(pid):
        raise G._GitError("Unable to resolve project path for \"p\"")
    monkeypatch.setattr(G, "_actual_project_path", boom)
    r = client.post("/git/checkout", json={"project": "p", "branch": "main"})
    assert r.status_code == 500 and r.json() == {"error": 'Unable to resolve project path for "p"'}
