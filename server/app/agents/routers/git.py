"""Git API — port of claudecodeui's ``server/routes/git.js`` (mounted at ``/git``).

Subprocess-driven git with the same validation, path-resolution, and response
shapes as the Node version. GET endpoints return ``{error}`` with HTTP 200 (as
Node does); mutating POST endpoints return HTTP 500 ``{error[, details]}``.
``generate-commit-message`` reuses the native claude driver.
"""
from __future__ import annotations

from typing import Optional
from fastapi import APIRouter
from app.agents.git_service import (
    _ProjBody,
    _BranchBody,
    _CommitBody,
    _FileBody,
    _GenMsgBody,
)


from app.agents import git_service as _svc

router = APIRouter()


# --- read endpoints (return {error} with 200 on failure) --------------------

@router.get("/status")
async def status(project: Optional[str] = None):
    return await _svc.status(project=project)


@router.get("/diff")
async def diff(project: Optional[str] = None, file: Optional[str] = None):
    return await _svc.diff(project=project, file=file)


@router.get("/file-with-diff")
async def file_with_diff(project: Optional[str] = None, file: Optional[str] = None):
    return await _svc.file_with_diff(project=project, file=file)


@router.get("/branches")
async def branches(project: Optional[str] = None):
    return await _svc.branches(project=project)


@router.get("/commits")
async def commits(project: Optional[str] = None, limit: int = 10):
    return await _svc.commits(project=project, limit=limit)


@router.get("/commit-diff")
async def commit_diff(project: Optional[str] = None, commit: Optional[str] = None):
    return await _svc.commit_diff(project=project, commit=commit)


@router.get("/remote-status")
async def remote_status(project: Optional[str] = None):
    return await _svc.remote_status(project=project)


@router.post("/initial-commit")
async def initial_commit(body: _ProjBody):
    return await _svc.initial_commit(body=body)


@router.post("/commit")
async def commit(body: _CommitBody):
    return await _svc.commit(body=body)


@router.post("/revert-local-commit")
async def revert_local_commit(body: _ProjBody):
    return await _svc.revert_local_commit(body=body)


@router.post("/checkout")
async def checkout(body: _BranchBody):
    return await _svc.checkout(body=body)


@router.post("/create-branch")
async def create_branch(body: _BranchBody):
    return await _svc.create_branch(body=body)


@router.post("/delete-branch")
async def delete_branch(body: _BranchBody):
    return await _svc.delete_branch(body=body)


@router.post("/fetch")
async def fetch(body: _ProjBody):
    return await _svc.fetch(body=body)


@router.post("/pull")
async def pull(body: _ProjBody):
    return await _svc.pull(body=body)


@router.post("/push")
async def push(body: _ProjBody):
    return await _svc.push(body=body)


@router.post("/publish")
async def publish(body: _BranchBody):
    return await _svc.publish(body=body)


@router.post("/discard")
async def discard(body: _FileBody):
    return await _svc.discard(body=body)


@router.post("/delete-untracked")
async def delete_untracked(body: _FileBody):
    return await _svc.delete_untracked(body=body)


@router.post("/generate-commit-message")
async def generate_commit_message(body: _GenMsgBody):
    return await _svc.generate_commit_message(body=body)
