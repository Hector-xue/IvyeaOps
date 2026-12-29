"""跨版历史保全。仓库根运行 history_upgrade.py 新结果目录 --previous 上一正式版归档根目录。

两个合成用户均使用同一对旧 ID。经真实路由函数、服务、备份工具与 SQLite，
不接入外部账号。只在额外的临时还原副本上模拟旧版覆盖写入。
"""
from __future__ import annotations

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit

STAMP = 1700000000000
USERS = (101, 202)
STAGES = (
    ("seed", "old", "original"),
    ("upgrade", "new", "upgraded"),
    ("restart", "new", "upgraded"),
    ("old-reader", "old", "readonly"),
    ("old-writer", "old", "disposable"),
    ("restored", "new", "recovered"),
)


def sample(kind, uid, index):
    title = ("desk lamp", "book shelf", "office chair")[index]
    row = {
        "id": (str(STAMP), "legacy-ref", "")[index], "mode": "keyword", "query": title,
        "marketplace": "US", "provider": "test", "data_source": "sellersprite",
        "elapsed_s": 2.25, "ts": STAMP + index, "report": f"{kind} · 用户 {uid}\n{title} 🧪",
    }
    if kind == "playbook":
        row.update(price="21.50", cost="10")
    return row


def file_path(path):
    text = os.fsdecode(path)
    return Path(unquote(urlsplit(text).path) if text.startswith("file:") else text).resolve()


def worker(stage, server):
    root = Path.cwd().resolve()
    data = Path(os.environ["IVYEA_OPS_DATA_DIR"])
    assert root.name.startswith("qa-history-upgrade-") and root == Path(os.environ["IVYEA_OPS_ROOT"])
    assert data == root / next(name for key, _, name in STAGES if stage == key)

    def offline(event, args):
        if event == "socket.__new__" and args[1] == socket.AF_UNIX:
            return
        if event.startswith("socket.") or event in {"subprocess.Popen", "os.system"}:
            raise PermissionError("offline QA")
        if event == "sqlite3.connect" and not file_path(args[0]).is_relative_to(root):
            raise PermissionError("unexpected DB")
        if event == "open" and not isinstance(args[0], int) and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
            if not file_path(args[0]).is_relative_to(root):
                raise PermissionError("unexpected write")

    sys.addaudithook(offline)
    sys.path.insert(0, str(server))
    import dotenv

    dotenv.load_dotenv = lambda *a, **kw: False
    from app.core import backup
    from app.core.config import settings
    from app.core.security import current_user
    from app.routers import market, playbook

    assert settings.data_dir == data
    assert all(Path(m.__file__).resolve().is_relative_to(server) for m in (market, playbook, market.svc, playbook.svc, backup))
    result = {"stage": stage, "cases": []}
    if stage == "old-reader":
        # 旧代码的建表检查仍执行，底层所有连接强制只读，不能借重开做隐式写入。
        connect = sqlite3.connect

        def readonly(path, *args, **kwargs):
            kwargs["uri"] = True
            return connect(file_path(path).as_uri() + "?mode=ro", *args, **kwargs)

        sqlite3.connect = readonly

    def snapshot(source, *copies):
        archive = backup.create(root / "snapshots", data_dir=source)
        check = backup.inspect(archive)
        assert check["ok"]
        paths = {e["path"] for e in check["manifest"]["entries"]}
        assert {f"db/users/{uid}/{kind}_history.sqlite3" for uid in USERS for kind in ("market", "playbook")} <= paths
        for dest in copies:
            assert not dest.exists()
            dry = backup.restore(archive, data_dir=dest)
            assert dry["ok"] and dry["restored"] == 0 and not dry["will_overwrite"] and not dest.exists()
            restored = backup.restore(archive, dry_run=False, data_dir=dest)
            assert restored["ok"] and restored["restored"] == len(paths)
        result.setdefault("snapshots", []).append({
            "databases": len([p for p in paths if p.endswith("_history.sqlite3")]),
            "copies": [d.name for d in copies], "sha256": sha256(archive.read_bytes()).hexdigest(),
        })

    if stage == "upgrade":
        snapshot(root / "original", data)

    def exercise(kind, route, uid):
        table = kind + "_history"
        path = data / "users" / str(uid) / (table + ".sqlite3")
        assert path == Path(route.svc.history_db_path())
        email = f"u{uid}@example.invalid"

        def post(row, **extra):
            return route.add_history(route.HistoryEntryIn(**row, **extra), _user=email)

        def verify(expected):
            rows = route.get_history(_user=email)
            assert len(rows) == len(expected)
            assert [r["id"] for r in rows] == [e["id"] for e in reversed(expected)]
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
                assert conn.execute("PRAGMA quick_check").fetchone() == ("ok",)
                conn.row_factory = sqlite3.Row
                raw = conn.execute(f"SELECT * FROM {table} ORDER BY ts").fetchall()
                assert len(raw) == len(expected)
                for actual, record, wanted in zip(reversed(rows), raw, expected):
                    assert all(actual[k] == record[k] == value for k, value in wanted.items())
            return rows

        legacy, custom, new = [sample(kind, uid, i) for i in range(3)]
        case = {"module": kind, "user": uid}
        if stage == "seed":
            assert not path.exists()
            for item in (legacy, custom):
                assert post(item)["id"] == item["id"]
            verify([legacy, custom])
            case.update(rows=2, ids=[legacy["id"], custom["id"]])
            return case

        assert path.is_file()
        if stage == "upgrade":
            old = verify([legacy, custom])
            current_version = old[-1]["version"]
            assert current_version
            add = post(new)
            assert add["status"] == "created" and add["id"] and add["id"] != str(new["ts"])
            case.update(id=add["id"], version=add["version"])
            update = post(dict(legacy, report=legacy["report"] + " · 修订"), expected_version=current_version)
            assert update["status"] == "updated" and update["id"] == legacy["id"]
            assert update["version"] != current_version
            case["edited_version"] = update["version"]
        else:
            previous = json.loads((root / "upgrade.json").read_text(encoding="utf-8"))
            original = next(item for item in previous["cases"] if item["module"] == kind and item["user"] == uid)
            case.update(id=original["id"], version=original["version"], edited_version=original["edited_version"])
        legacy["report"] += " · 修订"
        fresh = dict(new, id=case["id"])
        rows = verify([legacy, custom, fresh])
        case["rows"] = len(rows)
        if stage in ("restart", "restored", "upgrade"):
            assert rows[0]["version"] == case["version"] and rows[-1]["version"] == case["edited_version"]
            retry = post(new)
            assert retry["status"] == "replayed" and retry["id"] == fresh["id"]
            verify([legacy, custom, fresh])
            case["retry"] = retry["status"]
        if stage == "old-writer":
            assert data == root / "disposable"
            replacement = dict(fresh, report="旧写端覆盖演练")
            for operation in (lambda: post(replacement),
                              lambda: route.svc.delete_history(fresh["id"]),
                              route.svc.clear_history):
                try:
                    operation()
                except sqlite3.OperationalError as exc:
                    assert "no such function: ivyea_history_v2" in str(exc), exc
                else:
                    raise AssertionError("legacy writer accepted")
                verify([legacy, custom, fresh])
            case["rollback_write"] = "BLOCKED: replace, delete and clear"
        return case

    for uid in USERS:
        token = current_user.set({"id": uid, "role": "user", "email": f"u{uid}@example.invalid"})
        try:
            for kind, route in (("playbook", playbook), ("market", market)):
                result["cases"].append(exercise(kind, route, uid))
        finally:
            current_user.reset(token)
    if stage == "upgrade":
        snapshot(data, root / "readonly", root / "disposable", root / "recovered")
    (root / (stage + ".json")).write_text(json.dumps(result), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--previous", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    servers = {"old": (args.previous / "server").resolve(strict=True), "new": Path("server").resolve(strict=True)}
    assert servers["old"] != servers["new"]
    report = {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version, "stages": []}
    with (args.out / "history-upgrade.json").open("x", encoding="utf-8") as receipt, tempfile.TemporaryDirectory(
            prefix="qa-history-upgrade-") as td:
        root = Path(td).resolve()
        try:
            for stage, version, name in STAGES:
                print("history upgrade", stage, flush=True)
                env = {
                    "PATH": os.defpath, "HOME": td, "TMPDIR": td, "LANG": "C.UTF-8",
                    "IVYEA_OPS_ROOT": td, "IVYEA_OPS_DATA_DIR": str(root / name),
                    "IVYEA_AGENT_AUTO_START": "0", "IVYEA_OPS_SKIP_STARTUP_TASKS": "1",
                    "IVYEA_HOME": td + "/agent", "HERMES_HOME": td + "/hermes",
                }
                subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--worker", stage, str(servers[version])],
                               cwd=root, env=env, check=True, timeout=100)
                result = json.loads((root / (stage + ".json")).read_text(encoding="utf-8"))
                assert len(result["cases"]) == 4
                report["stages"].append(result)
            from history_overlap import overlap
            overlap(servers, args.out)
            report["status"] = "PASS"
        finally:
            report.setdefault("status", "FAIL")
            json.dump(report, receipt, ensure_ascii=False, indent=2)
            receipt.write("\n")


if __name__ == "__main__":
    if sys.flags.optimize:
        sys.exit("请启用断言")
    if sys.argv[1:2] == ["--worker"]:
        worker(sys.argv[2], Path(sys.argv[3]))
    else:
        main()
