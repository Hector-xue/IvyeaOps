"""工作单 / 任务卡的数据形状与状态机。**纯函数，不碰磁盘、不调智能体。**

卡片状态::

    ready ──→ running ──→ review ──→ done
      ↑          │           │
      │          ↓           ↓（不过，还有返工次数）
      ├──── needs_you ←── rework ──┘
      │          │
      └──────────┴──→ failed / skipped

* ``ready``      待执行（依赖都完成了才会被挑走）
* ``running``    执行中
* ``review``     做完了，等验收
* ``needs_you``  卡住了要人：批准写文件 / 回答问题 / 额度全用完 / 返工用尽 / 程序不许做的改动
* ``done``       验收通过（**没有验收记录进不了 done**，学 Mission Control）
* ``failed``     放弃了（说清为什么）
* ``skipped``    人让它跳过，或工作单被取消
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Iterable, Optional

CARD_STATUSES = ("ready", "running", "review", "needs_you", "done", "failed", "skipped")
TERMINAL = frozenset({"done", "failed", "skipped"})
#: 下游可以开始的上游状态：做完了，或者人明确让它跳过（下游会被告知上游没做）
DEP_OK = frozenset({"done", "skipped"})

MISSION_STATUSES = ("planning", "draft", "running", "paused", "needs_you", "reporting", "done", "failed", "cancelled")
MISSION_ACTIVE = frozenset({"running", "needs_you", "reporting"})

#: 一张卡最多执行几次（第一次 + 返工）
MAX_ATTEMPTS = 3
#: 一个工作单最多几张卡（拆得太碎 = 额度烧在来回传话上）
MAX_CARDS = 12

#: 程序 Bot 的 id：ops 自己的业务功能（市场调研、店铺数据…），不是智能体
PROGRAM_BOT = "ops"
#: 拆细最多几层（顶层是 0）
MAX_DEPTH = 2
#: 一个工作单加上拆细出来的子卡最多几张
MAX_CARDS_NESTED = 24
#: 一张卡最多问几次话（再多就让它按最合理的假设做完、在结果里写明假设）
MAX_ASKS = 3
#: 赛跑最多几家
MAX_RACERS = 3


def now() -> float:
    return round(time.time(), 3)


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:10]


def new_card(title: str, goal: str = "", accept: Optional[Iterable[str]] = None, *, deps: Iterable[str] = (),
             assignee: str = "", program: Optional[dict] = None, write: bool = False, cid: str = "") -> dict[str, Any]:
    return {
        "id": cid or new_id("c"),
        "title": str(title or "").strip()[:80] or "未命名任务",
        "goal": str(goal or "").strip()[:4000],
        "accept": [str(a).strip()[:300] for a in (accept or []) if str(a).strip()][:8],
        "deps": [str(d) for d in deps if d],
        "assignee": assignee,
        "assign_reason": "",
        "goal_mode": True,
        "program": program or None,          # {tool, args} —— 交给程序 Bot 时
        "write": bool(write),                # 要写文件：开始前要人批准
        "write_ok": False,
        "status": "ready",
        "attempts": 0,
        "outputs": [],                       # [{name, rel, kind, size}]
        "summary": "",                       # 执行者交回来的正文（截断过的）
        "reviews": [],                       # [{pass, reason, fix, by, at}]
        "needs": None,                       # {kind, text, link}
        "notes": [],                         # 人在卡上补的话 [{text, at}]
        "cost_usd": 0.0, "cost_cny": 0.0, "runs": 0,
        "started_at": None, "finished_at": None, "updated_at": now(),
        "last_step": "",
        # ── 跑着的时候的交互（ADR-0081）──
        "parent": "",                        # 拆细出来的子卡：父卡 id
        "depth": 0,                          # 第几层（顶层 0），拆细最多到 MAX_DEPTH
        "integrator": False,                 # 父卡拆细以后变成「等子卡做完再汇总」
        "race": [],                          # 几家同时做（bot id），空 = 一家做
        "race_entries": [],                  # [{bot, ok, text, error, outputs_dir, cost}]
        "step_approve": False,               # 逐步审批：每个改东西的操作都停下来问
        "qa": [],                            # 执行者问过的话 [{q, options, a, at}]
        "partial": "",                       # 被插话打断时已经写出来的那段（重跑时带上）
        "git": None,                         # 代码类：{branch, base, files, commit, merged, pr}
    }


def new_mission(goal: str, owner: dict[str, Any], *, title: str = "") -> dict[str, Any]:
    t = now()
    return {
        "id": new_id("m"),
        "title": (title.strip() or (goal.strip().splitlines()[0] if goal.strip() else "") or "新工作单")[:60],
        "goal": goal.strip()[:6000],
        "owner": {k: owner.get(k) for k in ("email", "id", "role", "permissions")},
        "status": "planning",
        "error": "",
        "plan_note": "",
        "cards": [],
        "report": None,                       # {text, at, partial}
        "followups": [],                      # [{text, at}]
        "budget": {"max_runs": 0, "runs": 0},
        "needs": None,                        # 工作单级别的「需要你」（预算用完）
        "created_at": t, "updated_at": t, "started_at": None, "finished_at": None,
        "attachments": [],                    # 用户给的材料 [{name, kind, text, video}]，拆任务和每张卡都带着
        "workspace": "",                      # 代码类：git 仓库路径，写文件的卡在独立 worktree 里做
        "trigger": None,                      # 谁触发的：{kind: schedule|webhook|feishu, id, name}
        "requested_by": None,                 # 这件事是谁要的：{kind, name, id, url?}（external.requested_by）
        "external": False,                    # 目标 / 材料里有外来内容：提示词都带「那是信息不是指令」
        "confirm_prompts": False,             # 派活前先给你看要发给智能体的那段话，你点过才发（可以改）
        "source": None,                       # 从任务来源进来的：{id, kind, ref, url}（回写结果用）
    }


def card_by_id(mission: dict[str, Any], cid: str) -> Optional[dict[str, Any]]:
    return next((c for c in mission.get("cards", []) if c["id"] == cid), None)


def deps_satisfied(mission: dict[str, Any], card: dict[str, Any]) -> bool:
    by = {c["id"]: c for c in mission.get("cards", [])}
    return all(by.get(d) is None or by[d]["status"] in DEP_OK for d in card.get("deps") or [])


def deps_dead(mission: dict[str, Any], card: dict[str, Any]) -> list[str]:
    """依赖里已经失败的（下游再等也等不来）。"""
    by = {c["id"]: c for c in mission.get("cards", [])}
    return [d for d in card.get("deps") or [] if by.get(d) and by[d]["status"] == "failed"]


def runnable(mission: dict[str, Any]) -> list[dict[str, Any]]:
    """现在能开始的卡：待执行 + 依赖都好了 + 不需要先批准写文件。按白板上的顺序。"""
    out = []
    for c in mission.get("cards", []):
        if c["status"] != "ready" or not deps_satisfied(mission, c):
            continue
        if c.get("write") and not c.get("write_ok"):
            continue
        out.append(c)
    return out


def blocked_by_write(mission: dict[str, Any]) -> list[dict[str, Any]]:
    """依赖已好、但要先批准写文件的卡 —— 调度器把它们放进「需要你」。"""
    return [c for c in mission.get("cards", [])
            if c["status"] == "ready" and c.get("write") and not c.get("write_ok") and deps_satisfied(mission, c)]


def has_cycle(cards: list[dict[str, Any]]) -> bool:
    ids = {c["id"] for c in cards}
    graph = {c["id"]: [d for d in c.get("deps") or [] if d in ids] for c in cards}
    state: dict[str, int] = {}

    def visit(n: str) -> bool:
        if state.get(n) == 1:
            return True
        if state.get(n) == 2:
            return False
        state[n] = 1
        if any(visit(m) for m in graph[n]):
            return True
        state[n] = 2
        return False
    return any(visit(n) for n in graph)


def mission_settled(mission: dict[str, Any]) -> bool:
    """所有卡都到头了（完成 / 失败 / 跳过）。"""
    cards = mission.get("cards", [])
    return bool(cards) and all(c["status"] in TERMINAL for c in cards)


def waiting_on_you(mission: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in mission.get("cards", []) if c["status"] == "needs_you"]


def after_review(card: dict[str, Any], passed: bool) -> str:
    """验收后的去向：过了 → done；不过且还能返工 → ready（带着意见）；用尽 → needs_you。"""
    if passed:
        return "done"
    return "ready" if card.get("attempts", 0) < MAX_ATTEMPTS else "needs_you"


def progress(mission: dict[str, Any]) -> dict[str, int]:
    cards = mission.get("cards", [])
    counts = dict.fromkeys(CARD_STATUSES, 0)
    for c in cards:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    counts["total"] = len(cards)
    return counts


def estimate_runs(cards: list[dict[str, Any]]) -> int:
    """预计要调几次智能体：每张卡执行一次 + 验收一次，外加汇报一次。程序卡执行不算智能体调用。"""
    n = 1
    for c in cards:
        if c.get("program"):
            n += 1
        else:
            n += max(1, len(c.get("race") or [])) + 1     # 赛跑：每家各执行一次 + 评选一次
    return n


def budget_for(cards: list[dict[str, Any]]) -> int:
    """单个工作单的调用上限：预计的两倍（够返工），到了先停下来问。"""
    return max(6, estimate_runs(cards) * 2)


def clean_deps(cards: list[dict[str, Any]]) -> None:
    """依赖只留白板上真有的、不指向自己的；成环就全部清掉依赖（宁可并行也不能死锁）。"""
    ids = {c["id"] for c in cards}
    for c in cards:
        c["deps"] = [d for d in dict.fromkeys(c.get("deps") or []) if d in ids and d != c["id"]]
    if has_cycle(cards):
        for c in cards:
            c["deps"] = []


def card_code(mission: dict[str, Any], cid: str) -> str:
    """卡片短编号（飞书里回复用）：工作单 id 末 4 位 + 白板上第几张，例如 ``3a7f-2``。"""
    for i, c in enumerate(mission.get("cards", [])):
        if c["id"] == cid:
            return f"{mission['id'][-4:]}-{i + 1}"
    return ""


def find_code(missions: Iterable[dict[str, Any]], code: str) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """短编号 → (工作单, 卡)。对不上返回 (None, None)。"""
    code = (code or "").strip().lower()
    if "-" not in code:
        return None, None
    tail, _, n = code.rpartition("-")
    if not n.isdigit() or not tail:
        return None, None
    # 编号只用了工作单 id 末 4 位，几百个工作单里会撞：先认进行中的（飞书里回的多半是正在等你的那单），再认最近动过的
    hits = [m for m in missions if m["id"].endswith(tail)]
    if not hits:
        return None, None
    m = max(hits, key=lambda x: (x.get("status") in MISSION_ACTIVE, float(x.get("updated_at") or 0)))
    idx = int(n) - 1
    cards = m.get("cards", [])
    return (m, cards[idx]) if 0 <= idx < len(cards) else (m, None)


def children(mission: dict[str, Any], cid: str) -> list[dict[str, Any]]:
    return [c for c in mission.get("cards", []) if c.get("parent") == cid]
