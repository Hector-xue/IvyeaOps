"""Shared content and filesystem identity of an offline, local Linux data tree."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

MARK = ".ivyea-writer"


def _custody_ticket(record):
    import re
    vault = Path(os.environ.get("IVYEA_OPS_CUSTODY_DIR", ""))
    current = vault / ".ivyea-current"
    if (not vault.is_absolute() or vault.resolve() != vault
            or any(p.stat().st_uid or p.stat().st_mode & 0o022 for p in (vault, *vault.parents))
            or [vault.stat().st_dev, vault.stat().st_ino] != record["vault"]):
        raise RuntimeError("独立保管介质不匹配")
    st = current.lstat()
    if (st.st_uid or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
            or stat.S_IMODE(st.st_mode) != 0o444 or json.loads(current.read_bytes()) != record
            or not re.fullmatch("[a-f0-9]{32}", record["ticket"])):
        raise RuntimeError("当前代次与独立保管记录不符")
    return vault / (".ivyea-admitted-" + record["ticket"])


def managed_generation(root, mark):
    """只读核验受管目录、当前代次与独立保管记录。仅启动准入方可消费凭证。"""
    register = root.parent / ".ivyea-current"
    info = root.stat()
    ctl = register.lstat()
    guard = (root / MARK).lstat()
    if (sys.platform != "linux" or os.geteuid() == 0 or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700 or root.absolute() != root.resolve()
            or any(p.stat().st_uid or p.stat().st_mode & 0o022 for p in root.resolve().parents)
            or any(s.st_uid or s.st_nlink != 1 or not stat.S_ISREG(s.st_mode)
                   or stat.S_IMODE(s.st_mode) != 0o444 for s in (ctl, guard))):
        raise RuntimeError("隔离升级身份、目录或权限不匹配")
    r = json.loads(register.read_bytes())
    if (r["protocol"] != 4 or r["phase"] != "live" or r["generation"] < 1
            or (r["name"], r["dev"], r["ino"], r["uid"], r["gid"]) !=
            (root.name, info.st_dev, info.st_ino, info.st_uid, os.getegid())
            or mark != f"cold-v4 {info.st_uid} {info.st_dev} {info.st_ino} {r['generation']}"):
        raise RuntimeError("非当前数据代次，禁止启动")
    return r, _custody_ticket(r)


def fingerprint(root):
    h = hashlib.sha256()

    def visit(directory):
        for path in sorted(directory.iterdir()):
            s = path.lstat()
            row = (s.st_ino, s.st_mode, s.st_size, s.st_ctime_ns)
            content = None
            if stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
                file_hash = hashlib.sha256()
                with path.open("rb") as f:
                    for block in iter(lambda: f.read(1024 * 1024), b""):
                        file_hash.update(block)
                content = file_hash.hexdigest()
            elif not stat.S_ISDIR(s.st_mode):
                raise RuntimeError("unexpected entry at checkpoint")
            h.update(json.dumps([str(path.relative_to(root)), row, content]).encode("ascii"))
            if content is None:
                visit(path)

    visit(root)
    return h.hexdigest()
