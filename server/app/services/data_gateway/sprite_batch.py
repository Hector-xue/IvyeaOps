"""卖家精灵批次的授权检查。调度端与桌面端共用同一规则，只依赖状态和节点视图。"""

from __future__ import annotations

import json
import time

from app.core.errors import ServiceError
from app.services import warehouse
from . import routing, state, sprite_wire
from .web_query import ReadUnavailable

METHODS = {"paired_asin": routing.ASIN, "paired_keyword": routing.KEYWORD,
           **{"paired_" + k: k for k in sprite_wire.TABLES}}
SOURCE = state.SPRITE
TASK_TYPE = 'member.sellersprite'
LIFETIME = 1800


def grant(c):
    cfg = state.permission_row(c, SOURCE)
    if not (cfg["enabled"] and cfg["node"] and cfg["node"] != state.BUILTIN and cfg["on_demand"]):
        raise ServiceError(409, "请选择已授权且允许按需查询的卖家精灵配对电脑")
    return cfg


def check_node(cfg, scope, site, nodes):
    node = next((n for n in nodes() if n["id"] == cfg["node"]), None)
    method = METHODS[scope]
    kind = method if method in sprite_wire.TABLES else routing.CATALOG[method].kind
    if (not node or not node["online"] or node["locked"] or TASK_TYPE not in node["types"]
            or f"sellersprite:{kind}:{site}" not in node["member_scopes"]):
        raise ReadUnavailable(409, "配对电脑离线、锁屏或未登记该站点查询，已停止批次", "node")


def current(c, job, nodes):
    cfg = grant(c)
    batch = job["batch"]
    if (not warehouse.enabled() or cfg["rev"] != job["rev"] or cfg["node"] != batch["node"]
            or cfg["changed"] != batch["changed"] or not 0 <= time.time() - batch["start"] < LIFETIME
            or not c.execute("""SELECT 1 FROM web_refresh WHERE run=? AND scope=? AND site=? AND rev=?
                                AND source=? AND status='running' AND enabled=0""",
                             (job["run"], job["scope"], job["site"], job["rev"], SOURCE)).fetchone()):
        raise ReadUnavailable(409, "批次已停止、过期或授权已变化，保留已入仓项目", "batch")
    check_node(cfg, job["scope"], job["site"], nodes)
    return cfg


def active_task(task, nodes):
    """由 desk 事务内的领单、重连、上报及结束路径调用，不信任旧端持有的批次。"""
    params = task["params"]
    scope = "paired_" + str(params.get("kind"))
    run = params.get("_batch_run")
    if sprite_wire.table(task) and not sprite_wire.registered(task["id"]):
        return False
    if not run or scope not in METHODS or task["type"] != TASK_TYPE:
        return False
    with state.db() as c:
        row = c.execute("""SELECT w.rev, r.query FROM web_refresh w JOIN web_refresh_request r
                           USING(scope,site,rev) WHERE w.run=? AND w.scope=? AND w.site=?
                           AND w.source=? AND r.missing_only=1 AND EXISTS (
                               SELECT 1 FROM dispatch WHERE source=w.source AND task=? AND node=? AND status='running'
                           )""", (run, scope, params["site"], SOURCE, task["id"], task["node_id"])).fetchone()
        if not row:
            return False
        try:
            batch = json.loads(row["query"])
            cfg = current(c, {"scope": scope, "site": params["site"], "run": run, "rev": row["rev"], "batch": batch}, nodes)
            return (cfg["node"] == task["node_id"] and task["created_by"] == batch["actor"]
                    and params["query"] in batch["items"])
        except (KeyError, TypeError, ValueError, ServiceError):
            return False


def progress(task, body):
    detail = sprite_wire.progress(task, body)
    with state.db(True) as c:
        if not c.execute("""UPDATE web_refresh SET detail=?,updated=? WHERE run=? AND status='running'
                            AND source=?""", (detail, time.time(), task["params"]["_batch_run"], SOURCE)).rowcount:
            raise ValueError("批次已停止")
