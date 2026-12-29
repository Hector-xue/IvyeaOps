"""Fresh installations keep a per-file commit head outside business backups.

This is a write barrier, not a backup. Commit the independent head first. A
crash between commits must stop the next read/write for manual reconciliation.
Managed cold installations use their separate privileged custody protocol.
"""
from contextlib import closing
from pathlib import Path
import os
import secrets
import sqlite3


_TABLES = {
    "playbook_history": "playbook_history.sqlite3",
    "market_history": "market_history.sqlite3",
    "deep_history": "deep_analysis_history.sqlite3",
}


class HistoryUnavailable(Exception):
    """存储失败，不能签发成功回执。"""


def change(db, sql, values):
    before = db.total_changes
    if db.execute(sql, values).rowcount != 1 or db.total_changes != before + 1:
        raise HistoryUnavailable("历史写入未生效")


def anchor(root):
    import hashlib
    # The parent is outside data backups. Containers use a separate control volume.
    parent = Path(os.environ.get("IVYEA_OPS_CONTROL_DIR") or root.parent)
    if parent.is_symlink() or parent.resolve() == root.resolve() or root.resolve() in parent.resolve().parents:
        raise RuntimeError("请将控制记录与数据分开")
    name = hashlib.sha256(os.fsencode(os.path.normcase(str(root.resolve())))).hexdigest()
    return parent / (".ivyea-install-" + name)


def _root(path):
    directory = path.parent
    if not (directory / ".ivyea-writer").is_file() and directory.parent.name == "users":
        directory = directory.parent.parent
    return directory


def _control(root):
    marker = root / ".ivyea-writer"
    if os.path.lexists(root.parent / ".ivyea-current"):
        # 只有已核实的受管代次采用独立保管。新装运行中出现的同名文件不能取代历史控制头。
        # 离线升级脚本可单独加载本文件的 anchor 和 _TABLES。
        from app.core.generation import managed_generation
        if marker.is_symlink() or not marker.is_file():
            raise HistoryUnavailable("受管历史目录缺少安装标识")
        try:
            managed_generation(root, marker.read_text(encoding="ascii"))
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            raise HistoryUnavailable("受管历史目录或数据代次不匹配") from exc
        return None
    if not marker.is_file():
        return None
    record = anchor(root)
    if (marker.is_symlink() or marker.stat().st_nlink != 1 or record.is_symlink() or not record.is_file()
            or record.stat().st_nlink != 1 or record.read_bytes() != marker.read_bytes()):
        raise HistoryUnavailable("安装控制记录或历史目录异常")
    path = record.with_suffix(".history")
    if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
        raise RuntimeError("历史控制记录路径异常")
    return path


def _key(path, root):
    # A root can also be located under a directory named users.
    return os.path.normcase(str(path.relative_to(root)))


def check_files(root, paths):
    control = _control(root)
    if control is not None and control.exists():
        present = {_key(path, root) for path in paths}
        with closing(sqlite3.connect(control.as_uri() + "?mode=ro", uri=True)) as ledger:
            if any(row[0] not in present for row in ledger.execute("SELECT file FROM heads")):
                raise RuntimeError("历史库缺失，请保留原件并核对增量")


def check(db):
    name = db.execute("PRAGMA database_list").fetchone()[2]
    if not name:
        return None
    path = Path(name)
    root = _root(path)
    control = _control(root)
    if control is None:
        if (not (root.parent / ".ivyea-current").exists() and not (root / ".restore-quarantine").exists()
                and db.execute("SELECT 1 FROM sqlite_master WHERE name='history_head'").fetchone()):
            raise HistoryUnavailable("缺少历史控制记录，禁止直接接管")
        return None
    key = _key(path, root)
    old = None
    if control.exists():
        with closing(sqlite3.connect(control.as_uri() + "?mode=ro", uri=True, timeout=10)) as ledger:
            old = ledger.execute("SELECT token FROM heads WHERE file=?", (key,)).fetchone()
    head = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_head'").fetchone():
        saved = db.execute("SELECT token FROM history_head WHERE id=1").fetchone()
        if not saved:
            raise HistoryUnavailable("历史写入标记丢失")
        head = saved[0]
    if head != (old[0] if old else None):
        raise HistoryUnavailable("历史库已回退、来源不符或写入中断，请停写核对增量")
    return control, key, head


def advance(db, checkpoint):
    if not checkpoint:
        return
    path, key, old = checkpoint
    token = secrets.token_hex(24)
    db.execute("CREATE TABLE IF NOT EXISTS history_head(id INTEGER PRIMARY KEY CHECK(id=1), token TEXT NOT NULL)")
    change(db, "INSERT OR REPLACE INTO history_head VALUES(1,?)", (token,))
    with closing(sqlite3.connect(path, isolation_level=None, timeout=10)) as ledger, ledger:
        ledger.execute("PRAGMA synchronous=EXTRA")
        ledger.execute("BEGIN IMMEDIATE")
        ledger.execute("CREATE TABLE IF NOT EXISTS heads(file TEXT PRIMARY KEY, token TEXT NOT NULL)")
        if old is None:
            change(ledger, "INSERT INTO heads VALUES(?,?)", (key, token))
        else:
            change(ledger, "UPDATE heads SET token=? WHERE file=? AND token=?", (token, key, old))
        row = ledger.execute("SELECT token FROM heads WHERE file=?", (key,)).fetchone()
        if row != (token,):
            raise HistoryUnavailable("历史写入标记无法确认")


def verify_enrollment(root, ledger):
    """Only for unprivileged scratch copies before the first cold enrollment."""
    expected = {}
    if ledger.is_file():
        with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("历史控制库损坏")
            for key, token in db.execute("SELECT file,token FROM heads"):
                if not key or not token or key in expected:
                    raise RuntimeError("历史控制记录异常")
                expected[key] = token

    users = root / "users"
    dirs = [root, *(users.iterdir() if users.is_dir() else [])]
    for directory in dirs:
        for filename in _TABLES.values():
            path = directory / filename
            if not path.is_file():
                continue
            token = expected.pop(_key(path, root), None)
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                has_head = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_head'").fetchone()
                if not has_head and token is None:
                    continue  # Pre-extension histories still require the independently retained fingerprint.
                if (not token or not has_head
                        or db.execute("SELECT id,token FROM history_head").fetchall() != [(1, token)]):
                    raise RuntimeError("首封历史与控制记录不一致，请核对增量")
    if expected:
        raise RuntimeError("首封历史库缺失，请核对增量")
