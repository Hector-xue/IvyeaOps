"""配对电脑的显式只读批次。沿用单条派单、速率和日观测，不下发会话或网页脚本。"""

from __future__ import annotations

import json
import time

from app.core.errors import ServiceError
from app.services import warehouse
from app.services.desk import store as desk_store
from app.services.warehouse import policy
from . import cache, member, providers, routing, sprite_research, state
from .web_query import ReadUnavailable

METHODS = {"paired_asin": routing.ASIN, "paired_keyword": routing.KEYWORD}
SOURCE = member.SPRITE
LIFETIME = 1800


def grant(c):
    cfg = member._get(c, SOURCE)
    if not (cfg["enabled"] and cfg["node"] and cfg["node"] != member.BUILTIN and cfg["on_demand"]):
        raise ServiceError(409, "请选择已授权且允许按需查询的卖家精灵配对电脑")
    return cfg


def _items(scope, site, items):
    if not isinstance(items, list) or not 1 <= len(items) <= 10 or site not in member.SITES:
        raise ServiceError(422, "请在同一站点列出 1 至 10 个单品或关键词")
    method = METHODS[scope]
    ordered = {}
    for raw in items:
        if not isinstance(raw, str):
            raise ServiceError(422, "查询项须为文字")
        if method == routing.ASIN:
            query, _ = routing.normalize(method, raw, "", site)
        else:
            sprite_research.validate(raw)
            query, _ = routing.normalize(method, "", raw, site)
        ordered.setdefault(query.casefold(), query)
    return list(ordered.values())


def _node(cfg, scope, site):
    node = next((n for n in member.desk.nodes() if n["id"] == cfg["node"]), None)
    kind = routing.CATALOG[METHODS[scope]].kind
    if (not node or not node["online"] or node["locked"] or member.registered(SOURCE) not in node["types"]
            or f"sellersprite:{kind}:{site}" not in node["member_scopes"]):
        raise ReadUnavailable(409, "配对电脑离线、锁屏或未登记该站点查询，已停止批次", "node")


# 同时需要两个库时固定先拿桌面队列写事务，再访问授权库。无跨 await 持锁。
@desk_store.atomic
def change(scope, site, revision, action, items, actor):
    now = time.time()
    with state.db(True) as c:
        cfg = grant(c)
        if cfg["rev"] != revision:
            raise ServiceError(409, "配对授权已变化，请重新确认")
        key = scope, site, revision
        if action == "stop" and items is None:
            c.execute("""UPDATE web_refresh SET status='stopped',run='',updated=?,detail='已停止配对查询'
                         WHERE scope=? AND site=? AND rev=? AND status IN ('running','queued')""", (now, *key))
            return
        if action != "paired_batch" or not actor:
            raise ServiceError(422, "配对电脑只接受管理员明确提交的批次或停止命令")
        if not warehouse.enabled():
            raise ServiceError(409, "请先开启本机数据仓")
        queries = _items(scope, site, items)
        _node(cfg, scope, site)
        if c.execute("""SELECT 1 FROM web_refresh WHERE source=? AND status IN ('running','queued')""",
                     (SOURCE,)).fetchone():
            raise ServiceError(409, "该会员来源已有批次，请稍后重试")
        request = json.dumps({"items": queries, "actor": actor, "node": cfg["node"],
                              "changed": cfg["changed"], "start": now}, ensure_ascii=False)
        c.execute("""INSERT OR REPLACE INTO web_refresh(scope,site,rev,source,status,updated,total)
                     VALUES(?,?,?,?,'queued',?,?)""", (*key, SOURCE, now, len(queries)))
        c.execute("INSERT OR REPLACE INTO web_refresh_request VALUES(?,?,?,?,1)", (*key, request))


def targets(job):
    if job["source"] != SOURCE or job["enabled"] or not job.get("missing_only"):
        raise ServiceError(409, "配对批次不支持计划派发")
    batch = json.loads(job["query"])
    job["batch"] = batch
    return _items(job["scope"], job["site"], batch["items"])


def current(c, job):
    cfg = grant(c)
    batch = job["batch"]
    if (not warehouse.enabled() or cfg["rev"] != job["rev"] or cfg["node"] != batch["node"]
            or cfg["changed"] != batch["changed"] or not 0 <= time.time() - batch["start"] < LIFETIME
            or not c.execute("""SELECT 1 FROM web_refresh WHERE run=? AND scope=? AND site=? AND rev=?
                                AND source=? AND status='running' AND enabled=0""",
                             (job["run"], job["scope"], job["site"], job["rev"], SOURCE)).fetchone()):
        raise ReadUnavailable(409, "批次已停止、过期或授权已变化，保留已入仓项目", "batch")
    _node(cfg, job["scope"], job["site"])
    return cfg


@desk_store.atomic
def enqueue(job, claim, params, title):
    # 回填 dispatch 后才提交可领取的任务。中断导致的孤立记录不允许继续派发。
    with state.db(True) as c:
        cfg = current(c, job)
        batch = job["batch"]
        params["expires"] = min(params["expires"], int(batch["start"] + LIFETIME))
        if params["expires"] <= time.time():
            raise ReadUnavailable(409, "配对批次已到期", "batch")
        task = member.desk.create(member.registered(SOURCE), params, node_id=cfg["node"],
                                  by=batch["actor"], title=title, batch_run=job["run"])
        if c.execute("""UPDATE dispatch SET task=? WHERE id=? AND status='running'
                        AND source=? AND node=? AND task=''""",
                     (task["id"], claim, SOURCE, cfg["node"])).rowcount != 1:
            raise ReadUnavailable(409, "配对任务已撤回", "batch")
        return task["id"]


def active_task(task):
    """由 desk 事务内的领单、重连、上报及结束路径调用，不信任旧端持有的批次。"""
    params = task["params"]
    scope = "paired_" + str(params.get("kind"))
    run = params.get("_batch_run")
    if not run or scope not in METHODS or task["type"] != member.registered(SOURCE):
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
            cfg = current(c, {"scope": scope, "site": params["site"], "run": run, "rev": row["rev"], "batch": batch})
            return (cfg["node"] == task["node_id"] and task["created_by"] == batch["actor"]
                    and params["query"] in batch["items"])
        except (KeyError, TypeError, ValueError, ServiceError):
            return False


@desk_store.atomic
def _save(job, addr, payload):
    with state.db(True) as c:
        current(c, job)
        if not cache.remember(addr, payload, time.time()):
            raise ServiceError(503, "配对查询未能写入数据仓，已停止后续读取")


async def read(job, query):
    def check():
        with state.db() as c:
            return current(c, job)

    cfg = check()
    method = METHODS[job["scope"]]
    kind = routing.CATALOG[method].kind
    addr = cache.address(SOURCE, cfg["rev"], method, query, job["site"])
    if cache.get(addr, cache.schedule()[method] * policy.DAY):
        cache.hit(SOURCE, 1)
        return "已复用有效的配对查询结果"
    # 独占本批任务，避免取消时影响其他页面正在等待的共享查询。
    result = await member.fetch(SOURCE, cfg, kind, query, job["site"], job["batch"]["actor"],
                                paired_check=check, paired_job=job)
    data = providers.card(SOURCE, method, query, job["site"], result.pop("values"))
    _save(job, addr, {"data": data, **result, "warnings": []})
    return "已保存配对查询结果"
