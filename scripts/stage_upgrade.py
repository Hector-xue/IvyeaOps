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
def custody(root):
    require(sys.platform == "linux" and os.geteuid() == 0, "requires Linux custodian")
    import fcntl
    trusted(root)
    require(root.is_dir() and root.name != CURRENT and not root.is_mount(), "local directory required")
    fd = os.open(root.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield root.parent / CURRENT
    finally:
        os.close(fd)


def publish(path, record):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as f:
        json.dump(record, f, sort_keys=True)
        f.flush()
        os.fchmod(f.fileno(), 0o444)
        os.fsync(f.fileno())
    os.replace(f.name, path)
    sync(path.parent)


def load(path, root):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
            and stat.S_IMODE(st.st_mode) == 0o444, "unprotected generation register")
    r = json.loads(path.read_bytes())
    s = root.stat()
    require(r["protocol"] == 3 and (r["name"], r["dev"], r["ino"]) == (root.name, s.st_dev, s.st_ino)
            and stat.S_IMODE(s.st_mode) == 0o700, "not the current data generation")
    return r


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


def snapshot(root, uid, *others):
    inactive(uid, *others)
    entries = inventory(root, uid)
    require(entries and not {Path(".restore-quarantine"), Path(".upgrade-incomplete")} & entries.keys(),
            "quarantined, incomplete or empty source")
    released(root, entries)
    import runpy
    shared = Path(__file__).resolve().parents[1] / "server/app/core/generation.py"
    value = runpy.run_path(str(shared))["fingerprint"](root)
    require(entries == inventory(root, uid), "source changed")
    inactive(uid, *others)
    return value, entries


def preflight(root, entries, uid):
    """Never parse a service-owned SQLite file as the custodian or mutate the source."""
    import subprocess
    needed = sum(row[2] + 4096 for row in entries.values()) + 64 * 1024 ** 2
    require(shutil.disk_usage(root.parent).free >= needed, "insufficient space")
    scratch = tempfile.TemporaryDirectory(dir=root.parent)
    with scratch as temp:
        review = Path(temp) / "review"
        review.mkdir(mode=0o700)
        for rel, (_, mode, _, _) in entries.items():
            if stat.S_ISDIR(mode) or not rel.name.lower().endswith((".sqlite3", ".sqlite", ".db",
                                                                    "-wal", "-journal")):
                continue
            dest = review / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / rel, dest)
        for item in [*review.rglob("*"), review]:
            os.chown(item, uid, uid)
        build = Path(__file__).resolve().parents[1] / "server"
        subprocess.run([sys.executable, "-IB", "-c", """
import os, sys, sqlite3, json, encodings.utf_8, urllib.parse
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from app.core.writer import check_cold_members, check_cold_writers
uid = int(sys.argv[3])
os.chroot(sys.argv[2])
os.chdir("/")
os.setgroups([])
os.setgid(uid)
os.setuid(uid)
check_cold_members(Path("/"))
check_cold_writers(Path("/"))
""", str(build), str(review), str(uid)], timeout=300, check=True, env={"LANG": "C.UTF-8"})


def seal(root, expected=None):
    """First enrollment requires an independently retained fingerprint. Never re-enroll."""
    with custody(root) as register:
        s = root.stat()
        if not os.path.lexists(register):
            require(expected and s.st_uid and stat.S_IMODE(s.st_mode) == 0o700,
                    "expected private source and original fingerprint")
            value, entries = snapshot(root, s.st_uid)
            require(value == expected and not any(rel.name.startswith(USED) for rel in entries) and
                    (MARK not in entries or (root / MARK).read_text().startswith(("fresh-", "cold-v1 "))),
                    "unknown or previously managed source")
            preflight(root, entries, s.st_uid)
            r = {"protocol": 3, "generation": 0, "point": 0, "name": root.name, "dev": s.st_dev, "ino": s.st_ino,
                     "uid": s.st_uid, "gid": s.st_gid, "retired": [], "phase": "sealing", "fingerprint": value}
            publish(register, r)
        else:
            r = load(register, root)
            if r["phase"] == "sealed":
                require(s.st_uid == 0 and snapshot(root, r["uid"])[0] == r["fingerprint"], "stale checkpoint")
                return r
            if r["phase"] == "live":
                require(s.st_uid in (0, r["uid"]), "wrong writer")
                value, entries = snapshot(root, r["uid"])
                require((root / MARK).read_text() == marker(r), "generation changed")
                if value != r["fingerprint"]:
                    require(Path(USED + r["ticket"]) in entries, "unattributed changes")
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
    return "cold-v3 {} {} {} {}".format(r["uid"], r["dev"], r["ino"], r["generation"])


def activate(root):
    with custody(root) as register:
        r = load(register, root)
        require(r["generation"] > 0 and r["phase"] in ("sealed", "live"), "cannot activate legacy data")
        require(root.stat().st_uid == 0 and (root / MARK).read_text() == marker(r), "already open or wrong marker")
        require(snapshot(root, r["uid"], *r["retired"])[0] == r["fingerprint"], "not the latest checkpoint")
        r.update(phase="live", ticket=secrets.token_hex(16))
        publish(register, r)
        os.chown(root, r["uid"], r["gid"])
        sync(root)


def stage(source, target, new_uid, new_gid):
    with custody(source) as register:
        trusted(target)
        require(target.parent == source.parent and target.name != CURRENT, "use sibling generations")
        r = load(register, source)
        require(r["phase"] == "sealed" and source.stat().st_uid == 0, "seal current source first")
        old_uid = r["uid"]
        retired = [*r["retired"], old_uid]
        require(0 < new_uid < 2**32 - 1 and new_uid not in retired and 0 < new_gid < 2**32 - 1,
                "new dedicated non-root identities required")
        require(not os.path.lexists(target), "new independent path required")
        value, entries = snapshot(source, old_uid, new_uid, *r["retired"])
        require(value == r["fingerprint"] and Path(".check-member-grants") not in entries,
                "not the latest verified checkpoint")
        needed = sum(item[2] + 4096 for item in entries.values()) + 64 * 1024 ** 2
        require(shutil.disk_usage(target.parent).free >= needed, "insufficient space")

        preflight(source, entries, new_uid)
        target.mkdir(mode=0o700)
        pending = target / ".upgrade-incomplete"
        pending.touch(mode=0o600, exist_ok=False)
        sync(target)
        sync(target.parent)
        dirs = []
        for rel, (_, mode, _, _) in entries.items():
            if rel in {MARK, Path(".ivyea-writer.lock")} or rel.name.startswith(USED) and len(rel.parts) == 1:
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
        current = {"protocol": 3, "generation": r["generation"] + 1, "point": r["point"] + 1,
                       "name": target.name, "uid": new_uid, "gid": new_gid, "retired": retired, "dev": st.st_dev,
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
        require(snapshot(source, old_uid, new_uid)[0] == value, "source changed")
        pending.unlink()
        sync(target)
        current["fingerprint"] = snapshot(target, new_uid, *retired)[0]
        publish(register, current)
        return len(entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for command in ("fingerprint", "enroll", "seal", "stage", "activate"):
        sub = commands.add_parser(command)
        sub.add_argument("source", type=Path)
        if command == "enroll":
            sub.add_argument("--expected", required=True)
        if command == "stage":
            sub.add_argument("target", type=Path)
            sub.add_argument("--uid", type=int, required=True)
            sub.add_argument("--gid", type=int, required=True)
    args = parser.parse_args()
    if args.action == "fingerprint":
        with custody(args.source):
            print(snapshot(args.source, args.source.stat().st_uid)[0])
    elif args.action == "stage":
        print("Verified cold inventory:", stage(args.source, args.target, args.uid, args.gid))
    elif args.action == "activate":
        activate(args.source)
    else:
        print("Sealed point:", seal(args.source, getattr(args, "expected", None))["point"])
