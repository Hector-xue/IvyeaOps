"""Offline custody for one Linux installation per trusted parent (docs/UPGRADE.md)."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import sys
import tempfile


CURRENT = ".ivyea-current"
MARK = Path(".ivyea-writer")
USED = ".ivyea-admitted-"
# 显式列举，保管进程降权前不加载业务模块。测试核对 risk_audit.RECEIPT_DATABASES。
AUDIT_FILES = {"audit.sqlite3", "desk.sqlite3", "mcp_tokens.sqlite3", "lingxing.sqlite3",
               "members.sqlite3", "lingxing_reports.sqlite3"}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def inactive(*uids):
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            lines = (entry / "status").read_text(errors="replace").splitlines()
        except (FileNotFoundError, ProcessLookupError):
            continue
        owners = next(line for line in lines if line.startswith("Uid:"))
        require(set(map(int, owners.split()[1:])).isdisjoint(uids), "service account still in use")


def released(source, entries):
    """Also catch a different uid holding an fd, directory or mmap after closing an fd."""
    dev = source.stat().st_dev
    inodes = {row[0] for row in entries.values()} | {source.stat().st_ino}
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for ref in [proc / "cwd", proc / "root", *list((proc / "fd").iterdir())]:
                try:
                    info = ref.stat()
                except FileNotFoundError:
                    continue
                require(info.st_dev != dev or info.st_ino not in inodes, "data handle still open")
            with (proc / "maps").open(errors="replace") as maps:
                for line in maps:
                    fields = line.split(None, 5)
                    if int(fields[4]) in inodes:
                        pair = tuple(int(x, 16) for x in fields[3].split(":"))
                        require(pair != (os.major(dev), os.minor(dev)), "data mapping still open")
        except (FileNotFoundError, ProcessLookupError):
            continue


def trusted(path):
    require(path.is_absolute() and path.resolve() == path, "use direct absolute paths")
    for parent in path.parents:
        st = parent.stat()
        require(st.st_uid == 0 and not st.st_mode & 0o022, "untrusted parent")


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def custody(root, *, recover=False):
    require(sys.platform == "linux" and os.geteuid() == 0, "requires Linux custodian")
    import fcntl
    trusted(root)
    require((root.is_dir() or (recover and not os.path.lexists(root))) and root.name != CURRENT
            and not root.is_mount(), "local directory required")
    vault = vault_dir()
    trusted(vault)
    st = vault.stat()
    require(vault.is_dir() and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o711
            and vault != root.parent and vault not in root.parents and root.parent not in vault.parents
            and separate_media(root.parent, vault), "independent protected custody volume required")
    fd = os.open(root.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        guard = os.open(vault, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield root.parent / CURRENT
        finally:
            os.close(guard)
    finally:
        os.close(fd)


def vault_dir():
    return Path(os.environ.get("IVYEA_OPS_CUSTODY_DIR", ""))


def separate_media(parent, vault):
    return parent.stat().st_dev != vault.stat().st_dev


def publish_file(path, record):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as f:
        json.dump(record, f, sort_keys=True)
        f.flush()
        os.fchmod(f.fileno(), 0o444)
        os.fsync(f.fileno())
    os.replace(f.name, path)
    sync(path.parent)


def read_record(path):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
            and stat.S_IMODE(st.st_mode) == 0o444, "unprotected generation register")
    record = json.loads(path.read_bytes())
    require(record["protocol"] == 4, "requires independent custody protocol")
    return record


def latest(parent):
    vault = vault_dir()
    record = read_record(vault / CURRENT)
    require(record["parent"] == str(parent) and record["vault"] == [vault.stat().st_dev, vault.stat().st_ino],
            "wrong custody domain")
    return record


def check_identity(root, r):
    s = root.stat()
    require((r["name"], r["dev"], r["ino"]) == (root.name, s.st_dev, s.st_ino)
            and stat.S_IMODE(s.st_mode) == 0o700, "not the current data generation")


def load(path, root):
    r = latest(root.parent)
    require(read_record(path) == r, "register does not match independent custody")
    check_identity(root, r)
    return r


def publish(path, record, *, before_publish=None):
    vault = vault_dir()
    record.update(parent=str(path.parent), vault=[vault.stat().st_dev, vault.stat().st_ino])
    if record["phase"] == "sealed":
        archive(path.parent / record["name"], record)
    if before_publish is not None:
        before_publish()
    # The independent register is authoritative. A split publication blocks
    # admission until a custodian has verified the original with resume.
    publish_file(vault / CURRENT, record)
    publish_file(path, record)


def ticket_used(record):
    ticket = vault_dir() / (USED + record["ticket"])
    st = ticket.lstat()
    require(st.st_uid == 0 and st.st_gid == record["gid"] and stat.S_ISREG(st.st_mode)
            and stat.S_IMODE(st.st_mode) == 0o620 and st.st_nlink == 1, "invalid custody ticket")
    data = ticket.read_bytes()
    require(data in (b"", b"1"), "damaged custody ticket")
    return bool(data)


def resume(root):
    """Only repair the local register after a split publication. Never rewind the vault."""
    with custody(root) as register:
        r = latest(root.parent)
        check_identity(root, r)
        if r["phase"] == "live":
            require(not ticket_used(r) and root.stat().st_uid == 0, "already opened")
        if r["phase"] == "sealed":
            require(root.stat().st_uid == 0, "unsealed source")
            verify_archive(r)
        require(snapshot(root, r["uid"], *r["retired"])[0] == r["fingerprint"], "source changed")
        publish_file(register, r)


def inventory(source, owner):
    entries = {}

    def visit(directory):
        for path in sorted(directory.iterdir()):
            st = path.lstat()
            directory_entry = stat.S_ISDIR(st.st_mode)
            guard = (path == source / MARK and stat.S_ISREG(st.st_mode)
                     and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o444)
            require(path.name != "IvyeaOps 登录信息.txt", "remove obsolete login receipt from service storage first")
            require(st.st_dev == source.stat().st_dev and (st.st_uid == owner or guard)
                    and (directory_entry or (stat.S_ISREG(st.st_mode) and st.st_nlink == 1)),
                    "unexpected owner, link, device or special file")
            entries[path.relative_to(source)] = (st.st_ino, st.st_mode, st.st_size, st.st_ctime_ns)
            if directory_entry:
                visit(path)

    visit(source)
    return entries


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(root):
    import runpy
    shared = Path(__file__).resolve().parents[1] / "server/app/core/generation.py"
    return runpy.run_path(str(shared))["fingerprint"](root)


def archive(root, record):
    """Root-only full cold copy, including WAL, receipts and key material."""
    vault = vault_dir()
    entries = inventory(root, record["uid"])
    required = sum(item[2] + 4096 for item in entries.values()) + 64 * 1024 ** 2
    require(shutil.disk_usage(vault).free >= required, "insufficient vault space")
    folder = Path(tempfile.mkdtemp(prefix="point-", dir=vault))
    dirs = []
    for rel, (_, mode, _, _) in entries.items():
        dest = folder / rel
        if stat.S_ISDIR(mode):
            dest.mkdir(mode=0o700)
            dirs.append(dest)
            continue
        with (root / rel).open("rb") as src, dest.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            shutil.copyfileobj(src, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        require(digest(dest) == digest(root / rel), "vault copy mismatch")
    for directory in reversed(dirs):
        sync(directory)
    sync(folder)
    sync(vault)
    require(snapshot(root, record["uid"], *record["retired"])[0] == record["fingerprint"],
            "source changed while archiving")
    record.update(archive=folder.name, archive_fingerprint=fingerprint(folder))


def verify_archive(record):
    name = record["archive"]
    require(name.startswith("point-") and Path(name).name == name, "invalid custody archive")
    folder = vault_dir() / name
    st = folder.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700
            and st.st_dev == vault_dir().stat().st_dev, "unprotected custody archive")
    entries = inventory(folder, 0)
    require(fingerprint(folder) == record["archive_fingerprint"], "stale or damaged custody archive")
    return folder, entries


def snapshot(root, uid, *others):
    inactive(uid, *others)
    entries = inventory(root, uid)
    require(entries and not {Path(".restore-quarantine"), Path(".upgrade-incomplete")} & entries.keys(),
            "quarantined, incomplete or empty source")
    released(root, entries)
    value = fingerprint(root)
    require(entries == inventory(root, uid), "source changed")
    inactive(uid, *others)
    return value, entries


def installation_anchor(root):
    import runpy
    core = Path(__file__).resolve().parents[1] / "server/app/core/history_heads.py"
    return runpy.run_path(str(core))["anchor"](root)


def enrollment_control(root, entries, uid):
    """Inspect file identity as custodian. Never open an application database here."""
    record = installation_anchor(root)
    ledger = record.with_suffix(".history")
    if MARK not in entries or not (root / MARK).read_bytes().startswith(b"fresh-v3 "):
        require(not os.path.lexists(ledger), "fresh history ledger without installation binding")
        return None
    trusted(record.parent)
    parent = record.parent.stat()
    require(parent.st_uid in (0, uid) and not parent.st_mode & 0o022, "untrusted control parent")
    info = root.stat()
    mark = (root / MARK).read_bytes()
    require(mark.startswith(f"fresh-v3 {uid} {info.st_dev} {info.st_ino} ".encode()),
            "fresh installation binding mismatch")
    for path in (record, ledger):
        if path == ledger and not os.path.lexists(path):
            continue
        st = path.lstat()
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == uid,
                "untrusted installation control file")
    require(record.stat().st_size == len(mark) and record.read_bytes() == mark, "installation control mismatch")
    require(not any(os.path.lexists(str(ledger) + part) for part in ("-wal", "-journal", "-shm")),
            "unresolved installation control journal")
    if ledger.exists():
        return ledger, ledger.stat().st_size, digest(ledger)
    return None


def preflight(root, entries, uid, *, previous=None, enroll=False):
    """Never parse a service-owned SQLite file as the custodian or mutate the source."""
    import subprocess
    proof = enrollment_control(root, entries, uid) if enroll else None
    copies = [(root, entries, Path("."))]
    if previous is not None:
        # Exclude unrelated warehouses, caches and media from the per-restart scratch copies.
        import runpy
        module = Path(__file__).resolve().parents[1] / "server/app/core/history_heads.py"
        history = set(runpy.run_path(str(module))["_TABLES"].values())
        names = history | AUDIT_FILES
        selected = {name + part for name in names for part in ("", "-wal", "-journal")}
        copies = [(source, {k: v for k, v in files.items() if k.name in selected}, folder)
                  for source, files, folder in [(root, entries, Path("live")), (*previous, Path("previous"))]]
    needed = sum(row[2] + 4096 for _, files, _ in copies for row in files.values()) + 64 * 1024 ** 2
    if proof:
        needed += proof[1] + 4096
    require(shutil.disk_usage(root.parent).free >= needed, "insufficient space")
    scratch = tempfile.TemporaryDirectory(dir=root.parent)
    with scratch as temp:
        review = Path(temp) / "review"
        review.mkdir(mode=0o700)
        for source, files, folder in copies:
            (review / folder).mkdir(mode=0o700, exist_ok=True)
            for rel, (_, mode, _, _) in files.items():
                if stat.S_ISDIR(mode) or not rel.name.lower().endswith((".sqlite3", ".sqlite", ".db",
                                                                        "-wal", "-journal")):
                    continue
                dest = review / folder / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / rel, dest)
        if proof:
            ledger = review / ".enrollment-heads"
            shutil.copyfile(proof[0], ledger)
            require(digest(ledger) == proof[2], "control ledger changed during copy")
        for item in [*review.rglob("*"), review]:
            os.chown(item, uid, uid)
        build = Path(__file__).resolve().parents[1] / "server"
        mode = "progress" if previous is not None else ("enroll" if enroll else "migration")
        result = subprocess.run([sys.executable, "-IB", "-c", """
import os, sys, sqlite3, json, encodings.utf_8, urllib.parse
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from app.core.writer import check_cold_members, check_cold_writers, check_history_progress
from app.core.history_heads import verify_enrollment
uid = int(sys.argv[3])
os.chroot(sys.argv[2])
os.chdir("/")
os.setgroups([])
os.setgid(uid)
os.setuid(uid)
if sys.argv[4] == "progress":
    try:
        check_history_progress(Path("/previous"), Path("/live"))
    except RuntimeError:
        sys.exit(78)
else:
    if sys.argv[4] == "enroll":
        verify_enrollment(Path("/"), Path("/.enrollment-heads"))
    check_cold_members(Path("/"))
    check_cold_writers(Path("/"))
""", str(build), str(review), str(uid), mode], timeout=300, env={"LANG": "C.UTF-8"})
        require(mode != "progress" or result.returncode != 78, "history or revocation continuity check failed")
        result.check_returncode()
        if enroll:
            require(enrollment_control(root, entries, uid) == proof, "control ledger changed during review")


def seal(root, expected=None):
    """First enrollment requires an independently retained fingerprint. Never re-enroll."""
    with custody(root) as register:
        s = root.stat()
        if not os.path.lexists(register):
            require(not os.path.lexists(vault_dir() / CURRENT), "protected deployment already enrolled")
            require(expected and s.st_uid and stat.S_IMODE(s.st_mode) == 0o700,
                    "expected private source and original fingerprint")
            value, entries = snapshot(root, s.st_uid)
            require(value == expected and not any(rel.name.startswith(USED) for rel in entries) and
                    (MARK not in entries or (entries[MARK][2] <= 512 and
                                             (root / MARK).read_text().startswith(("fresh-", "cold-v1 ")))),
                    "unknown or previously managed source")
            preflight(root, entries, s.st_uid, enroll=True)
            require(snapshot(root, s.st_uid)[0] == value, "source changed during enrollment review")
            r = {"protocol": 4, "generation": 0, "point": 0, "name": root.name, "dev": s.st_dev, "ino": s.st_ino,
                     "uid": s.st_uid, "gid": s.st_gid, "retired": [], "retired_groups": [], "phase": "sealing", "fingerprint": value}
            publish(register, r)
        else:
            r = load(register, root)
            if r["phase"] == "sealed":
                require(s.st_uid == 0 and snapshot(root, r["uid"])[0] == r["fingerprint"], "stale checkpoint")
                verify_archive(r)
                return r
            if r["phase"] == "live":
                require(s.st_uid in (0, r["uid"]), "wrong writer")
                value, entries = snapshot(root, r["uid"])
                require((root / MARK).read_text() == marker(r), "generation changed")
                used = ticket_used(r)
                require(used == (Path(USED + r["ticket"]) in entries), "independent admission mismatch")
                require(used or value == r["fingerprint"], "unattributed changes")
                if used:
                    # Compare against the independent, verified generation before publishing either register.
                    # Ordinary restarts may still have live grants. Only a migration requires full revocation.
                    previous = verify_archive(r)
                    preflight(root, entries, r["uid"], previous=previous)
                    require(snapshot(root, r["uid"], *r["retired"])[0] == value, "changes during history review")
                    verify_archive(r)
                r.update(phase="sealing", point=r["point"] + 1, fingerprint=value)
                publish(register, r)
        require(r["phase"] == "sealing" and s.st_uid in (0, r["uid"]), "invalid transition")
        inactive(r["uid"])
        os.chown(root, 0, 0)
        sync(root)
        require(snapshot(root, r["uid"])[0] == r["fingerprint"], "changes during freeze")
        r["phase"] = "sealed"
        publish(register, r)
        return r


def marker(r):
    return "cold-v4 {} {} {} {}".format(r["uid"], r["dev"], r["ino"], r["generation"])


def activate(root):
    with custody(root) as register:
        r = load(register, root)
        require(r["generation"] > 0 and r["phase"] in ("sealed", "live"), "cannot activate legacy data")
        require(root.stat().st_uid == 0 and (root / MARK).read_text() == marker(r), "already open or wrong marker")
        require(snapshot(root, r["uid"], *r["retired"])[0] == r["fingerprint"], "not the latest checkpoint")
        verify_archive(r)
        require(r["phase"] == "sealed" or not ticket_used(r), "already used")
        r.update(phase="live", ticket=secrets.token_hex(16))
        ticket = vault_dir() / (USED + r["ticket"])
        with ticket.open("xb") as out:
            os.fchown(out.fileno(), 0, r["gid"])
            os.fchmod(out.fileno(), 0o620)
            os.fsync(out.fileno())
        sync(ticket.parent)
        publish(register, r)
        os.chown(root, r["uid"], r["gid"])
        sync(root)


def _unregistered(source, register, new_uid, entries):
    """The custodian is not a retired service user. There is no legacy generation to reopen."""
    require(not os.path.lexists(register) and not os.path.lexists(vault_dir() / CURRENT),
            "protected deployment already enrolled")
    require(not any(p.name.startswith(USED) for p in vault_dir().iterdir()),
            "previous admission found")
    st = source.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700,
            "private root-owned cold copy required")
    forbidden = {".check-member-grants", ".restore-quarantine", ".upgrade-incomplete", ".enrollment-heads"}
    forbidden.update({MARK.name, ".ivyea-writer.lock", CURRENT})
    require(any(stat.S_ISREG(row[1]) for row in entries.values()) and
            not any(k.name.startswith((USED, ".ivyea-install-")) or k.name in forbidden for k in entries),
            "empty or previously marked cold copy")
    require(enrollment_control(source, entries, new_uid) is None, "managed history requires its own control ledger")
    anchor = installation_anchor(source)
    ledger = anchor.with_suffix(".history")
    require(not os.path.lexists(anchor) and not any(os.path.lexists(str(ledger) + suffix)
            for suffix in ("", "-wal", "-shm", "-journal")), "previous installation control found")
    return st.st_dev, st.st_ino, st.st_ctime_ns


def _root_snapshot(source, register, new_uid):
    require(0 < new_uid < 2**32 - 1, "new dedicated non-root identity required")
    inactive(new_uid)
    st = source.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700,
            "private root-owned cold copy required")
    entries = inventory(source, 0)
    identity = _unregistered(source, register, new_uid, entries)
    released(source, entries)
    value = fingerprint(source)
    require(inventory(source, 0) == entries and _unregistered(source, register, new_uid, entries) == identity,
            "cold copy changed during fingerprint")
    released(source, entries)
    inactive(new_uid)
    return value, entries, identity


def fingerprint_root(source, new_uid):
    with custody(source) as register:
        require(not any(p.name.startswith("point-") for p in vault_dir().iterdir()),
                "prior custody archive found")
        return _root_snapshot(source, register, new_uid)[0]


def stage_root(source, target, new_uid, new_gid, *, expected):
    """One-time enrollment from an unmarked root-owned copy into a real service identity."""
    with custody(source) as register:
        trusted(target)
        require(target.parent == source.parent and target.name != CURRENT, "use sibling generations")
        require(not os.path.lexists(target), "new independent path required")
        require(0 < new_gid < 2**32 - 1, "new dedicated non-root group required")
        before = _root_snapshot(source, register, new_uid)
        value, entries, _ = before
        require(value == expected, "cold copy fingerprint mismatch")
        require(not any(p.name.startswith("point-") for p in vault_dir().iterdir()),
                "prior custody archive found")

        def unchanged():
            require(_root_snapshot(source, register, new_uid) == before, "source changed during enrollment")

        preflight(source, entries, new_uid, enroll=True)
        unchanged()
        return _stage_copy(source, target, new_uid, new_gid, register, entries, value, 1, 1,
                           [], [], unchanged, first_enrollment=True)


def stage(source, target, new_uid, new_gid, *, recover=False):
    with custody(source, recover=recover) as register:
        trusted(target)
        require(target.parent == source.parent and target.name != CURRENT, "use sibling generations")
        r = latest(source.parent) if recover else load(register, source)
        require(r["phase"] == "sealed" and r["name"] == source.name
                and (recover or source.stat().st_uid == 0), "seal current source first")
        old_uid = r["uid"]
        retired = [*r["retired"], old_uid]
        groups = [*r["retired_groups"], r["gid"]]
        require(0 < new_uid < 2**32 - 1 and new_uid not in retired
                and 0 < new_gid < 2**32 - 1 and new_gid not in groups,
                "new dedicated non-root identities required")
        require(not os.path.lexists(target), "new independent path required")
        inactive(new_uid, *retired)
        archive_root, archive_entries = verify_archive(r)
        if recover:
            source, entries, value = archive_root, archive_entries, r["fingerprint"]
        else:
            value, entries = snapshot(source, old_uid, new_uid, *r["retired"])
            require(value == r["fingerprint"] and Path(".check-member-grants") not in entries,
                    "not the latest verified checkpoint")

        def unchanged():
            if recover:
                verify_archive(r)
            else:
                require(snapshot(source, old_uid, new_uid)[0] == value, "source changed")

        return _stage_copy(source, target, new_uid, new_gid, register, entries, value, r["generation"] + 1,
                           r["point"] + 1, retired, groups, unchanged)


def _stage_copy(source, target, new_uid, new_gid, register, entries, value, generation, point,
                retired, groups, unchanged, *, first_enrollment=False):
    needed = sum(item[2] + 4096 for item in entries.values()) + 64 * 1024 ** 2
    require(shutil.disk_usage(target.parent).free >= needed, "insufficient space")

    preflight(source, entries, new_uid)
    if first_enrollment:
        unchanged()
    target.mkdir(mode=0o700)
    pending = target / ".upgrade-incomplete"
    pending.touch(mode=0o600, exist_ok=False)
    sync(target)
    sync(target.parent)
    dirs = []
    for rel, (_, mode, _, _) in entries.items():
        if (rel in {MARK, Path(".ivyea-writer.lock"), Path(".check-member-grants")}
                or rel.name.startswith(USED) and len(rel.parts) == 1):
            continue
        dst = target / rel
        if stat.S_ISDIR(mode):
            dst.mkdir(mode=0o700)
            dirs.append(dst)
            continue
        with (source / rel).open("rb") as src, dst.open("xb") as out:
            shutil.copyfileobj(src, out, 1024 * 1024)
            out.flush()
            os.fchmod(out.fileno(), 0o600)
            os.fchown(out.fileno(), new_uid, new_gid)
            os.fsync(out.fileno())
        require(digest(dst) == digest(source / rel), "content mismatch")
    for folder in reversed(dirs):
        os.chown(folder, new_uid, new_gid)
        sync(folder)
    st = target.stat()
    current = {"protocol": 4, "generation": generation, "point": point,
                   "name": target.name, "uid": new_uid, "gid": new_gid, "retired": retired,
                   "retired_groups": groups, "dev": st.st_dev,
                   "ino": st.st_ino, "phase": "sealed", "previous": value}
    with (target / MARK).open("x", encoding="ascii") as mark:
        mark.write(marker(current))
        mark.flush()
        os.fchmod(mark.fileno(), 0o444)
        os.fsync(mark.fileno())
    check = target / ".check-member-grants"
    check.touch(mode=0o600, exist_ok=False)
    os.chown(check, new_uid, new_gid)
    lock = target / ".ivyea-writer.lock"
    lock.touch(mode=0o600, exist_ok=False)
    os.chown(lock, new_uid, new_gid)
    sync(target)
    unchanged()
    pending.unlink()
    sync(target)
    current["fingerprint"] = snapshot(target, new_uid, *retired)[0]
    if first_enrollment:
        publish(register, current, before_publish=unchanged)
    else:
        publish(register, current)
    return len(entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for command in ("fingerprint", "fingerprint-root", "enroll", "seal", "stage", "stage-root", "activate", "recover", "resume"):
        sub = commands.add_parser(command)
        sub.add_argument("source", type=Path)
        if command in ("enroll", "stage-root"):
            sub.add_argument("--expected", required=True)
        if command == "fingerprint-root":
            sub.add_argument("--uid", type=int, required=True)
        if command in ("stage", "recover", "stage-root"):
            sub.add_argument("target", type=Path)
            sub.add_argument("--uid", type=int, required=True)
            sub.add_argument("--gid", type=int, required=True)
    args = parser.parse_args()
    if args.action == "fingerprint-root":
        print(fingerprint_root(args.source, args.uid))
    elif args.action == "stage-root":
        print("Verified cold inventory:", stage_root(args.source, args.target, args.uid, args.gid,
                                                    expected=args.expected))
    elif args.action == "fingerprint":
        with custody(args.source):
            print(snapshot(args.source, args.source.stat().st_uid)[0])
    elif args.action in ("stage", "recover"):
        print("Verified cold inventory:", stage(args.source, args.target, args.uid, args.gid,
                                               recover=args.action == "recover"))
    elif args.action == "resume":
        resume(args.source)
    elif args.action == "activate":
        activate(args.source)
    else:
        print("Sealed point:", seal(args.source, getattr(args, "expected", None))["point"])
