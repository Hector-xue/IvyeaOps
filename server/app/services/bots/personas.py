"""自建 Bot（分身）：一个名字 + 一句话角色 + 补充说明，跑在某一家智能体（引擎）上。

为什么要有：本机只剩一家智能体能用时，所有卡都派给它，验收也只能它自己复查自己。分身让它能分工
（执行 / 审查 / 测试 / 调研 / 文案），每个分身有自己的说明、每次新开上下文；验收至少换个角色重新核对。
**同一个引擎换角色复查不是独立验收**，验收记录里照实写明（``assign.reviewer_for``）。

* 存在 ``data_dir/bots/personas.json``；用户能建、改、删；全局智能体拆任务时也能自建（最多 :data:`MAX_AUTO` 个）；
* 引擎：空 = 跟随全局智能体；指定了某一家但它用不了时，退回全局智能体（名册上写明）；
* 分身落到哪个引擎上，只有 :func:`resolve` 一处说了算（名册建好时记下的那一份），``runner`` 拿它调智能体；
  其余模块只认 bot id，不读分身的引擎字段（守卫测试）。
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

from app.services.bots import employees
from app.services.bots.model import now

PREFIX = "p-"
#: 一共最多几个分身；其中智能体自建的最多几个
MAX_PERSONAS = 12
MAX_AUTO = 4
NAME_MAX = 16
ROLE_MAX = 60
BRIEF_MAX = 600

#: 内置模板（新建时可选；验收没人时自动用「审查员」）
TEMPLATES: list[dict[str, str]] = [
    *employees.templates(),
    {"key": "reviewer", "name": "审查员", "role": "按验收标准逐条核对结果、审查代码改动",
     "brief": "你是严格的审查员。只按标准逐条核对，引用原文或数字作依据；发现问题写清楚在哪、为什么、怎么改。"
              "不替执行者重做，不放过没有依据的结论。"},
    {"key": "tester", "name": "测试验证员", "role": "跑测试、补用例、复现问题",
     "brief": "你负责验证：先跑现有测试，再补缺的用例（边界、异常、跨时区之类）。结果写清跑了什么命令、几个通过几个失败。"},
    {"key": "researcher", "name": "调研员", "role": "取数、找竞品、整理事实和来源",
     "brief": "你负责调研：数据一律用工具取，标明来源和取数时间；取不到就直说缺什么，不编数字。"},
    {"key": "writer", "name": "文案", "role": "写标题、五点、描述和汇报",
     "brief": "你负责写作：先给成品，再给一两句取舍理由。短句，不写客套话，不夸大，不用没有依据的绝对化词。"},
    {"key": "rootcause", "name": "根因分析员", "role": "数据异常、报错、指标掉了时找根因",
     "brief": "你负责找根因：先列现象和时间线，再列候选原因并逐个用数据或日志证实 / 排除，最后只留证据最强的一两个。"
              "分清「相关」和「导致」；证据不够就写还缺什么数据、怎么取。不急着给修法。"},
    {"key": "patroller", "name": "运营巡检员", "role": "看库存、利润、广告大盘，挑出今天该处理的事",
     "brief": "你负责运营巡检：只看数据挑问题，按影响排序（断货风险 > 亏损 ASIN > 广告花费异常 > 其它）。"
              "每条写清看到了什么数字、为什么值得处理、建议谁去做什么。数据正常就说正常，不凑数。"},
]

_lock = threading.Lock()
#: 名册上次建好时，每个分身落到的引擎（resolve 读这一份，保证派活和执行看到的是同一家）
_resolved: dict[str, str] = {}


def _path() -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "bots" / "personas.json"


def is_persona(bot_id: str) -> bool:
    return str(bot_id or "").startswith(PREFIX)


def all_personas() -> list[dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [p for p in data if isinstance(p, dict) and is_persona(p.get("id", ""))] if isinstance(data, list) else []


def available(items=None) -> list[dict[str, Any]]:
    """已保存的分身优先。内置岗位有固定 id，未编辑时无需建档，也不占用户的名额。"""
    people = list(all_personas() if items is None else items)
    saved = {p.get("employee") for p in people}
    names = {_norm(p["name"]) for p in people}
    for key, desc in employees.STAFF.items():
        if key in saved:
            continue
        name = desc["name"]
        i = 1
        while _norm(name) in names:
            name = desc["name"] + ("·运营" if i == 1 else f"·运营{i}")
            i += 1
        people.append({"id": PREFIX + "staff-" + key, "name": name, "role": desc["role"],
                       "brief": desc["brief"], "employee": key, "engine": "", "created_by": "builtin",
                       "auto": False, "created_at": 0})
    return people


def _save(items: list[dict[str, Any]]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def get(pid: str) -> Optional[dict[str, Any]]:
    return next((p for p in available() if p["id"] == pid), None)


def _clean_name(name: str) -> str:
    return re.sub(r"[\s@]+", "", str(name or ""))[:NAME_MAX]


def _norm(name: str) -> str:
    return _clean_name(name).lower()


def validate(name: str, role: str, brief: str) -> tuple[str, str, str]:
    n = _clean_name(name)
    if not n:
        raise ValueError("分身要有个名字")
    return n, str(role or "").strip()[:ROLE_MAX], str(brief or "").strip()[:BRIEF_MAX]


def create(name: str, role: str = "", brief: str = "", *, engine: str = "", created_by: str = "you") -> dict[str, Any]:
    """建一个分身。同名（不分大小写、忽略空格）的直接返回已有的那个，不重复建。"""
    n, r, b = validate(name, role, brief)
    with _lock:
        items = all_personas()
        same = next((p for p in items if _norm(p["name"]) == _norm(n)), None)
        if same:
            return same
        if sum(not p.get("employee") for p in items) >= MAX_PERSONAS:
            raise ValueError(f"分身最多 {MAX_PERSONAS} 个，先删掉用不着的")
        p = {"id": PREFIX + uuid.uuid4().hex[:8], "name": n, "role": r, "brief": b, "engine": str(engine or ""),
             "created_by": created_by or "you", "auto": created_by != "you", "created_at": now()}
        items.append(p)
        _save(items)
        return p


def update(pid: str, *, name: Optional[str] = None, role: Optional[str] = None, brief: Optional[str] = None,
           engine: Optional[str] = None) -> dict[str, Any]:
    with _lock:
        items = all_personas()
        people = available(items)
        p = next((x for x in people if x["id"] == pid), None)
        if p is None:
            raise KeyError(pid)
        if p not in items:
            items.append(p)
        if name is not None:
            n = _clean_name(name)
            if not n:
                raise ValueError("分身要有个名字")
            if any(x["id"] != pid and _norm(x["name"]) == _norm(n) for x in people):
                raise ValueError(f"已经有叫「{n}」的分身了")
            p["name"] = n
        if role is not None:
            p["role"] = str(role).strip()[:ROLE_MAX]
        if brief is not None:
            p["brief"] = str(brief).strip()[:BRIEF_MAX]
        if engine is not None:
            p["engine"] = str(engine)
        p["auto"] = False          # 人改过就算人的了：不再计入「自建」上限
        _save(items)
        return p


def delete(pid: str) -> bool:
    with _lock:
        items = all_personas()
        left = [p for p in items if p["id"] != pid]
        if len(left) == len(items):
            return False
        _save(left)
        _resolved.pop(pid, None)
        return True


def ensure(specs: Iterable[dict[str, Any]], *, created_by: str) -> dict[str, str]:
    """智能体拆任务时声明要的分身 → 建好（同名复用），返回 {声明里的名字: 分身 id}。超出上限的忽略。"""
    out: dict[str, str] = {}
    for s in list(specs or [])[:MAX_AUTO]:
        if not isinstance(s, dict):
            continue
        name = _clean_name(s.get("name") or "")
        if not name:
            continue
        existing = next((p for p in all_personas() if _norm(p["name"]) == _norm(name)), None)
        if existing:
            out[name] = existing["id"]
            continue
        if sum(1 for p in all_personas() if p.get("auto")) >= MAX_AUTO:
            continue
        try:
            p = create(name, str(s.get("role") or ""), str(s.get("brief") or ""), created_by=created_by)
        except ValueError:
            continue
        out[name] = p["id"]
    return out


def template(key: str) -> Optional[dict[str, str]]:
    return next((t for t in TEMPLATES if t["key"] == key), None)


def ensure_reviewer(created_by: str) -> Optional[str]:
    """没有别人能验收时：建（或复用）内置「审查员」分身，返回 id。分身满了返回 None。"""
    t = template("reviewer") or {}
    try:
        return create(t["name"], t["role"], t["brief"], created_by=created_by)["id"]
    except ValueError:
        return None


# ── 落到哪个引擎 ──────────────────────────────────────────────────────────────

def pick_engine(p: dict[str, Any], ready: Iterable[str], primary: str) -> tuple[str, str]:
    """**纯函数**：分身该跑在哪家 + 一句说明（退回全局时说为什么）。``ready`` = 现在能用的智能体 id。"""
    ready = list(dict.fromkeys(ready))
    want = str(p.get("engine") or "")
    if want and want in ready:
        return want, ""
    # 全局智能体自己也用不了时退到第一家能用的（不然分身跟着一起「用不了」，只剩一家能用时最需要它）
    fallback = primary if primary in ready else (ready[0] if ready else primary)
    if want:
        return fallback, "指定的引擎现在用不了，先跟随全局智能体" if fallback == primary else "指定的引擎和全局智能体都用不了，先用能用的那家"
    return fallback, "" if fallback == primary else "全局智能体现在用不了，先用能用的那家"


def remember(pid: str, engine: str) -> None:
    _resolved[pid] = engine


def resolve(bot_id: str) -> tuple[str, Optional[dict[str, Any]]]:
    """bot id → (真正去调的智能体 id, 分身记录或 None)。不是分身原样返回。"""
    if not is_persona(bot_id):
        return bot_id, None
    p = get(bot_id)
    if p is None:
        return "", None
    engine = _resolved.get(bot_id) or str(p.get("engine") or "")
    if not engine:
        from app.services.agent_backends import registry
        try:
            engine = registry.current_id()
        except Exception:  # noqa: BLE001 —— 全局智能体没配好：调用方会按「用不了」处理
            engine = ""
    return engine, p


def system_for(p: dict[str, Any], system: str) -> str:
    """分身执行 / 写字时的系统提示：原来的 + 「你是谁、你负责什么」。"""
    me = f"你在这个工作单里的身份是「{p['name']}」" + (f"，负责：{p['role']}" if p.get("role") else "") + "。"
    return (system + "\n\n" if system else "") + me + (p.get("brief") or "")


def install_employees() -> dict[str, str]:
    """兼容旧版显式登记。内置身份落盘时沿用原 id，避免拆散已有会话。"""
    with _lock:
        items = all_personas()
        result = {}
        for key, desc in employees.STAFF.items():
            p = next((v for v in items if v.get("employee") == key), None)
            if not p:
                name, role, brief = validate(desc["name"], desc["role"], desc["brief"])
                p = next((v for v in items if _norm(v["name"]) == _norm(name)), None)
                if p:
                    if p.get("employee") or p.get("role") != role or p.get("brief") != brief:
                        raise ValueError(f"已有自建分身「{name}」。请先为它改名，已保留原设置")
                else:
                    p = {"id": PREFIX + "staff-" + key, "name": name, "role": role, "brief": brief,
                         "created_by": "you", "engine": "", "auto": False, "created_at": now()}
                    items.append(p)
                p["employee"] = key
            result[key] = p["id"]
        _save(items)
        return result
