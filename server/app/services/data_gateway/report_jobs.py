"""仅限当前领星账号管理员的原件管理与导入。"""
from __future__ import annotations

from datetime import date
import hashlib
import re

from app.core.errors import ServiceError
from . import member, report_file, routing, shop_reports, state
from .report_ledger import _db, _get, _listing_db, _new, _read, _records, _save, lease, verify_identity


def _access(revision="", *, write=False):
    cfg = member.permission(routing.LX) if write else member.history_permission()
    if cfg["node"] != state.BUILTIN or (revision and revision != cfg["rev"]):
        raise ServiceError(409, "领星网页账号已更改，请刷新后重试")
    shop_reports.check_history(cfg["rev"])
    verify_identity(cfg["rev"], allow_expired=not write)
    return cfg


def _item(job):
    public = {k: v for k, v in job.items() if not k.startswith("_")}
    status = job["status"]
    public["can_download"] = bool(job["sha256"] and _can_download(job))
    if job.get("_archived") and not job.get("_summary") and status != "imported":
        public["can_inspect"] = True
    manual = job["origin"] == "upload"
    public.update(generation=("手动上传" if manual else "已生成" if job["sha256"] else
                              "生成失败" if job.get("_remote_failed") else
                              "等待生成" if job.get("_submitted") or job["remote_id"] else "核对中"),
                  download=("已上传" if manual else "已保存" if job["sha256"] else "待下载"),
                  parse={"ready": "待确认", "imported": "已入库", "paused": "已暂停",
                         "failed": "失败"}.get(status, "待解析"))
    return public


def _confirmed(job):
    """权限待核时只显示已核对归属的入库记录，不投影未解析原件或上传预览。"""
    if not (job["status"] == "imported" and job["shops"] and job["sha256"] and
            all(isinstance(s, str) and s.strip() for s in job["shops"])):
        return False
    if job["origin"] == "upload":
        result = job.get("result") or {}
        return result.get("sha256") == job["sha256"] and result.get("shops") == job["shops"]
    return job.get("_archived") is True or job.get("_checked") is True


def listing(offset=0, limit=50, kind="", status="", q="", start="", end=""):
    cfg = _access()
    rev = cfg["rev"]
    reason = member.history_reason(cfg)
    review = reason == "review"
    items, total = [], 0
    with _listing_db() as db:
        sizes = dict(db.execute("SELECT sha,length(data) FROM originals WHERE rev=?", (rev,))) if db else {}
        confirmed = set()
        for job in _records(db, rev) if db else ():
            if review:
                if not _confirmed(job) or sizes.get(job["sha256"]) != job["bytes"]:
                    continue
                confirmed.add(job["sha256"])
            if (kind and job["kind"] != kind or status and job["status"] != status
                    or start and job["end"] < start or end and (not job["start"] or job["start"] > end)):
                continue
            if q and not any(q.casefold() in s.casefold() for s in
                             [job["filename"], job["id"], job["remote_id"], *job["shops"]]):
                continue
            if offset <= total < offset + limit:
                item = _item(job)
                if review:
                    item.pop("preview", None)
                    item.pop("result", None)
                    item.update(can_download=False, can_inspect=False)
                items.append(item)
            total += 1
        storage = sum(sizes[k] for k in confirmed) if review else sum(sizes.values())
    live = _access(rev)
    if (live["changed"], live["enabled"], member.history_reason(live)) != (cfg["changed"], cfg["enabled"], reason):
        raise ServiceError(409, "领星网页授权已变化，请刷新后核对报表")
    return {"items": items, "total": total, "revision": rev, "storage_bytes": storage,
                "enabled": cfg["enabled"], "grant_state": "active" if cfg["enabled"] else reason}


def _can_download(job):
    return (job["origin"] == "upload" or job.get("_archived") or job.get("_checked")
            or (job["origin"] == "export" and job.get("_export_verified")))


def original(ident):
    grant = _access()
    if member.history_reason(grant) == "review":
        raise ServiceError(403, "仅可查看本机已入库的历史记录")
    rev = grant["rev"]
    job = _get(rev, ident)
    if not _can_download(job):
        raise ServiceError(403, "待核对下载中心原件归属，暂不可下载")
    data = _read(rev, job)
    live = _access(rev)
    if live["changed"] != grant["changed"] or member.history_reason(live) == "review":
        raise ServiceError(409, "领星网页授权已变化，请刷新后核对原件")
    return data, job["filename"]


def _validate(kind, currency, start, end):
    if not re.fullmatch("[a-z0-9_]{0,48}", kind) or not re.fullmatch("(?:[A-Z]{3})?", currency):
        raise ServiceError(422, "请核对报表类型和币种")
    try:
        if any(x and date.fromisoformat(x).isoformat() != x for x in (start, end)) or start and end and start > end:
            raise ValueError
    except ValueError:
        raise ServiceError(422, "请核对报表日期") from None


def upload(actor, revision, file, *, kind="", currency="", start="", end=""):
    rev = _access(revision, write=True)["rev"]
    _validate(kind, currency, start, end)
    filename = re.split(r"[/\\]", file.filename or "")[-1]
    filename = re.sub(r"[\x00-\x1f\x7f]", "", filename)[-180:]
    if not re.search(r"\.(csv|xlsx)$", filename, re.I):
        raise ServiceError(422, "请选择 CSV 或 XLSX 文件")
    data = file.file.read(report_file.MAX_BYTES + 1)
    if not data or len(data) > report_file.MAX_BYTES:
        raise ServiceError(413, "原件为空或超过 8 MiB")
    digest = hashlib.sha256(data).hexdigest()
    with lease(rev) as owner:
        with _db() as db:
            job = next((j for j in _records(db, rev) if j["sha256"] == digest and j["origin"] == "upload"), None)
        if not job:
            job = _new(kind, start, end, currency, "upload")
            _save(rev, owner, job, data, filename=filename, status="downloaded")
        return _manual(rev, owner, job, actor, "inspect", "", kind, currency, start, end)


def _manual(rev, owner, job, actor, action, proof, kind, currency, start, end):
    from . import report_import
    _access(rev, write=True)
    if job["status"] == "imported":
        return _item(job)
    if action == "commit":
        if not proof or proof != job.get("preview", {}).get("proof"):
            raise ServiceError(409, "请先核对当前报表的预览")
        kind, currency, start, end = job["_input"]
    else:
        kind, currency, start, end = [value if value is not None else job[key] for value, key in
                                      zip((kind, currency, start, end), ("kind", "currency", "start", "end"))]
    _validate(kind, currency, start, end)
    args = {"revision": rev, "actor": actor, "currency": currency, "start": start, "end": end}
    data = _read(rev, job)
    _save(rev, owner, job, receipt=action + ".begin", attempts=job["attempts"] + 1,
          _input=[kind, currency, start, end])
    try:
        if action == "commit":
            result = report_import.commit(data, job["filename"], kind, **args, proof=proof)
            stage = "imported"
        else:
            result = report_import.inspect(data, job["filename"], kind, **args)
            stage = "ready"
        _save(rev, owner, job, receipt=action, status=stage, detail="", imported=result["imported"],
              **{k: result[k] for k in ("kind", "currency", "start", "end", "shops")},
              **{"preview" if stage == "ready" else "result": result})
    except ServiceError as exc:
        _save(rev, owner, job, receipt=action, status="failed", detail=exc.detail[:300], preview={})
        if exc.status_code in (401, 403):
            raise
    except Exception:
        _save(rev, owner, job, receipt=action, status="failed", detail="处理失败，已保存原件，请核对报表后重试", preview={})
        raise
    _access(rev, write=True)
    return _item(job)


async def command(ident, actor, revision, action, proof="", kind=None, currency=None, start=None, end=None):
    from . import performance
    rev = _access(revision, write=True)["rev"]
    job = _get(rev, ident)
    if job["origin"] == "upload" or (job.get("_archived") and not job.get("_summary")):
        with lease(rev) as owner:
            return _manual(rev, owner, _get(rev, ident), actor, action, proof, kind, currency, start, end)
    if action != "retry" or job["status"] == "imported":
        raise ServiceError(409, "请在未完成的下载中心任务上重试")
    await performance.sync(rev, (job["start"], job["end"]), lambda *_: None, resume=ident)
    _access(rev)
    return _item(_get(rev, ident))


def register_archive(revision, data, filename, *, start, end, currency, sha256, remote_id="",
                     imported=0, shops=(), detail="", evidence=None):
    """仅供经身份核验的离线迁移使用。关联已核实的历史回执，绝不重放入库。"""
    _validate("performance", currency, start, end)
    if (not re.fullmatch("[0-9a-f]{16}", revision) or not data or len(data) > report_file.MAX_BYTES
            or hashlib.sha256(data).hexdigest() != sha256 or not start or not end
            or not re.fullmatch(r"[^/\\\x00-\x1f]{1,175}\.xlsx", filename, re.I)
            or (remote_id and not re.fullmatch("[0-9]{10,24}", str(remote_id)))
            or type(imported) is not int or imported < 0):
        raise ServiceError(409, "历史报表登记信息不完整或原件摘要不符")
    with lease(revision) as owner:
        with _db() as db:
            found = next((j for j in _records(db, revision) if j["sha256"] == sha256 and j.get("_archived")), None)
        if found:
            if (found["start"], found["end"], found["currency"]) != (start, end, currency):
                raise ServiceError(409, "同一原件的登记范围不一致")
            _read(revision, found)
            return _item(found)
        job = _new("performance", start, end, currency, "center")
        if evidence:
            job.update(_total=evidence["total"], _sums=evidence["sums"], _summary=evidence["summary"],
                       _export_verified=evidence.get("export_verified") is True)
        _save(revision, owner, job, data, filename=filename, _archived=True, remote_id=str(remote_id),
              imported=imported, shops=sorted(set(shops)), detail=detail[:300], attempts=1,
              status="imported" if imported else "failed")
        return _item(job)
