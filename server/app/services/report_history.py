"""打法、市场和分析报告的写入协议。每种报告仍使用自己的用户库和原表。"""
from __future__ import annotations

import uuid

from app.core import history_heads
from app.core.history_storage import (
    HistoryUnavailable as HistoryUnavailable,
    change,
    fingerprint,
    connection,
    enable_wal as enable_wal,
    protect_existing as protect_existing,
    initialize_managed as initialize_managed,
    transaction,
    verify_row,
)
from app.services.report_sources import normalize_data_source

_ORDER = "ts DESC, rowid DESC"


class HistoryConflict(Exception):
    """已删除、过期或冲突的写入不可当成新建。"""


def read(connect, table, limit, *, mention=None):
    with connection(connect) as db:
        db.execute("BEGIN")
        try:
            history_heads.check(db)
        except HistoryUnavailable:
            # 独立控制头先提交，读快照可能跨过两库的提交间隙。
            # 仅异常时与同库写入串行重验一次，真实回退仍拒绝读取。
            db.rollback()
            db.execute("BEGIN IMMEDIATE")
            history_heads.check(db)
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if db.execute("PRAGMA user_version").fetchone()[0] and "history_receipts" not in names:
            raise HistoryUnavailable("历史回执表缺失")
        rows = []
        where, params = ("", (limit,)) if mention is None else (" WHERE upper(query) LIKE ?", (f"%{mention}%", limit))
        for item in db.execute(f"SELECT * FROM {table}{where} ORDER BY {_ORDER} LIMIT ?", params):
            row = dict(item)
            receipt = None
            if "history_receipts" in names:
                receipt = db.execute("SELECT version,previous FROM history_receipts WHERE id=?", (row["id"],)).fetchone()
            verify_row(db, row, receipt, chain="history_edits" in names)
            row["version"] = receipt[0] if receipt else fingerprint(row)
            rows.append(row)
        return rows


def remember_old(db, row):
    """老版本没有回执。只在编辑或移除旧行时登记，不重写任何历史 ID。"""
    key = row["id"]
    legacy = fingerprint({k: v for k, v in row.items() if k != "id"}) if key == str(row["ts"]) else None
    change(db, "INSERT INTO history_receipts VALUES(?,?,NULL)", (key, fingerprint(row)))
    if legacy:
        change(db, "INSERT INTO history_legacy_keys VALUES(?,?)", (legacy, key))


def remove(db, table, key):
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
    if row:
        receipt = db.execute("SELECT version,previous FROM history_receipts WHERE id=?", (key,)).fetchone()
        verify_row(db, dict(row), receipt)
        if not receipt:
            remember_old(db, dict(row))
        change(db, f"DELETE FROM {table} WHERE id=?", (key,))


def delete(connect, table, key=None, expected=None):
    with transaction(connect, table) as db:
        keys = [key] if key is not None else [r[0] for r in db.execute(f"SELECT id FROM {table} ORDER BY {_ORDER}")]
        if expected is not None:
            # Compare the entire visible snapshot before deleting anything. Old scripts
            # can only target a specific, never-edited creation by immutable ID.
            versions = []
            for k in keys:
                item = db.execute(f"SELECT * FROM {table} WHERE id=?", (k,)).fetchone()
                if item is None:
                    continue
                meta = db.execute("SELECT version,previous FROM history_receipts WHERE id=?", (k,)).fetchone()
                if not expected and meta and meta[1] is not None:
                    raise HistoryConflict("记录已修改，请重新打开历史核对")
                versions.append(meta[0] if meta else fingerprint(dict(item)))
            if (expected or key is None) and expected != (",".join(versions) or "-"):
                raise HistoryConflict("历史列表已变更，请刷新核对后再删除")
        for k in keys:
            remove(db, table, k)
    return {"ok": True}


def store(connect, table, limit, *, id, expected_version=None, **fields):
    """表名及列名仅来自三处服务的固定参数。成功回执只在事务提交后返回。"""
    editing = expected_version is not None
    if editing and not (id and expected_version):
        raise HistoryConflict("编辑需要记录 ID 和原版本")
    with transaction(connect, table) as db:
        if table != "deep_history" and not editing:
            fields["data_source"] = normalize_data_source(fields["data_source"])
        legacy = None
        if table != "deep_history" and not editing and (not id or id == str(fields["ts"])):
            # 旧客户端只给时间，整份相同请求才是重试。独立同文新建请传独立随机键。
            legacy = fingerprint(fields)
            hit = db.execute("SELECT id FROM history_legacy_keys WHERE request=?", (legacy,)).fetchone()
            old_id = str(fields["ts"])
            old = db.execute(f"SELECT * FROM {table} WHERE id=?", (old_id,)).fetchone()
            if hit:
                id = hit[0]
            elif old and dict(old) == dict(fields, id=old_id):
                id = old_id
                if db.execute("SELECT 1 FROM history_receipts WHERE id=?", (id,)).fetchone():
                    change(db, "INSERT INTO history_legacy_keys VALUES(?,?)", (legacy, id))
                else:
                    remember_old(db, dict(old))
            else:
                id = uuid.uuid4().hex

        meta = db.execute("SELECT version,previous FROM history_receipts WHERE id=?", (id,)).fetchone()
        item = db.execute(f"SELECT * FROM {table} WHERE id=?", (id,)).fetchone()
        if item:
            row = dict(item)
            verify_row(db, row, meta)
            current = meta["version"] if meta else fingerprint(row)
            if editing and table != "deep_history" and fields["data_source"] != row["data_source"]:
                fields["data_source"] = normalize_data_source(fields["data_source"])
            same = row == dict(fields, id=id)
            if same and (not editing or expected_version == current or (meta and meta["previous"] == expected_version)):
                return {"id": id, "version": current, "status": "replayed"}
            if not editing or expected_version != current:
                raise HistoryConflict("记录已变更或 ID 冲突，请重新打开历史核对")
            if fields["ts"] != row["ts"]:
                raise HistoryConflict("编辑不能更改创建时间")
            if not meta:
                remember_old(db, row)
            version = uuid.uuid4().hex
            assignments = ",".join(f"{col}=?" for col in fields)
            change(db, f"UPDATE {table} SET {assignments} WHERE id=?", (*fields.values(), id))
            change(db, "UPDATE history_receipts SET version=?, previous=? WHERE id=?", (version, current, id))
            saved = db.execute(f"SELECT * FROM {table} WHERE id=?", (id,)).fetchone()
            if not saved or any(saved[k] != v for k, v in fields.items()):
                raise HistoryUnavailable("历史编辑回读不符")
            change(db, "INSERT INTO history_edits(id,version,previous,digest) VALUES(?,?,?,?)",
                   (id, version, current, fingerprint(dict(saved))))
            status = "updated"
        else:
            if meta or editing:
                raise HistoryConflict("该记录已删除、已淘汰或不存在")
            columns = ",".join(fields)
            slots = ",".join("?" for _ in fields)
            change(db, f"INSERT INTO {table}(id,{columns}) VALUES(?,{slots})", (id, *fields.values()))
            saved = db.execute(f"SELECT * FROM {table} WHERE id=?", (id,)).fetchone()
            if not saved or any(saved[k] != v for k, v in fields.items()):
                raise HistoryUnavailable("历史新建回读不符")
            version = fingerprint(dict(saved))
            change(db, "INSERT INTO history_receipts VALUES(?,?,NULL)", (id, version))
            if legacy:
                change(db, "INSERT INTO history_legacy_keys VALUES(?,?)", (legacy, id))
            expired = db.execute(f"SELECT id FROM {table} ORDER BY {_ORDER} LIMIT -1 OFFSET ?", (limit,)).fetchall()
            for old in expired:
                if old[0] == id:
                    raise HistoryConflict("报告时间早于保留范围，未保存")
                remove(db, table, old[0])
            status = "created"
    return {"id": id, "version": version, "status": status}
