"""桌面操作员（本机节点）的接口。两组，鉴权方式不同：

  /api/desk        管理端（工作台里的人）：发节点令牌、派任务、看步骤回放、确认 / 拒绝 R3 步骤、取消
  /api/desk-node   节点端（用户电脑上的 ``ivyea node``）：Authorization: Bearer ivnode_… ；
                   不认 Cookie，所以和 /api/mcp 一样不在 CSRF 的攻击面里（main.py 的 Origin 守卫豁免）

规则都在 services/desk/service.py，这里只收参、鉴权、转错误码。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, StrictBool

from app.core.security import require_user
from app.services.desk import service as svc
from app.services.desk import store, task_types

router = APIRouter()          # 挂在 /api/desk（管理端，main.py 统一加管理员依赖）
node_router = APIRouter()     # 挂在 /api/desk-node（节点端，Bearer 令牌）


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except svc.DeskError as exc:
        raise HTTPException(exc.status, str(exc)) from None


async def _acall(fn, *a, **kw):
    try:
        return await fn(*a, **kw)
    except svc.DeskError as exc:
        raise HTTPException(exc.status, str(exc)) from None


# ── 管理端 ──────────────────────────────────────────────────────────────────

class NodeBody(BaseModel):
    name: str = Field("", max_length=60)


class TaskBody(BaseModel):
    type: str
    params: Dict[str, Any] = {}
    node_id: str = ""
    title: str = Field("", max_length=200)


class DecideBody(BaseModel):
    approve: StrictBool


@router.get("/desk")
def overview(_u: str = Depends(require_user)) -> Dict[str, Any]:
    tasks = svc.tasks(limit=30)
    pending = store.pending_confirms()
    # 较早派发的任务可能此刻才进入确认。通知和设备筛选必须能找到原电脑。
    missing = {c["task_id"] for c in pending} - {t["id"] for t in tasks}
    if missing:
        tasks.extend(svc.task_view(t) for t in store.awaiting_decision() if t["id"] in missing)
    return {"nodes": svc.nodes(), "tasks": tasks, "catalog": task_types.catalog(),
            "confirms": [{"id": c["id"], "task_id": c["task_id"], "deadline": c["deadline"], **(c.get("body") or {})}
                         for c in pending]}


@router.post("/desk/nodes")
def add_node(body: NodeBody, _u: str = Depends(require_user)) -> Dict[str, Any]:
    out = store.add_node(body.name)
    return {"node": svc.node_view(out["node"]), "token": out["token"]}


@router.delete("/desk/nodes/{node_id}")
def revoke_node(node_id: str, _u: str = Depends(require_user)) -> Dict[str, Any]:
    if not store.revoke_node(node_id):
        raise HTTPException(404, "没有这台电脑")
    return {"ok": True}


@router.post("/desk/tasks")
def create_task(body: TaskBody, user: str = Depends(require_user)) -> Dict[str, Any]:
    if body.type.startswith("member."):
        raise HTTPException(403, "会员查询必须从数据网关发起")
    if body.type == "desk.form":
        raise HTTPException(403, "业务表单须从已确认的业务工单派发")
    return _call(svc.create, body.type, body.params, node_id=body.node_id, title=body.title, by=user)


@router.get("/desk/tasks/{task_id}")
def task_detail(task_id: str, _u: str = Depends(require_user)) -> Dict[str, Any]:
    return _call(svc.detail, task_id)


@router.post("/desk/tasks/{task_id}/resume")
def resume(task_id: str, _u: str = Depends(require_user)) -> Dict[str, Any]:
    return _call(svc.resume, task_id)


@router.post("/desk/tasks/{task_id}/cancel")
def cancel_task(task_id: str, user: str = Depends(require_user)) -> Dict[str, Any]:
    return _call(svc.cancel, task_id, by=user)


@router.post("/desk/confirms/{cid}")
def decide(cid: str, body: DecideBody, user: str = Depends(require_user)) -> Dict[str, Any]:
    return _call(svc.decide, cid, body.approve, user)


# ── 节点端 ──────────────────────────────────────────────────────────────────

def _node(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    node = store.node_by_token(token)
    if not node:
        raise HTTPException(401, "节点令牌无效或已吊销（到 系统配置 → 电脑节点 重新添加）")
    return node


class HelloBody(BaseModel):
    platform: str = Field("", max_length=80)
    version: str = Field("", max_length=40)
    drivers: list[str] = Field(default_factory=list, max_length=50)
    locked: bool = False
    apps: list[str] = Field(default_factory=list, max_length=50)
    types: list[str] = Field(default_factory=list, max_length=50)
    script_health: dict[str, int] = Field(default_factory=dict, max_length=4)
    member_scopes: list[str] = Field(default_factory=list, max_length=64)


class ReportBody(BaseModel):
    kind: str
    body: Dict[str, Any] = {}


class FinishBody(BaseModel):
    ok: StrictBool
    result: Any = None
    error: str = ""


@node_router.post("/hello")
def node_hello(body: HelloBody, node: Dict[str, Any] = Depends(_node)) -> Dict[str, Any]:
    return _call(svc.hello, node, body.model_dump(exclude_unset=True))


@node_router.post("/poll")
async def node_poll(wait: float = 25.0, node: Dict[str, Any] = Depends(_node)) -> Dict[str, Any]:
    return {"task": await _acall(svc.poll, node, wait)}


@node_router.post("/tasks/{task_id}/report")
def node_report(task_id: str, body: ReportBody, node: Dict[str, Any] = Depends(_node)) -> Dict[str, Any]:
    return _call(svc.report, node, task_id, body.kind, body.body)


@node_router.post("/tasks/{task_id}/confirms/{cid}/wait")
async def node_wait_confirm(task_id: str, cid: str, wait: float = 25.0,
                            node: Dict[str, Any] = Depends(_node)) -> Dict[str, Any]:
    return await _acall(svc.wait_confirm, node, task_id, cid, wait)


@node_router.post("/tasks/{task_id}/finish")
def node_finish(task_id: str, body: FinishBody, node: Dict[str, Any] = Depends(_node)) -> Dict[str, Any]:
    return _call(svc.finish, node, task_id, body.ok, body.result, body.error)

@node_router.get("/tasks/{task_id}/images/{index}")
def node_image(task_id: str, index: int, node: Dict[str, Any] = Depends(_node)):
    import json
    from fastapi import Response
    from app.services.commerce import assets

    task = _call(svc._own, node, task_id)
    if task["type"] != "desk.form" or task["status"] != "running":
        raise HTTPException(409, "只有正在执行的指定电脑能下载本次成图")
    images = json.loads(task["params"]["packet"]).get("images", [])
    if index < 0 or index >= len(images):
        raise HTTPException(404)
    data, media = assets.load(images[index], public=False)
    return Response(data, media_type=media, headers={"Cache-Control": "private, no-store"})
