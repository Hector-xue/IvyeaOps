"""Local single-server admission. Old executables require OS isolation too."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat
import threading

from app.core import risk_audit
from app.core.generation import MARK as _MARK, fingerprint, managed_generation
from app.core.generation import _custody_ticket as _custody_ticket  # 离线冷升级核查脚本沿用此入口。
from app.core.history_heads import anchor as _anchor
from app.core.history_storage import _TABLES, HistoryUnavailable, verify_store

_HELD = ExitStack()
_RESERVED = None
_ACTIVE = threading.Lock()


def _check(root):
    if root.is_symlink():
        raise RuntimeError("请使用独立数据目录")
    if os.path.lexists(root / ".restore-quarantine"):
        raise RuntimeError("备份恢复副本仅供离线核对。请先复核归属、任务和外部授权，禁止直接启动。")
    if os.path.lexists(root / ".upgrade-incomplete"):
        raise RuntimeError("隔离升级未完成，保留副本，禁止启动")


def _windows_identity():
    """Read this process's user SID without launching a child in the server."""
    import ctypes as ct
    from ctypes import wintypes as wt

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    security = ct.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    kernel.CloseHandle.restype = wt.BOOL
    kernel.LocalFree.argtypes = [ct.c_void_p]
    kernel.LocalFree.restype = ct.c_void_p
    security.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE)]
    security.OpenProcessToken.restype = wt.BOOL
    security.GetTokenInformation.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD)]
    security.GetTokenInformation.restype = wt.BOOL
    security.ConvertSidToStringSidW.argtypes = [ct.c_void_p, ct.POINTER(wt.LPWSTR)]
    security.ConvertSidToStringSidW.restype = wt.BOOL

    token = wt.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ct.byref(token)):  # TOKEN_QUERY
        raise ct.WinError(ct.get_last_error())
    try:
        size = wt.DWORD()
        # TokenUser is a SID_AND_ATTRIBUTES. Its first member is the user SID pointer.
        if security.GetTokenInformation(token, 1, None, 0, ct.byref(size)) or ct.get_last_error() != 122:
            raise RuntimeError("无法核实 Windows 运行身份")
        data = ct.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, 1, data, len(data), ct.byref(size)):
            raise ct.WinError(ct.get_last_error())
        sid = ct.c_void_p.from_buffer(data)
        text = wt.LPWSTR()
        if not security.ConvertSidToStringSidW(sid, ct.byref(text)):
            raise ct.WinError(ct.get_last_error())
        try:
            return text.value
        finally:
            kernel.LocalFree(text)
    finally:
        kernel.CloseHandle(token)


def _binding(root):
    info = root.stat()
    if not info.st_ino:
        raise RuntimeError("无法核实数据目录身份")
    if os.name == "nt":
        identity = _windows_identity()
        if not identity.startswith("S-1-"):
            raise RuntimeError("无法核实 Windows 运行身份")
    else:
        identity = os.geteuid()
        if info.st_uid != identity:
            raise RuntimeError("数据目录归属不符")
    return f"fresh-v3 {identity} {info.st_dev} {info.st_ino} "


def _create(path, value):
    with path.open("x", encoding="ascii") as out:
        out.write(value)
        out.flush()
        os.fsync(out.fileno())
    if os.name != "nt":
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _consume(ticket):
    # Only the dedicated service group can append. The account cannot replace
    # the ticket or change the independent register. Trust the current binary.
    import fcntl
    fd = os.open(ticket, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid or st.st_gid != os.getegid() or st.st_nlink != 1
                or stat.S_IMODE(st.st_mode) != 0o620 or st.st_size or os.write(fd, b"1") != 1):
            raise RuntimeError("独立保管凭证已消费或权限异常")
        os.fsync(fd)
    finally:
        os.close(fd)


def _validate(root, mark, *, admit=False):
    register = root.parent / ".ivyea-current"
    if not os.path.lexists(register):
        if os.environ.get("IVYEA_OPS_CUSTODY_DIR"):
            raise RuntimeError("受管安装缺少数据代次记录")
        anchor = _anchor(root)
        if (not mark.startswith(_binding(root)) or anchor.is_symlink() or not anchor.is_file()
                or anchor.stat().st_nlink != 1 or anchor.read_text(encoding="ascii") != mark):
            raise RuntimeError("安装身份或数据代次不符，请保留原件并隔离升级")
        return
    r, ticket = managed_generation(root, mark)
    if admit:
        used = root / (".ivyea-admitted-" + r["ticket"])
        if os.path.lexists(used):
            raise RuntimeError("此恢复点已经启动过，请先停写并封存最新状态")
        if fingerprint(root) != r["fingerprint"]:
            raise RuntimeError("与保管人封存的最新恢复点不符")
        _consume(ticket)
        _create(used, "")


_FINISHED_TICKETS = ("guardrail_blocked", "review_rejected", "rejected", "failed",
                     "executed", "rolled_back", "reconciled")


def _report_record(key, encoded):
    import json
    try:
        job = json.loads(encoded)
        if (not key or job["id"] != key or not isinstance(job["sha256"], str)
                or type(job["bytes"]) is not int or type(job["attempts"]) is not int
                or job["attempts"] < 0 or not job["status"]):
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise RuntimeError("报表任务与登记记录不一致") from exc
    return job


def _check_report_progress(db):
    if not _has_table(db, "live", "reports"):
        raise RuntimeError("已封存报表任务目录缺失")
    for key, encoded, current in db.execute("""
            SELECT old.id, old.body, kept.body FROM main.reports old
            LEFT JOIN live.reports kept ON old.id=kept.id AND old.rev=kept.rev"""):
        before = _report_record(key, encoded)
        after = _report_record(key, current)
        # Unfinished tasks may be retried and re-parsed. Their existing remote
        # id and original survive retries. An imported task has no transitions.
        if (before["status"] == "imported" and before != after
                or before["attempts"] > after["attempts"]
                or any(before.get(k) and before[k] != after.get(k) for k in ("sha256", "remote_id"))):
            raise RuntimeError("已封存报表任务、原件或入库结果发生回退")


def _check_report_ledger(root):
    """仅核对离线副本。已暂停的任务可恢复，仍有活动租约时不能封存。"""
    import hashlib
    import sqlite3
    from contextlib import closing
    path = root / "lingxing_reports.sqlite3"
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {"originals", "reports", "leases"}
        if not names.intersection(expected):
            return
        if not expected <= names:
            raise RuntimeError("报表任务或原件目录不完整")
        if db.execute("""SELECT 1 FROM leases WHERE typeof(until_ts) NOT IN ('integer','real')
                         OR until_ts>=CAST(strftime('%s','now') AS INT) LIMIT 1""").fetchone():
            raise RuntimeError("领星报表仍有未释放的处理租约，请先核实任务")
        sizes = {}
        for rev, digest, data in db.execute("SELECT rev,sha,data FROM originals"):
            if not rev or not isinstance(data, bytes) or not data or hashlib.sha256(data).hexdigest() != digest:
                raise RuntimeError("报表原件与登记摘要不符")
            sizes[rev, digest] = len(data)
        referenced = set()
        for rev, ident, encoded in db.execute("SELECT rev,id,body FROM reports"):
            job = _report_record(ident, encoded)
            digest = job["sha256"]
            if not rev or job["bytes"] != (sizes.get((rev, digest)) if digest else 0):
                raise RuntimeError("报表原件与任务归属或长度不符")
            if digest:
                referenced.add((rev, digest))
        if sizes.keys() != referenced:
            raise RuntimeError("报表原件缺少对应任务")


def check_cold_writers(root):
    import sqlite3
    from contextlib import closing
    guards = {
        ".login-grants.sqlite3": {"web_sessions": "expires IS NULL OR expires > strftime('%s','now')"},
        "commerce.sqlite3": {"orders": (
            "status IS NULL OR status NOT IN ('superseded','blocked','expired','cancelled','reconciled',"
            "'verified','issues','incomplete','failed','recorded','preview')"
        )},
        "mcp_tokens.sqlite3": {"mcp_tokens": "revoked IS NOT 1"},
        "lingxing.sqlite3": {"lingxing_op_ticket": f"status IS NULL OR status NOT IN {_FINISHED_TICKETS}"},
        "desk.sqlite3": {"nodes": "revoked_at IS NULL",
                         "tasks": "status IS NULL OR status NOT IN ('done','failed','cancelled','expired')",
                         # Retain the migration contract's exact negative sentinel "no".
                         # Released clients write "reject". Neither grants authority.
                         "confirms": ("decision IS NULL OR decision COLLATE BINARY NOT IN "
                                      "('approve','reject','timeout','cancelled','no')")},
        "jobs.sqlite3": {"jobs": "status IS NULL OR status NOT IN ('failed','cancelled','succeeded')"},
        "shopping.sqlite3": {"runs": "status='running'", "tasks": "next_run IS NOT 0", "samples": "held IS NOT 0"},
        "schedules.sqlite3": {
            "scheduled_tasks": "enabled IS NOT 0",
            "scheduled_runs": "status IS NULL OR status NOT IN ('done','skipped','error','stopped')",
        },
    }
    risk_audit.check_projection(root)
    _check_report_ledger(root)
    for name, rules in guards.items():
        db = root / name
        if not db.exists():
            continue
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            for table, where in rules.items():
                # Earlier cache-only stores predate operation tickets.
                if table == "lingxing_op_ticket" and not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name=? COLLATE NOCASE", (table,)
                ).fetchone():
                    continue
                if table == "scheduled_runs":
                    # Both v1.14.1 and current versions mark interrupted work as
                    # error on boot. Neither has a final external receipt.
                    columns = {col[1] for col in conn.execute("PRAGMA table_info(scheduled_runs)")}
                    if "error" in columns:
                        where += " OR (status='error' AND error LIKE '服务重启%')"
                if table == "orders":
                    # An unexpired preview can still be submitted by an old client.
                    columns = {row[1] for row in conn.execute("PRAGMA table_info(orders)")}
                    expired = ("typeof(expires) IN ('integer','real') AND expires < CAST(strftime('%s','now') AS INT)"
                               if "expires" in columns else "0")
                    where += f" OR (status='preview' AND NOT ({expired}))"
                if conn.execute(f"SELECT 1 FROM {table} WHERE {where} LIMIT 1").fetchone():
                    raise RuntimeError("旧客户端、令牌或任务仍有效，请在旧环境停写并核销")
    for db in root.rglob("*"):
        if db.suffix.lower() in {".sqlite", ".sqlite3", ".db"} and db.is_file():
            with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                conn.execute("PRAGMA trusted_schema=OFF")
                if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise RuntimeError("冷副本完整性异常")


def check_cold_members(root):
    """Only inspect the staged copy, under the new account and before any scheduler."""
    import json
    import sqlite3
    from contextlib import closing
    settled = ("idle", "done", "partial", "failed", "stopped")
    db = root / "members.sqlite3"
    if db.exists():
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            risk_audit.member_version(conn)
            if "lx_backfills" in names and conn.execute(
                "SELECT 1 FROM lx_backfills WHERE status IS NULL OR status NOT IN "
                "('done','partial','cancelled','paused','login') OR lease IS NOT '' LIMIT 1"
            ).fetchone():
                raise RuntimeError("历史回补尚未暂停或租约未释放，请在原环境核对任务")
            if "shop_bridge" in names and conn.execute("SELECT 1 FROM shop_bridge LIMIT 1").fetchone():
                raise RuntimeError("旧店铺接口仍在使用，请在原环境移除并核实外部令牌")
            if "web_ad_tasks" in names and conn.execute(
                "SELECT 1 FROM web_ad_tasks WHERE status IS NULL OR status NOT IN ('submitted','done','cancelled') LIMIT 1"
            ).fetchone():
                raise RuntimeError("旧网页广告工单未核销，请在原环境确认结果")
            if "web_ad_tasks" in names:
                submitted = conn.execute("SELECT id,native FROM web_ad_tasks WHERE status='submitted'")
                tickets = root / "lingxing.sqlite3"
                for web, native in submitted:
                    if not tickets.is_file() or not native or not web:
                        raise RuntimeError("网页广告工单缺少受控回执")
                    with closing(sqlite3.connect(tickets.resolve().as_uri() + "?mode=ro", uri=True)) as linked:
                        linked.execute("PRAGMA trusted_schema=OFF")
                        row = linked.execute("SELECT source,status FROM lingxing_op_ticket WHERE id=?", (native,)).fetchone()
                    if not row or row[0] != "warehouse:" + web or row[1] not in _FINISHED_TICKETS:
                        raise RuntimeError("网页广告工单与受控回执不匹配或未核销")
            if ("permissions" not in names
                    or conn.execute("SELECT 1 FROM permissions WHERE enabled IS NOT 0 LIMIT 1").fetchone()
                    or ("browser_grants" in names and conn.execute("SELECT 1 FROM browser_grants LIMIT 1").fetchone())
                    or ("dispatch" in names and conn.execute(
                        "SELECT 1 FROM dispatch WHERE status IS NULL OR status NOT IN "
                        "('done','failed','expired','cancelled') LIMIT 1").fetchone())
                    or ("web_refresh" in names and conn.execute(
                        "SELECT 1 FROM web_refresh WHERE enabled IS NOT 0 OR status IS NULL "
                        f"OR status NOT IN {settled} LIMIT 1").fetchone())):
                raise RuntimeError("旧会员授权或自动刷新仍有效，请在原环境断开并重新准备冷副本")
            if "web_accounts" in names:
                for (saved,) in conn.execute("SELECT saved FROM web_accounts"):
                    try:
                        plans = json.loads(saved).get("web_refresh", [])
                        scheduled = not isinstance(plans, list) or any(
                            row["enabled"] != 0 or row["status"] not in settled for row in plans
                        )
                    except (ValueError, TypeError, KeyError, AttributeError):
                        raise RuntimeError("无法核实旧账号的自动刷新状态，请在原环境复核") from None
                    if scheduled:
                        raise RuntimeError("其他账号保存的自动刷新仍有效，请在原环境关闭并重新准备冷副本")


def _check_history_floor(root):
    """An old restore can leave the directory and its marker intact."""
    import sqlite3
    from contextlib import closing
    users = root / "users"
    if users.is_symlink():
        raise RuntimeError("用户数据目录异常")
    dirs = [root]
    if users.exists():
        dirs.extend(users.iterdir())
    for directory in dirs:
        if directory.is_symlink():
            raise RuntimeError("用户数据目录异常")
        for table, name in _TABLES.items():
            db = directory / name
            if db.is_symlink():
                raise RuntimeError("历史库路径异常")
            if not db.is_file():
                continue
            with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                conn.execute("PRAGMA trusted_schema=OFF")
                names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if (conn.execute("PRAGMA user_version").fetchone()[0] != 2
                        or not {table, "history_receipts", "history_legacy_keys"} <= names):
                    raise RuntimeError("历史库版本或回执缺失，请保留现有数据并核对恢复点")
                try:
                    verify_store(conn, table, chain="history_edits" in names)
                except HistoryUnavailable as exc:
                    raise RuntimeError("历史报告与回执不符，请保留现有数据并核对恢复点") from exc


@contextmanager
def _compare_copies(before, after):
    """Both files and their WALs are scratch copies, opened after dropping privileges."""
    import sqlite3
    from contextlib import closing
    if not after.is_file():
        raise RuntimeError("上次封存的历史库、撤权库或审计库丢失")
    with closing(sqlite3.connect(before.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("ATTACH DATABASE ? AS live", (after.resolve().as_uri() + "?mode=ro",))
        yield db


def _has_table(db, schema, name):
    return db.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _preserve_rows(db, table, where, message):
    """Compare by primary key, including nullable fields. No values leave the scratch copies."""
    columns = [r[1] for r in db.execute(f"PRAGMA main.table_info({table})")]
    live = {r[1] for r in db.execute(f"PRAGMA live.table_info({table})")}
    if "id" not in columns or not set(columns) <= live:
        raise RuntimeError(message)
    # Only use names from the prior sealed copy, quoted as SQLite identifiers.
    quoted = ['"' + name.replace('"', '""') + '"' for name in columns]
    different = " OR ".join(f"old.{key} IS NOT now.{key}" for key in quoted)
    if db.execute(f"""
        SELECT 1 FROM main.{table} old LEFT JOIN live.{table} now ON now.id=old.id
        WHERE ({where}) AND (now.id IS NULL OR {different}) LIMIT 1
    """).fetchone():
        raise RuntimeError(message)


def _check_edits(db, table):
    """An edit creates a new opaque version. Versions have no chronological sort order."""
    old_chain = _has_table(db, "main", "history_edits")
    chain = _has_table(db, "live", "history_edits")
    if old_chain and (not chain or db.execute("""
        SELECT 1 FROM main.history_edits old
        LEFT JOIN live.history_edits kept ON kept.id=old.id AND kept.version=old.version
        WHERE kept.previous IS NOT old.previous OR kept.digest IS NOT old.digest LIMIT 1
    """).fetchone()):
        raise RuntimeError("历史编辑链丢失或改变")
    if chain and db.execute("""
        SELECT 1 FROM live.history_receipts kept JOIN live.history_edits newer
        ON newer.id=kept.id AND newer.previous=kept.version LIMIT 1
    """).fetchone():
        raise RuntimeError("历史回执退回旧版本")
    # _check_history_floor already validated each live row against its recorded head.
    # A report can be edited repeatedly between two seals, then even be deleted.
    # UNION also terminates a malformed cycle. The first edge must match the receipt.
    for key, base, head, parent in db.execute("""
        SELECT old.id, old.version, kept.version, kept.previous
        FROM main.history_receipts old JOIN live.history_receipts kept ON old.id=kept.id
        WHERE old.version IS NOT kept.version
    """):
        if not chain:
            # Pre-extension v2 stores can prove only one transition.
            if parent != base:
                raise RuntimeError("旧历史回执缺少连续版本依据")
            continue
        if not db.execute("""
            WITH RECURSIVE ancestors(version) AS (
                SELECT previous FROM live.history_edits WHERE id=? AND version=? AND previous=?
                UNION
                SELECT e.previous FROM live.history_edits e JOIN ancestors a ON e.version=a.version
                WHERE e.id=?
            )
            SELECT 1 FROM ancestors WHERE version=? LIMIT 1
        """, (key, head, parent, key, base)).fetchone():
            raise RuntimeError("历史编辑链不连续")
    # A deletion keeps its last receipt but no live row. Changes to existing rows
    # with an unchanged version must never silently change any report metadata.
    _preserve_rows(db, table, """
        now.id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM live.history_receipts kept
            LEFT JOIN main.history_receipts was ON was.id=kept.id
            WHERE kept.id=old.id AND kept.version IS NOT was.version
        )
    """, "同版本历史记录或元数据发生变化")


def check_history_progress(previous, current):
    """Re-sealing must preserve prior identities, deletion markers and revoked credentials."""
    _check_history_floor(current)
    risk_audit.check_projection(current)
    _check_report_ledger(current)
    folders = [previous]
    users = previous / "users"
    if users.is_dir():
        folders.extend(p for p in users.iterdir() if p.is_dir())
    for directory in folders:
        for table, filename in _TABLES.items():
            before = directory / filename
            if not before.is_file():
                continue
            with _compare_copies(before, current / before.relative_to(previous)) as db:
                # Even pre-protocol rows receive a receipt on edit, pruning or deletion.
                if db.execute(f"""
                    SELECT 1 FROM main.{table} old
                    LEFT JOIN live.{table} now ON now.id=old.id
                    LEFT JOIN live.history_receipts kept ON kept.id=old.id
                    WHERE kept.id IS NULL AND (now.id IS NULL OR old.report IS NOT now.report) LIMIT 1
                """).fetchone():
                    raise RuntimeError("历史记录被修改或删除但缺少回执")
                version = db.execute("PRAGMA main.user_version").fetchone()[0]
                if version == 0:
                    _preserve_rows(db, table, """
                        NOT EXISTS (SELECT 1 FROM live.history_receipts kept WHERE kept.id=old.id)
                    """, "旧历史记录或元数据发生变化")
                    continue
                if version != 2 or db.execute(f"""
                    SELECT 1 FROM main.history_receipts old
                    LEFT JOIN live.history_receipts kept ON kept.id=old.id
                    LEFT JOIN main.{table} was ON was.id=old.id
                    LEFT JOIN live.{table} now ON now.id=old.id
                    WHERE kept.id IS NULL OR kept.version=old.previous
                       OR (kept.version=old.version AND (kept.previous IS NOT old.previous
                           OR (now.id IS NOT NULL AND was.report IS NOT now.report)))
                       OR (was.id IS NULL AND (now.id IS NOT NULL OR kept.version IS NOT old.version))
                    LIMIT 1
                """).fetchone() or db.execute("""
                    SELECT 1 FROM main.history_legacy_keys old
                    LEFT JOIN live.history_legacy_keys kept ON kept.request=old.request
                    WHERE kept.id IS NOT old.id LIMIT 1
                """).fetchone():
                    raise RuntimeError("历史回执、删除状态或旧请求映射发生回退")

                _check_edits(db, table)

    if (previous / "audit.sqlite3").is_file():
        with _compare_copies(previous / "audit.sqlite3", current / "audit.sqlite3") as db:
            _preserve_rows(db, "audit_log", "1", "已封存审计流水缺失或改变")

    for filename in risk_audit.RECEIPT_DATABASES:
        if (previous / filename).is_file():
            with _compare_copies(previous / filename, current / filename) as db:
                if _has_table(db, "main", "risk_events"):
                    _preserve_rows(db, "risk_events", "1", "已封存业务审计回执缺失或改变")
                if filename == "lingxing_reports.sqlite3" and _has_table(db, "main", "reports"):
                    _check_report_progress(db)
                if filename == "lingxing_reports.sqlite3" and _has_table(db, "main", "originals"):
                    if not _has_table(db, "live", "originals") or db.execute("""
                        SELECT 1 FROM main.originals old LEFT JOIN live.originals kept
                        ON kept.rev=old.rev AND kept.sha=old.sha
                        WHERE kept.data IS NOT old.data LIMIT 1
                    """).fetchone():
                        raise RuntimeError("已封存报表原件缺失或改变")
    for filename, table, revoked in (
        ("desk.sqlite3", "nodes", "revoked_at IS NOT NULL"),
        ("mcp_tokens.sqlite3", "mcp_tokens", "revoked=1"),
    ):
        if (previous / filename).is_file():
            with _compare_copies(previous / filename, current / filename) as db:
                if db.execute(f"""
                    SELECT 1 FROM main.{table} old WHERE old.{revoked} AND NOT EXISTS (
                        SELECT 1 FROM live.{table} now
                        WHERE now.id=old.id AND now.token_hash=old.token_hash AND now.{revoked}
                    ) LIMIT 1
                """).fetchone():
                    raise RuntimeError("历史设备或令牌撤权回执缺失")
                if table == "nodes":
                    if _has_table(db, "main", "tasks"):
                        _preserve_rows(db, "tasks", "old.status IN ('done','failed','cancelled','expired')",
                                       "已封存电脑任务终态缺失或改变")
                    if _has_table(db, "main", "steps"):
                        if not _has_table(db, "live", "steps") or db.execute("""
                            SELECT 1 FROM main.steps old LEFT JOIN live.steps kept
                            ON old.task_id=kept.task_id AND old.seq=kept.seq
                            WHERE kept.task_id IS NULL OR kept.body IS NOT old.body OR kept.at IS NOT old.at LIMIT 1
                        """).fetchone():
                            raise RuntimeError("已封存电脑操作步骤缺失或改变")
                    if _has_table(db, "main", "confirms"):
                        _preserve_rows(db, "confirms", "old.decision IS NOT NULL",
                                       "已封存电脑确认记录缺失或改变")


def _existing_history(root):
    users = root / "users"
    if users.is_symlink():
        return True
    dirs = [root]
    if users.exists():
        dirs.extend(users.iterdir())
    return any(d.is_symlink() or any(os.path.lexists(d / name) for name in _TABLES.values())
               for d in dirs)


@contextmanager
def lease(root):
    root = Path(root)
    _check(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = root / _MARK
    lock = root / ".ivyea-writer.lock"
    if lock.is_symlink() or marker.is_symlink():
        raise RuntimeError("写入标识异常")
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise RuntimeError("写入锁异常")
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("已有写入进程或文件系统不支持独占锁") from exc
        _check(root)
        if not marker.exists():
            if os.environ.get("IVYEA_OPS_CUSTODY_DIR"):
                raise RuntimeError("受管安装禁止初始化空目录")
            if _existing_history(root):
                raise RuntimeError("旧历史目录禁止原地接管，请先停写并完成隔离升级")
            import secrets
            if os.path.lexists(root.parent / ".ivyea-current") or os.path.lexists(_anchor(root)):
                raise RuntimeError("已有控制记录，禁止重新初始化")
            value = _binding(root) + secrets.token_hex(16)
            _create(_anchor(root), value)
            _create(marker, value)
        mark = marker.read_text(encoding="ascii")
        _validate(root, mark, admit=True)
        pending = root / ".check-member-grants"
        if pending.exists():
            check_cold_members(root)
            check_cold_writers(root)
            pending.unlink()
        yield
    finally:
        os.close(fd)


def reserve(root):
    """Hold across router imports (some open databases) until interpreter exit."""
    global _RESERVED
    key = (os.getpid(), Path(root).absolute())
    if _RESERVED is None:
        root = Path(root)
        _check(root)
        if root.exists() and not (root / _MARK).exists():
            initial = {"logs", "ivyeaops.pid", ".ivyea-writer.lock", "lost+found"}
            if any(p.name not in initial for p in root.iterdir()):
                raise RuntimeError("已有数据禁止原地接管，请先停写并完成隔离升级")
        with ExitStack() as candidate:
            candidate.enter_context(lease(root))
            if not (root.parent / ".ivyea-current").exists():
                _check_history_floor(root)
            _HELD.enter_context(candidate.pop_all())
        _RESERVED = key
    elif key != _RESERVED:
        raise RuntimeError("禁止在服务进程内切换数据根或派生第二个服务")


@contextmanager
def serving(root):
    if not _ACTIVE.acquire(blocking=False):
        raise RuntimeError("已有写入进程")
    try:
        if _RESERVED == (os.getpid(), Path(root).absolute()):
            _check(Path(root))
            _validate(Path(root), (Path(root) / _MARK).read_text(encoding="ascii"))
            yield
        else:
            with lease(root):
                yield
    finally:
        _ACTIVE.release()
