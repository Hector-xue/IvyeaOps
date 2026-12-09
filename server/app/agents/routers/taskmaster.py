"""TaskMaster API (mounted at ``/taskmaster``) — port of routes/taskmaster.js.

File-based endpoints (tasks/PRD read+write, templates, detection) are real.
CLI-driving endpoints (init/add-task/parse-prd/update-task) run the
``task-master`` / ``task-master-ai`` CLI when present, and return a clear "not
installed" error otherwise (the CLI isn't installed in every environment) —
avoiding an ``npx`` auto-download hang while keeping endpoints 404-free for the
P9 cutover.
"""
from __future__ import annotations

from fastapi import APIRouter
from app.agents.taskmaster_service import (
    _now,
    PrdBody,
    _templates,
    ApplyTemplateBody,
    AddTaskBody,
    ParsePrdBody,
    UpdateTaskBody,
)


from app.agents import taskmaster_service as _svc

router = APIRouter()


@router.get("/installation-status")
async def installation_status() -> dict:
    return await _svc.installation_status()


@router.get("/taskmaster-server")
async def taskmaster_server() -> dict:
    return {"hasMCPServer": False, "servers": []}


@router.get("/tasks/{project_id}")
async def get_tasks(project_id: str) -> dict:
    return await _svc.get_tasks(project_id=project_id)


# --- PRD files --------------------------------------------------------------

@router.get("/prd/{project_id}")
async def list_prd(project_id: str) -> dict:
    return await _svc.list_prd(project_id=project_id)


@router.post("/prd/{project_id}")
async def save_prd(project_id: str, body: PrdBody) -> dict:
    return await _svc.save_prd(project_id=project_id, body=body)


@router.get("/prd/{project_id}/{file_name}")
async def read_prd(project_id: str, file_name: str) -> dict:
    return await _svc.read_prd(project_id=project_id, file_name=file_name)


@router.get("/prd-templates")
async def prd_templates() -> dict:
    return {"templates": _templates(), "timestamp": _now()}


@router.post("/apply-template/{project_id}")
async def apply_template(project_id: str, body: ApplyTemplateBody) -> dict:
    return await _svc.apply_template(project_id=project_id, body=body)


# --- CLI-driven endpoints (require task-master CLI) -------------------------

@router.post("/init/{project_id}")
async def init_taskmaster(project_id: str) -> dict:
    return await _svc.init_taskmaster(project_id=project_id)


@router.post("/add-task/{project_id}")
async def add_task(project_id: str, body: AddTaskBody) -> dict:
    return await _svc.add_task(project_id=project_id, body=body)


@router.post("/parse-prd/{project_id}")
async def parse_prd(project_id: str, body: ParsePrdBody) -> dict:
    return await _svc.parse_prd(project_id=project_id, body=body)


@router.put("/update-task/{project_id}/{task_id}")
async def update_task(project_id: str, task_id: str, body: UpdateTaskBody) -> dict:
    return await _svc.update_task(project_id=project_id, task_id=task_id, body=body)
