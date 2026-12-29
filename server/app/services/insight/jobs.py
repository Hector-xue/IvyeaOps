"""分析报告的后台任务：市场调研、打法推荐、深度分析五个工具共用。

- 每个任务一个目录 ``<用户数据目录>/insight/<job_id>/``：meta.json（状态、逐步进度、扣点）、
  result.json（文档结构 + 事实包 + AI 解读）、report.md。进程重启后从盘上读，进度不丢；
  切走页面也不丢（老的市场调研靠前端在完成时保存，中途离开整份报告就没了）。
- 同时最多跑 2 个。取消 = 取消协程，已经发出去的那次调用照常扣点，之后的不再发。
- 每种报告（kind）在 ``register`` 里登记：标题、步骤、预计扣点、跑法。跑法拿到 ctx，
  自己逐步取数、计算，返回 {"doc", "facts", "ai", "warnings"}；这里负责落盘和状态。
"""
from __future__ import annotations

import asyncio
import errno
import os
import json
import logging
import shutil
import tempfile
import uuid
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("ivyea.services.insight.jobs")

MAX_CONCURRENT = 2
HISTORY_MAX = 120


@dataclass
class Kind:
    key: str
    label: str                                   # 「市场调研 · 关键词」
    group: str                                   # market / playbook / deep
    steps: Sequence[tuple]                       # [(key, 标题), …]
    run: Callable[["Ctx", Dict[str, Any]], Awaitable[Dict[str, Any]]]
    estimate: Callable[[Dict[str, Any]], int]    # 预计扣点
    title: Callable[[Dict[str, Any]], str]       # 任务标题（历史列表里显示）
    validate: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None   # 清洗参数，非法抛 ValueError
    extra: Dict[str, Any] = field(default_factory=dict)
    # 数据源配好没有：(能跑, 不能跑时给用户的下一步)。不给 = 要 Sorftime（大多数报告只用它）。
    # 主数据源可选的报告（关键词策略）按自己选的数据源判，别被「没填 Sorftime Key」一刀切拦住。
    ready: Optional[Callable[[Dict[str, Any]], Tuple[bool, str]]] = None
    # 主数据源可选的报告：能跑它的数据源（keyword_sources 里的 id，第一个是默认）。引擎统一收 params["source"]、
    # 校验、按所选的那家判「配好没有」；报告自己从 params["source"] 取。不给 = 只能用 Sorftime。
    sources: Sequence[str] = ()
    # 只能用 Sorftime 时，为什么（页面上把别的源灰掉时写这句）
    source_note: str = ""
    # 能用几家、但某一家不行时，那一家为什么不行（{数据源 id: 原因}）；没写的退回 source_note
    source_notes: Dict[str, str] = field(default_factory=dict)


def clean_params(kind: Kind, raw: Dict[str, Any]) -> Dict[str, Any]:
    """所有报告共用的两样（谁来写解读 agent、主数据源 source）由引擎收；其余交给报告自己的 validate。
    各报告的 validate 会丢掉不认识的键，所以先取出来、清洗完再放回去。非法抛 ValueError。"""
    raw = dict(raw or {})
    agent = clean_agent(raw.get("agent"))
    source = source_of(kind, raw)
    params = kind.validate(dict(raw)) if kind.validate else dict(raw)
    return {**params, "agent": agent, **({"source": source} if source else {})}


def source_options(kind: Kind) -> List[Dict[str, Any]]:
    """页面上「数据源」的选项：这份报告能用的照实判配好没有；不能用的也列出来、灰掉、写明为什么。"""
    from app.services.insight import keyword_sources
    usable = list(kind.sources) or ["sorftime"]
    out = []
    for s in keyword_sources.SOURCES.values():
        if s.id in usable:
            ok, why = s.ready()
            out.append({"id": s.id, "label": s.label, "unit": s.unit, "ready": ok, "note": why})
        else:
            out.append({"id": s.id, "label": s.label, "unit": s.unit, "ready": False,
                        "note": kind.source_notes.get(s.id) or f"这项分析{kind.source_note or '只能用 Sorftime'}"})
    return out


def source_of(kind: Kind, params: Dict[str, Any]) -> str:
    """这份报告用哪家数据源：没选 = 默认那家；选了它不支持的直接拒（不悄悄换）。"""
    if not kind.sources:
        if str(params.get("source") or "").startswith("web:") and kind.key != "keyword_strategy":
            raise ValueError(f"「{kind.label}」尚未接入所选网页来源，未调用其他接口")
        return ""
    pick = str(params.get("source") or "").strip() or kind.sources[0]
    if pick not in kind.sources:
        raise ValueError(f"「{kind.label}」不能用数据源「{pick}」")
    return pick


def ready_for(kind: Kind, params: Dict[str, Any]) -> Tuple[bool, str]:
    if kind.ready is not None:
        return kind.ready(params)
    if kind.sources:
        from app.services.insight import keyword_sources
        return keyword_sources.get(source_of(kind, params)).ready()
    from app.services.insight import fetch
    return (True, "") if fetch.configured() else (False, "这份报告需要 Sorftime 数据：到 系统配置 → 市场数据 填 Sorftime Key")


KINDS: Dict[str, Kind] = {}
_tasks: Dict[Path, asyncio.Task] = {}
# 按事件循环各一个：3.9 的 Semaphore 建的时候就绑定当前循环，跨循环复用会报 attached to a different loop
_sems: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def register(kind: Kind) -> Kind:
    KINDS[kind.key] = kind
    return kind


def _semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _sems.get(loop)
    if sem is None:
        sem = _sems[loop] = asyncio.Semaphore(MAX_CONCURRENT)
    return sem


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def root_dir() -> Path:
    from app.core.security import user_data_dir
    path = Path(user_data_dir()) / "insight"
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError("请核对报告目录归属")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_json(path: Path, data: Any) -> None:
    # 只有 create 可以创建目录。删除后的迟到进度或取消回调不能重建任务。
    _publish(path, json.dumps(data, ensure_ascii=False, indent=1, default=str))


def _publish(path: Path, content: str) -> None:
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError("请核对报告文件归属")
    fd, name = tempfile.mkstemp(dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(content)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        if path.name == "meta.json":
            if not isinstance(value, dict):
                raise ValueError
            steps = value.get("steps", [])
            if not isinstance(steps, list) or not all(isinstance(step, dict) for step in steps):
                raise ValueError
        return value
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        logger.warning("报告文件无法核验，已保留原件 (%s)", type(exc).__name__)
        return None


def clean_agent(value: Any) -> str:
    """"" = 跟随「系统配置 → 智能体」里的全局智能体；给了就必须是认识的那几家，不认识的直接拒（不悄悄换成别家）。"""
    agent = str(value or "").strip()
    if not agent:
        return ""
    from app.services.agent_backends import registry
    if registry.normalize(agent) not in registry.ids():
        raise ValueError(f"不认识的智能体：{agent}")
    return registry.normalize(agent)


def valid_id(job_id: str) -> bool:
    return bool(job_id) and len(job_id) <= 40 and job_id.isalnum()


# ── 对外接口 ─────────────────────────────────────────────────────────────────

def _lease(jd: Path):
    # 独立于任务目录，Windows 持锁时也允许取消后删除目录。先加锁，再发布 queued。
    lock = (jd.parent / ("." + jd.name + ".lock")).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise
    return lock


def _release(lock) -> None:
    lock.close()
    try:
        Path(lock.name).unlink(missing_ok=True)
    except OSError:
        logger.warning("任务锁已释放，但清理空文件失败")


def create(kind_key: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """建任务并立刻在后台开跑。kind 不认识 / 参数非法抛 ValueError。"""
    kind = KINDS.get(kind_key)
    if not kind:
        raise ValueError(f"不认识的报告类型：{kind_key}")
    # 「谁来写解读」对所有报告都一样：引擎统一收、统一校验，跑的时候经 ai.job_agent 下发到每一次 AI 调用。
    # 各报告的 validate 只管自己的参数（它们会丢掉不认识的键），所以这里先取出来、清洗完再放回去。
    params = clean_params(kind, params)
    base = root_dir()
    job_id = uuid.uuid4().hex[:12]
    meta = {
        "id": job_id, "kind": kind.key, "kind_label": kind.label, "group": kind.group,
        "status": "queued", "created_at": _now(), "started_at": None, "finished_at": None, "error": None,
        "title": kind.title(params), "params": params,
        "steps": [{"key": k, "title": t, "status": "pending", "note": ""} for k, t in kind.steps],
        "estimate": kind.estimate(params), "spent": 0, "verdict": None,
        "unit": _unit(params),         # 花费的单位跟着所选数据源（点 / 次额度 / 积分），列表上照这个写
    }
    jd = base / job_id
    if jd in _tasks:
        raise ValueError("报告编号冲突，请重试")
    try:
        jd.mkdir()
    except FileExistsError as exc:
        raise ValueError("报告编号冲突，请重试") from exc
    lease = _lease(jd)
    try:
        _write_json(jd / "meta.json", meta)
        _prune(base)
        task = asyncio.create_task(_run(jd, meta, kind))
    except BaseException:
        _release(lease)
        raise

    def finished(done):
        _tasks.pop(jd, None)
        try:
            # 在第一次协程执行之前取消，不会进入 _run 的异常处理。
            if done.cancelled() and meta.get("status") == "queued" and jd.is_dir():
                meta.update(status="cancelled", finished_at=_now(), error="已取消")
                _mark_rest(meta)
                _write_json(jd / "meta.json", meta)
        finally:
            _release(lease)

    _tasks[jd] = task
    task.add_done_callback(finished)
    return meta


def _unit(params: Dict[str, Any]) -> str:
    from app.services.insight import keyword_sources
    src = keyword_sources.SOURCES.get(str(params.get("source") or keyword_sources.DEFAULT))
    return src.unit if src else "点"


async def wait(job_id: str) -> Optional[Dict[str, Any]]:
    """等一个任务跑完（给智能体桥接用：同步拿报告）。"""
    task = _tasks.get(root_dir() / job_id) if valid_id(job_id) else None
    if task:
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            pass
    return get(job_id)


def list_jobs(kinds: Optional[Sequence[str]] = None, group: Optional[str] = None,
              limit: int = HISTORY_MAX) -> List[Dict[str, Any]]:
    base = root_dir()
    out = []
    for entry in base.iterdir():
        if not entry.is_dir():
            continue
        meta = _read_json(entry / "meta.json")
        if not meta:
            continue
        if kinds and meta.get("kind") not in kinds:
            continue
        if group and meta.get("group") != group:
            continue
        out.append(meta)
    out.sort(key=lambda m: m.get("created_at") or "", reverse=True)
    return out[:limit]


def get(job_id: str) -> Optional[Dict[str, Any]]:
    if not valid_id(job_id):
        return None
    jd = root_dir() / job_id
    meta = _read_json(jd / "meta.json")
    if not meta:
        return None
    if meta.get("status") != "done":
        return {**meta, "result": None, "report_md": ""}
    result = _read_json(jd / "result.json")
    report = ""
    try:
        page = jd / "report.md"
        if not page.is_symlink():
            report = page.read_text(encoding="utf-8")
    except OSError:
        pass
    return {**meta, "result": result, "report_md": report}


def cancel(job_id: str) -> bool:
    task = _tasks.get(root_dir() / job_id) if valid_id(job_id) else None
    if task and not task.done():
        task.cancel()
        return True
    return False


def delete(job_id: str) -> bool:
    if not valid_id(job_id):
        return False
    cancel(job_id)
    jd = root_dir() / job_id
    if jd.is_symlink() or not jd.is_dir():
        return False
    shutil.rmtree(jd)
    return True


def _prune(base: Path) -> None:
    metas = []
    for entry in base.iterdir():
        meta = _read_json(entry / "meta.json") if entry.is_dir() else None
        if meta:
            metas.append((meta.get("created_at") or "", entry, meta.get("status")))
    metas.sort(reverse=True)
    for _, entry, status in metas[HISTORY_MAX:]:
        if status not in ("queued", "running"):
            shutil.rmtree(entry, ignore_errors=True)


def sweep_interrupted() -> int:
    """启动时仅处理失去执行进程的报告。其他实例持有锁的任务仍可继续。"""
    from app.core.config import settings
    data_dir = Path(settings.data_dir)
    roots = [data_dir / "insight"]
    users_dir = data_dir / "users"
    if not users_dir.is_symlink() and users_dir.is_dir():
        roots += [p / "insight" for p in users_dir.iterdir() if not p.is_symlink() and p.is_dir()]
    count = 0
    for base in roots:
        if base.is_symlink() or not base.is_dir():
            continue
        for entry in base.iterdir():
            meta = _read_json(entry / "meta.json") if entry.is_dir() else None
            if meta and meta.get("status") in ("queued", "running"):
                try:
                    lock = _lease(entry)
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN):
                        raise
                    continue
                try:
                    # 竞争锁期间可能已正常完成或被用户删除，必须重新读取。
                    latest = _read_json(entry / "meta.json")
                    if not latest or latest.get("status") not in ("queued", "running"):
                        continue
                    latest.update(status="failed", error="服务重启，任务中断了，重新发起即可", finished_at=_now())
                    for step in latest.get("steps") or []:
                        if step.get("status") in ("pending", "running"):
                            step["status"] = "skipped"
                    _write_json(entry / "meta.json", latest)
                    count += 1
                finally:
                    _release(lock)
    return count


# ── 跑任务 ───────────────────────────────────────────────────────────────────

def _check_access(kind: Kind) -> None:
    from app.core import security, users
    session = security.current_session.get()
    actor = security.current_user.get()
    if KINDS.get(kind.key) is not kind:
        raise PermissionError("报告类型已变更，请重新发起")
    if session:
        fresh = security.session_principal(session)
        if not fresh or not actor or fresh["id"] != actor.get("id") or fresh["role"] != actor.get("role"):
            raise PermissionError("会话已失效，请重新登录")
    elif actor and actor.get("role") != "admin" and actor.get("id") is not None:
        # 非浏览器桥接任务没有 Cookie，仍须验证注册用户的当前权限。
        fresh = users.get_by_id(int(actor["id"]))
        if not fresh or fresh.get("status") != "active" or fresh.get("email") != actor.get("email"):
            raise PermissionError("账号已变更，请重新登录")
    else:
        return
    module = kind.extra.get("module")
    if module and fresh.get("role") != "admin" and module not in (fresh.get("permissions") or []):
        raise PermissionError("报告权限已变更，请确认授权")


class Ctx:
    """跑法拿到的上下文：报步骤进度、记扣点。"""

    kind: Optional[Kind] = None

    def __init__(self, jd: Path, meta: Dict[str, Any], kind: Optional[Kind] = None) -> None:
        self.jd, self.meta, self.kind = jd, meta, kind
        self.warnings: List[str] = []

    def step(self, key: str, status: str, note: str = "") -> None:
        if status == "running" and self.kind is not None:
            _check_access(self.kind)
        for s in self.meta["steps"]:
            if s["key"] == key:
                s["status"], s["note"] = status, note[:300]
        _write_json(self.jd / "meta.json", self.meta)

    def spent(self, points: int) -> None:
        self.meta["spent"] = int(points)
        _write_json(self.jd / "meta.json", self.meta)

    def warn(self, text: str) -> None:
        if text and text not in self.warnings:
            self.warnings.append(text[:300])


def _mark_rest(meta: Dict[str, Any], status: str = "skipped") -> None:
    for s in meta["steps"]:
        if s["status"] in ("pending", "running"):
            s["status"] = status


async def _run(jd: Path, meta: Dict[str, Any], kind: Kind) -> None:
    ctx = Ctx(jd, meta, kind)
    try:
        async with _semaphore():
            _check_access(kind)
            meta.update(status="running", started_at=_now())
            _write_json(jd / "meta.json", meta)
            from app.services.insight import ai as aimod
            aimod.job_agent.set(str(meta["params"].get("agent") or ""))   # 只作用于这个任务自己的协程
            result = await kind.run(ctx, meta["params"])
            from app.services.insight import doc as docmod
            result.setdefault("warnings", ctx.warnings)
            result["generated_at"] = _now()
            declaration = next((s for s in result["doc"].get("sections", []) if s.get("key") == "decl"), None)
            if declaration:
                calls = result.get("calls") or []
                missed = sum(not c.get("ok") for c in calls)
                incomplete = sum(int(c.get("rows") or 0) < int(c.get("total") or 0)
                                 for c in calls if "rows" in c and str(c.get("total", "")).isdigit())
                basis = f"报告生成于 {result['generated_at']}。"
                if calls:
                    basis += f"共 {len(calls)} 项读取，失败 {missed} 项，已知只取部分行 {incomplete} 项。"
                if missed or incomplete:
                    basis += "仅依据已取得数据，缺项请复核。"
                declaration["blocks"].insert(0, docmod.note(basis))
            report = docmod.to_markdown(result["doc"])
            _check_access(kind)
            _write_json(jd / "result.json", result)
            _publish(jd / "report.md", report)
            # 两个文件逐个落盘，只有授权再次核实且 done 已提交才允许读取。
            _check_access(kind)
            verdict = (result.get("doc") or {}).get("verdict")
            # 以报告自己算的实扣为准（过程中靠 on_spent 回调更新，回调漏了也不会显示 0）
            spent = result.get("spent")
            meta.update(status="done", finished_at=_now(), verdict=verdict,
                        spent=int(spent) if spent is not None else meta.get("spent", 0))
            _mark_rest(meta)
            _write_json(jd / "meta.json", meta)
    except asyncio.CancelledError:
        if not jd.is_dir():
            raise
        meta.update(status="cancelled", finished_at=_now(), error="已取消")
        _mark_rest(meta)
        _write_json(jd / "meta.json", meta)
        raise
    except Exception as exc:  # noqa: BLE001 — 任务边界：任何异常都落成「失败 + 原因」，不能卡在 running
        if not jd.is_dir():
            return
        logger.exception("报告任务失败 %s %s", meta.get("kind"), meta.get("id"))
        meta.update(status="failed", finished_at=_now(), error=str(exc)[:500] or type(exc).__name__)
        _mark_rest(meta)
        _write_json(jd / "meta.json", meta)
