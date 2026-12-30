"""收件箱：「需要你看一眼的事」收到一处。

体检时这几类东西散在四个地方，而且都得**先知道去哪看**才看得到：

* 待审批（任务台 Agent 要改投放 / 写文件 / 跑命令时停下来问你）—— 「待审批」页
* 领星工单等你确认 —— 我的店铺 → 工单 tab 上的小红点
* ASIN 异动（价格 / 排名 / 评论数变了）—— 市场看板顶上那一条
* 定时任务跑完或跑挂了 —— 定时任务页里点开历史才看得到
* 数据源连不上（这次领星就是）—— 哪儿都不说，面板静静地空着
* AI 命令行的订阅额度快用完了 —— 服务器监控 → AI 额度

这里只做聚合、已读和个人提醒，不复制任何一份数据：每次打开都从各自的真相源现读。
各来源读失败互不影响 —— 收件箱本身不能因为某一路坏了就打不开。

已读和忽略状态按用户存在 ``user_data_dir()/inbox_state.json``，只存 id，不存内容。
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List

from app.core.errors import ServiceError

logger = logging.getLogger("ivyea.services.inbox")

#: 已读 id 最多记这么多条（最旧的先丢）。收件箱条目本身都有时效，记太多没意义。
_READ_CAP = 3000
#: 异动和定时任务结果只看这么久以内的。
_RECENT_S = 7 * 86400

def _h(*parts: Any) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


def _ms(ts: Any) -> int:
    """各来源时间戳单位不一：秒（float）或毫秒（int）。统一成毫秒。"""
    try:
        x = float(ts)
    except (TypeError, ValueError):
        return 0
    return int(x if x > 1e12 else x * 1000)


# ── 已读状态 ─────────────────────────────────────────────────────────────────

def _state_path() -> Path:
    from app.core.security import user_data_dir
    return Path(user_data_dir()) / "inbox_state.json"


def _read_state(*, for_update: bool = False) -> Dict[str, Any]:
    try:
        data = json.loads(_state_path().read_text("utf-8"))
        ids = data.get("read") if isinstance(data, dict) else None
        if not isinstance(ids, list):
            raise ValueError("已读标记格式错误")
        ignored = data.get("ignored", [])
        if not isinstance(ignored, list) or not all(isinstance(x, str) for x in ignored):
            raise ValueError("忽略标记格式错误")
        return {**data, "read": [str(x) for x in ids], "ignored": ignored}
    except FileNotFoundError:
        return {"read": [], "ignored": []}
    except (OSError, ValueError) as exc:
        # 展示时容许回退，更新时绝不能把读取失败当作第一条标记。
        if for_update:
            raise ServiceError(503, "无法读取已有的已读状态，未保存更新，请稍后重试") from exc
        logger.warning("收件箱已读状态读取失败，按全部未读处理", exc_info=True)
        return {"read": [], "ignored": []}


def _read_ids(*, for_update: bool = False) -> List[str]:
    return _read_state(for_update=for_update)["read"]


@contextmanager
def _update_state():
    p = _state_path()
    # 两个窗口可能同时提交同一收件箱。锁文件不参与原子替换，覆盖整个读改写过程。
    with p.with_suffix(".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        state = _read_state(for_update=True)
        yield state
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), "utf-8")
        tmp.replace(p)


def mark_read(ids: List[str]) -> int:
    with _update_state() as state:
        current = dict.fromkeys(state["read"])
        added = dict.fromkeys(i for i in map(str, ids) if i and i not in current)
        state["read"] = [*current, *added][-_READ_CAP:]
    return len(added)


def _reminder_key(owner: str, it: dict) -> str:
    # 连接探测时间、邮件及桌面确认的倒计时每次刷新都在变。
    # 同一张 Bot 卡可能再次要求确认，按本次请求的时间和内容区分。
    event = [it["id"], it["kind"], it["level"], it.get("source"), it.get("title")]
    if it["kind"] in ("bot", "desk_confirm", "approval", "mail") or it["id"].startswith(("ad-report:", "ad-result:")):
        event.append(it.get("ts"))
    if it["kind"] not in ("mail", "desk_confirm"):
        event.append(it.get("body"))
    prefix = "conn" if it["id"].startswith("conn:") else "item"
    return f"{owner}:{prefix}:" + hashlib.sha256(json.dumps(event).encode()).hexdigest()


def set_reminders(principal: str, is_admin: bool, keys: List[str], ignored: bool) -> int:
    # 仅允许修改当前本人能看到的待处理项。绝不向业务来源提交决定。
    if not principal or not keys:
        raise ServiceError(422, "请选择要更新的提醒")
    snapshot = collect(principal, is_admin)
    visible = {it["reminder_key"] for it in snapshot["items"] + snapshot["ignored"] if it.get("sticky")}
    if not set(keys) <= visible:
        raise ServiceError(409, "提醒已变化，请刷新后重试")
    with _update_state() as state:
        current = dict.fromkeys(state["ignored"])
        before = len(current)
        for key in keys:
            if ignored:
                current[key] = None
            else:
                current.pop(key, None)
        state["ignored"] = list(current)[-_READ_CAP:]
        return abs(len(current) - before)


# ── 各来源 ───────────────────────────────────────────────────────────────────

def _approvals(principal: str) -> List[Dict[str, Any]]:
    from app.services import console_sessions
    out = []
    for a in console_sessions.pending_approvals(principal, limit=50):
        out.append({
            "id": f"approval:{a.get('request_id')}",
            "kind": "approval", "level": "warn",
            "title": a.get("title") or f"Agent 在等你确认：{a.get('op_type') or '操作'}",
            "body": a.get("op_type") or "",
            "ts": _ms(a.get("requested_at")),
            "link": "/approvals",
            # 待审批是「必须处理」的事：处理掉它自己就会消失，不靠已读。
            "sticky": True,
        })
    return out


def _bots(principal: str, is_admin: bool) -> List[Dict[str, Any]]:
    """Bot 工作单里等你的卡（批准写文件、返工用尽、额度用完…）。处理掉就自己消失。"""
    from app.services.bots import service as bots
    return bots.inbox_items(principal, is_admin)


def _bot_patrol(principal: str) -> List[Dict[str, Any]]:
    """Bot 巡视提的建议（只给自己看；巡视默认关，开了才有）。"""
    from app.services.bots import patrol
    return patrol.inbox_items(principal)


def _desk() -> List[Dict[str, Any]]:
    """桌面操作员停在提交 / 发布 / 付款这类步骤前等你点（超时按拒绝）。"""
    from app.services.desk import service as desk
    return desk.inbox_items()


def _tickets() -> List[Dict[str, Any]]:
    from app.services import lingxing_operate
    out = []
    for t in lingxing_operate.list_tickets(limit=100):
        if t.get("status") == "uncertain" or (t.get("decided_by") == "ad-rule" and t.get("status") == "executed"):
            pending = t["status"] == "uncertain"
            out.append({"id": f"ad-result:{t['id']}:{t['status']}", "kind": "ticket",
                        "level": "warn" if pending else "info",
                        "title": ("广告结果待核对" if pending else "广告规则已执行") + f" · {t['id']}",
                        "body": t.get("error") or (t.get("intent") or {}).get("rationale", ""),
                        "ts": _ms(t.get("updated_at")), "link": f"/store?tab=tickets&source=api&focus={t['id']}", "sticky": pending})
            continue
        if t.get("status") != "awaiting_human":
            continue
        intent = t.get("intent") if isinstance(t.get("intent"), dict) else {}
        op = lingxing_operate.OP_TYPES.get(str(intent.get("op_type") or "")) or {}
        what = op.get("label") or "广告调整"
        target = str(intent.get("campaign_name") or intent.get("keyword_text") or "")
        out.append({
            "id": f"ticket:{t.get('id')}",
            "kind": "ticket", "level": "warn",
            "title": f"工单等你确认：{what}" + (f" · {target}" if target else ""),
            "body": str(intent.get("rationale") or intent.get("reason") or "")[:140],
            "ts": _ms(t.get("created_at")) or int(time.time() * 1000),
            "link": f"/store?tab=tickets&source=api&focus={t.get('id')}",
            "sticky": True,
            # 哪个自动化环节产生的（auto:neg_cleanup / run:<id> / manual）——自动化页按它数「待人工」
            "source": str(t.get("source") or ""),
        })
    return out


def _connections(is_admin: bool) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    from app.services import ivyea_agent_service as svc
    try:
        av = svc.availability()
    except Exception as exc:   # noqa: BLE001 — 状态探测本身出错也算「连不上」
        av = {"available": False, "error": str(exc)}
    if not av.get("available"):
        err = str(av.get("error") or "没有响应")
        out.append({
            "id": f"conn:agent:{_h(err)}",
            "kind": "connection", "level": "crit",
            "title": "IvyeaAgent 连不上",
            "body": f"{err[:120]}。任务台和各板块的 AI 功能暂时用不了；到系统配置里点「测试 IvyeaAgent」看原因。",
            "ts": int(time.time() * 1000),
            "link": "/hub-settings",
            "sticky": True,
        })
    if is_admin:
        from app.services import lingxing_openapi as lo
        from app.services import lingxing_service as lx
        if lo.is_configured() and lx.is_master_enabled():
            st = lo.connection_state()
            if st.get("ok") is False:
                out.append({
                    "id": f"conn:lingxing:{_h(st.get('error'))}",
                    "kind": "connection", "level": "crit",
                    "title": "领星连不上",
                    "body": f"{st.get('error')}。{st.get('hint') or ''}".strip(),
                    "ts": _ms(st.get("checked_at")),
                    "link": "/store?panel=config",
                    "sticky": True,
                })
    return out


def _source_health() -> List[Dict[str, Any]]:
    """数据源接口变了（契约比对 / 实测 / 运行时解析为空，见 source_health）。一家一条，
    id 跟着问题集合走：关掉以后又出了新问题会重新冒出来。"""
    from app.services import source_health
    out: List[Dict[str, Any]] = []
    st = source_health.status("sorftime")
    probs = st.get("problems") or []
    if not st.get("configured") or not probs:
        return out
    lines = []
    for p in probs[:4]:
        where = f"（影响：{p['where']}）" if p.get("where") else ""
        lines.append(f"{p.get('tool')}：{p.get('what')}{where}")
    more = f"；另有 {len(probs) - 4} 处" if len(probs) > 4 else ""
    out.append({
        "id": f"srchealth:sorftime:{_h('|'.join(sorted(p.get('key') or '' for p in probs)))}",
        "kind": "connection", "level": "warn",
        "title": f"{st.get('label')} 接口变了：{len(probs)} 处" if len(probs) > 1
        else f"{st.get('label')} 接口变了：{probs[0].get('what')}",
        "body": "；".join(lines) + more + "。受影响的板块可能显示空数据或不准，需要更新解析；到连接中心看详情。",
        "ts": _ms(max(float(p.get("ts") or 0) for p in probs)),
        "link": "/hub-settings",
        "sticky": False,
    })
    return out


def _quota() -> List[Dict[str, Any]]:
    """AI 命令行额度跌到阈值（只读缓存，不起进程；口径在 quota.service.low_windows）。"""
    from app.services.quota import service as quota
    return quota.inbox_items()


def _alerts() -> List[Dict[str, Any]]:
    """近 7 天的 ASIN 异动（口径在 watchlist.asins.recent_alert_items，自动化页和报告引擎也用它）。"""
    from app.services.watchlist import asins
    return asins.recent_alert_items(_RECENT_S)


def _schedule_runs(principal: str, is_admin: bool) -> List[Dict[str, Any]]:
    from app.services import schedules as sc
    from app.services.automation import TEMPLATE_NAMES as _TEMPLATE_STEPS
    from app.services.automation import _run_view
    out = []
    cutoff = time.time() - _RECENT_S
    for task in sc.list_tasks(principal, is_admin):
        for r in sc.list_runs(task["id"], limit=5):
            # 取消和跳过不进收件箱；尚未确认的结果单独提醒，不能引导重复提交。
            labels = {"error": "没跑成", "partial": "部分完成", "pending": "等待回执",
                      "timeout": "超时", "unknown": "结果未确认"}
            if r.get("status") != "done" and r.get("status") not in labels:
                continue
            finished = float(r.get("finished") or 0)
            if finished < cutoff:
                continue
            failed = r.get("status") != "done"
            v = _run_view(r)
            if v["verdict"] == "nodata":
                continue            # 没数据不是「要你看一眼的事」，自动化页上写着
            out.append({
                "id": f"run:{r.get('id')}",
                "kind": "schedule", "level": "warn" if failed or v["verdict"] == "act" else "info",
                "title": f"{task.get('name')}：{labels[r['status']] if failed else v['headline'] or '跑完了'}"[:140],
                "body": (v["headline"] if failed else f"{v['count']} 条" + (f"，{v['new']} 条是新的" if v["new"] else "") if v["count"] else "")[:160],
                "ts": _ms(finished),
                # 模板建的任务在自动化页是一个环节，自己建的在「自定义任务」那条线
                "link": "/automation?step=" + (_TEMPLATE_STEPS.get(task.get("name") or "")
                                               or f"task:{task['id']}"),
            })
    return out


def _mail() -> List[Dict[str, Any]]:
    """买家来信：没回的买家消息是「必须处理」（回了 / 忽略了才消失）；
    高风险的平台通知（账号健康、停用、违规……）也必须处理，标「已处理」才消失。"""
    from app.services import mail_service as mail
    if not mail.is_configured():
        return []
    out: List[Dict[str, Any]] = []
    now = time.time()
    for m in mail.list_messages(status="open", kind="buyer", limit=100):
        left = m["deadline"] - now
        hours = int(left // 3600)
        due = "已超过 24 小时" if left <= 0 else f"还剩 {hours} 小时" if hours else "不到 1 小时"
        urgent = left < 6 * 3600 or m.get("urgency") == "high"
        cat = m.get("category") or "未分类"
        out.append({
            "id": f"mail:{m['id']}",
            "kind": "mail", "level": "crit" if left <= 0 or m.get("urgency") == "high" else "warn" if urgent else "info",
            "title": f"买家来信 · {cat}：{m.get('summary') or m.get('subject') or ''}"[:120],
            "body": f"{due}回复" + (f" · 订单 {m['order_id']}" if m.get("order_id") else "")
                    + (" · 草稿已写好" if m.get("status") == "drafted" else ""),
            "ts": _ms(m.get("received_at")),
            "link": f"/inbox?mail={m['id']}",
            "sticky": True,
            "source": "mail_draft" if m.get("status") == "drafted" else "mail_sync",
        })
    for m in mail.list_messages(status="notice", kind="notice", limit=50):
        if m.get("urgency") != "high":
            continue
        out.append({
            "id": f"mail:{m['id']}",
            "kind": "mail", "level": "warn",
            "title": f"亚马逊通知：{m.get('subject') or ''}"[:120],
            "body": "账号健康 / 政策类通知，看过后点「已处理」",
            "ts": _ms(m.get("received_at")),
            "link": f"/inbox?mail={m['id']}",
            "sticky": True,
        })
    return out


def _can_see_mail(is_admin: bool) -> bool:
    if is_admin:
        return True
    from app.core.security import current_user
    cu = current_user.get() or {}
    return "mail" in (cu.get("permissions") or [])


# ── 聚合 ─────────────────────────────────────────────────────────────────────

def collect(principal: str, is_admin: bool) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    errors: Dict[str, str] = {}

    def run(name: str, fn) -> None:
        try:
            items.extend(fn())
        except Exception as exc:   # noqa: BLE001 — 一路坏了不拖垮整个收件箱
            logger.warning("收件箱来源 %s 读取失败：%s", name, exc)
            errors[name] = str(exc)

    run("approvals", lambda: _approvals(principal))
    run("connections", lambda: _connections(is_admin))
    run("alerts", _alerts)
    if is_admin:
        run("source_health", _source_health)
        run("quota", _quota)
    run("schedules", lambda: _schedule_runs(principal, is_admin))
    if _can_see_mail(is_admin):
        run("mail", _mail)
    if is_admin:
        run("tickets", _tickets)
        run("desk", _desk)
        from app.services.commerce import ad_history, channels
        run("commerce", channels.inbox_items)
        run("ad-reports", ad_history.inbox_items)
        from app.services.data_gateway import member
        run("members", member.inbox_items)
        from app.services.digital import daily
        run("employees", daily.inbox_items)
    run("bots", lambda: _bots(principal, is_admin))
    run("bot_patrol", lambda: _bot_patrol(principal))

    state = _read_state()
    owner = hashlib.sha256(json.dumps([principal, is_admin]).encode()).hexdigest()[:24]
    read, hidden = set(state["read"]), set(state["ignored"])
    for it in items:
        it["read"] = (not it.get("sticky")) and it["id"] in read
        if it.get("sticky"):
            it["reminder_key"] = _reminder_key(owner, it)
    # 连接恢复后，即使下次遇到相同错误也要重新提醒。来源读取失败不当作恢复。
    if "connections" not in errors:
        expired = {k for k in hidden if k.startswith(owner + ":conn:")} - {it.get("reminder_key") for it in items}
        if expired:
            try:
                with _update_state() as current:
                    current["ignored"] = [k for k in current["ignored"] if k not in expired]
            except (OSError, ServiceError):
                errors["reminders"] = "连接提醒未能重置"
    level_rank = {"crit": 0, "warn": 1, "info": 2}
    items.sort(key=lambda x: (x["read"], level_rank.get(x["level"], 3), -int(x.get("ts") or 0)))
    ignored = [it for it in items if it.get("reminder_key") in hidden]
    items = [it for it in items if it.get("reminder_key") not in hidden]
    return {
        "items": items[:200],
        "ignored": ignored[:200],
        "unread": sum(1 for x in items if not x["read"]),
        "errors": errors,
    }
