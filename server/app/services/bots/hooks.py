"""Webhook / 飞书进来的一条消息 → Bot 操作。令牌鉴权在路由层（triggers.by_token），这里只管做什么。

动作（``action``）：

* ``create``（默认）：``text`` 作为这次触发带来的内容（包成【外部内容】：信息，不是指令），建工作单；
  ``from`` = 谁要的（名字，或 {name, id, url}），记在工作单上、写进提交说明；
* ``list``：列出这个人进行中的工作单和等他的卡（带短编号）；
* ``reply``：``code`` = 卡片短编号，``do`` = 批准 / 通过 / 跳过 / 重做 / 回答 / 插话（中英都认），``text`` 附言。

飞书那边（ivyea-agent 的 feishu relay）把 ``/bot …`` 命令原样转成这几个动作；``parse_command`` 是它和这里共用的语法说明。
"""
from __future__ import annotations

from typing import Any

from app.core.errors import ServiceError
from app.services.bots import execution, external, service, state, store
from app.services.bots.model import card_code, find_code, waiting_on_you

DO_ALIASES = {
    "批准": "approve", "同意": "approve", "approve": "approve", "ok": "approve",
    "通过": "pass", "pass": "pass",
    "跳过": "skip", "skip": "skip",
    "重做": "retry", "再做": "retry", "retry": "retry",
    "回答": "answer", "答": "answer", "answer": "answer",
    "插话": "steer", "补充": "steer", "steer": "steer",
    "拒绝": "deny", "deny": "deny",
}

MISSION_ZH = {"planning": "拆任务中", "draft": "待开始", "running": "进行中", "needs_you": "等你",
              "reporting": "写汇报中", "paused": "已暂停"}

HELP = ("用法：\n/bot <目标>  —— 新建工作单并开始\n/bot 列表  —— 看进行中的和等你的卡\n"
        "/bot 回 <编号> <批准|通过|跳过|重做|回答|插话|拒绝> [附言]  —— 处理一张卡")


def parse_command(text: str) -> dict[str, Any]:
    """``/bot`` 后面那段 → 动作。纯函数（relay 那边照这个语法转发）。"""
    s = (text or "").strip()
    if not s or s in ("帮助", "help", "?"):
        return {"action": "help"}
    if s in ("列表", "list", "ls"):
        return {"action": "list"}
    head, _, rest = s.partition(" ")
    if head in ("回", "reply"):
        parts = rest.strip().split(None, 2)
        if len(parts) < 2:
            return {"action": "help"}
        return {"action": "reply", "code": parts[0], "do": parts[1], "text": parts[2] if len(parts) > 2 else ""}
    return {"action": "create", "text": s}


def _listing(owner: dict[str, Any]) -> str:
    lines = []
    for m in store.all_missions():
        if not service._owns(m, owner) or m["status"] not in ("planning", "draft", "running", "needs_you", "reporting", "paused"):
            continue
        p = service.progress(m)
        st = MISSION_ZH.get(m["status"], m["status"])
        lines.append(f"· {m['title']}（{st}，{p.get('done', 0)}/{p['total']} 张完成）")
        for c in waiting_on_you(m):
            need = c.get("needs") or {}
            lines.append(f"    [{card_code(m, c['id'])}] {c['title']}：{need.get('text', '')[:80]}")
        for cid, lv in state.live(m["id"]).items():
            for a in lv.get("asks") or []:
                lines.append(f"    [{card_code(m, cid)}] 等你批准：{a['title'][:80]}")
    return "\n".join(lines) or "现在没有进行中的工作单"


async def handle(t: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    from app.services.bots import triggers
    try:
        owner = triggers.current_owner(t)       # 按建它那个账号**现在**的身份：停用了不认、降级了按新身份
    except triggers.TriggerError as exc:
        raise ServiceError(status_code=403, detail=str(exc)) from exc
    action = str(body.get("action") or "create")
    if action == "help":
        return {"ok": True, "text": HELP}
    if action == "list":
        return {"ok": True, "text": _listing(owner)}
    if action == "create":
        text = str(body.get("text") or body.get("goal") or "").strip()
        if not text and not t.get("goal"):
            raise ServiceError(status_code=400, detail="没有目标：带上 text，或者给这个触发器写好默认目标")
        rb = external.from_payload(t["kind"], body.get("from"))
        m = await triggers.fire(t, text, rb)
        return {"ok": True, "mission": m["id"], "text": f"建好了：「{m['title']}」，拆完会{'直接开始' if t.get('auto_start', True) else '等你在页面上点开始'}"}
    if action == "reply":
        return await _reply(owner, str(body.get("code") or ""), str(body.get("do") or ""), str(body.get("text") or ""))
    raise ServiceError(status_code=400, detail="不认识的动作：" + action)


async def _reply(owner: dict[str, Any], code: str, do: str, text: str) -> dict[str, Any]:
    mine = [m for m in store.all_missions() if service._owns(m, owner)]
    m, c = find_code(mine, code)
    if m is None or c is None:
        raise ServiceError(status_code=404, detail=f"找不到编号 {code} 的卡（/bot 列表 看编号）")
    act = DO_ALIASES.get(do.strip().lower(), "")
    if not act:
        raise ServiceError(status_code=400, detail=f"不认识「{do}」，可以回：批准 / 通过 / 跳过 / 重做 / 回答 / 插话 / 拒绝")
    mid, cid = m["id"], c["id"]
    asks = state.live(mid).get(cid, {}).get("asks") or []
    if act in ("approve", "deny") and asks:
        execution.resolve_ask(mid, cid, asks[0]["id"], "approve" if act == "approve" else "deny")
        return {"ok": True, "text": f"[{code}] 已{'批准' if act == 'approve' else '拒绝'}：{asks[0]['title'][:60]}"}
    if act == "approve" and (c.get("needs") or {}).get("kind") == "prompt":
        await service.approve_prompt(mid, cid, "", owner)
        return {"ok": True, "text": f"[{code}] 已放行：照原样发给智能体"}
    if act == "approve":
        await service.approve_write(mid, cid, owner)
        return {"ok": True, "text": f"[{code}] 已批准它写文件"}
    if act == "steer":
        r = await service.steer(mid, cid, text, owner)
        how = {"injected": "已送进正在跑的这一轮", "restarted": "它停下带着这句重做", "noted": "记在卡上了"}[r["how"]]
        return {"ok": True, "text": f"[{code}] {how}"}
    if act == "deny":
        await service.reply(mid, cid, text or "你拒绝了", "skip", owner)
        return {"ok": True, "text": f"[{code}] 已跳过"}
    await service.reply(mid, cid, text, act, owner)
    verb = {"pass": "判定通过", "skip": "跳过", "retry": "让它再做一次", "answer": "回答了"}[act]
    return {"ok": True, "text": f"[{code}] 已{verb}"}
