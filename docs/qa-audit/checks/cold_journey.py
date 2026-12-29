"""Custodian for synthetic, isolated Linux contract checks. Never use an installed data path."""

import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys


def main(previous, out, seconds):
    root = Path.cwd()
    deployment, vault = root / "deployment", root / "vault"
    assert __debug__ and sys.platform == "linux" and os.geteuid() == 0
    assert re.fullmatch(r"/ivyea-journey\.[A-Za-z0-9]{8}", str(root))
    assert previous.resolve(strict=True) == root / "previous" and out == root / "evidence"
    assert vault.is_mount() and vault.stat().st_dev != root.stat().st_dev
    assert not any(vault.iterdir()) and not any(out.iterdir())
    assert all(os.readlink(f"/proc/self/ns/{ns}") != os.readlink(f"/proc/1/ns/{ns}") for ns in ("mnt", "net"))
    old, new = deployment / "old", deployment / "active"
    deployment.mkdir(mode=0o711)
    deployment.chmod(0o711)
    a, b = 60313, 60314
    homes = {a: root / "old-home", b: root / "new-home"}
    from importlib.util import module_from_spec, spec_from_file_location

    spec = spec_from_file_location("stage_upgrade", root / "scripts/stage_upgrade.py")
    upgrade = module_from_spec(spec)
    spec.loader.exec_module(upgrade)
    os.environ["IVYEA_OPS_CUSTODY_DIR"] = str(vault)
    upgrade.inactive(a, b)
    for folder, uid in ((old, a), (homes[a], a), (homes[b], b)):
        folder.mkdir(mode=0o700)
        os.chown(folder, uid, uid)
    admin = secrets.token_urlsafe()
    signing = {uid: secrets.token_urlsafe() for uid in homes}
    report = {"status": "FAIL", "stages": [], "vault": "independent tmpfs", "protocol": 4}

    def evidence(name):
        report["stages"].append(name)
        (out / "cold-journey.json").write_text(json.dumps(report) + "\n", encoding="utf-8")
        print("cold journey", name, flush=True)

    def run(stage, uid):
        home = homes[uid]
        data = old if uid == a else new
        server = (root / "previous" if stage == "seed-cold" else root) / "server"
        env = {
            "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(home), "TMPDIR": str(home),
            "IVYEA_OPS_ROOT": str(home), "IVYEA_HOME": str(home / "agent"), "HERMES_HOME": str(home / "hermes"),
            "IVYEA_AGENT_URL": "http://127.0.0.1:9", "IVYEA_AGENT_AUTO_START": "0", "IVYEA_OPS_SKIP_STARTUP_TASKS": "1",
            "IVYEA_OPS_DATA_DIR": str(data), "IVYEA_OPS_SECRET": signing[uid], "ADMIN_PASSWORD": admin,
            "IVYEA_OPS_LOG_FILE": "0", "IVYEA_OPS_ALLOWED_ORIGINS": "http://testserver", "PYTHONUTF8": "1",
            "PYTHONPATH": str(server), "QA_TRACE": str(home / "journey.ndjson"),
        }
        if uid == b:
            env["IVYEA_OPS_CUSTODY_DIR"] = str(vault)
        log = root / (stage + ".log")
        with log.open("xb") as f:
            result = subprocess.run([sys.executable, "-B", str(root / "journey.py"), "_worker", stage, str(home),
                                     str(seconds)], cwd=home, env=env, timeout=600 + seconds, stdout=f,
                                    stderr=subprocess.STDOUT, user=uid, group=uid, extra_groups=[], umask=0o077)
        if result.returncode or stage == "check-cold":
            # Do not print request bodies, identifiers, environment variables, or trace values.
            lines = log.read_text(errors="replace").splitlines()
            for line in lines:
                if match := re.search(r'File ".*/([A-Za-z0-9_]+\.py)", line (\d+)', line):
                    print(stage, match.group(1), match.group(2), flush=True)
                if match := re.match(r"^([A-Za-z]+(?:Error|Exception))\b", line):
                    print(stage, match.group(1), flush=True)
        if result.returncode:
            raise RuntimeError("cold journey failed at " + stage)
        upgrade.inactive(a, b)
        evidence(stage)

    def receipt(home, name):
        p = home / name
        st = p.lstat()
        assert stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == home.stat().st_uid
        return p.read_bytes()

    evidence("isolated")
    run("seed-cold", a)
    tid = receipt(homes[a], "task")
    assert 0 < len(tid) <= 200 and tid.decode().isprintable()
    # Pin the actual released sample before the refusal probe. The lock is
    # transient and may be created by lease(). Every business file must survive.
    def contents():
        return {path: upgrade.digest(old / path) for path, (_, mode, _, _) in upgrade.inventory(old, a).items()
                if stat.S_ISREG(mode) and path != Path(".ivyea-writer.lock")}

    before = contents()
    assert Path("playbook_history.sqlite3") in before and Path("bi.sqlite3") in before
    run("refuse", a)
    assert before == contents() and not (old / ".ivyea-writer").exists()
    value, inventory = upgrade.snapshot(old, a)
    assert upgrade.seal(old, expected=value)["point"] == 0
    assert upgrade.stage(old, new, b, b) == len(inventory)
    assert upgrade.snapshot(old, a, b)[0] == value
    task = homes[b] / "task"
    task.write_bytes(tid)
    os.chown(task, b, b)
    baseline = before[Path("bi.sqlite3")]
    assert upgrade.digest(new / "bi.sqlite3") == baseline
    upgrade.activate(new)
    evidence("enroll-stage-activate")
    run("interrupt", b)
    evidence("legacy-denied-403-and-checked-offline-scoped-import-verified")
    assert upgrade.digest(new / "bi.sqlite3") == baseline
    first = upgrade.seal(new)
    assert first["generation"] == 1 and first["phase"] == "sealed"
    upgrade.activate(new)
    evidence("sealed-restart")
    run("check-cold", b)
    assert upgrade.digest(new / "bi.sqlite3") == baseline
    assert upgrade.snapshot(old, a, b)[0] == value
    second = upgrade.seal(new)
    assert second["phase"] == "sealed" and second["point"] == first["point"] + 1
    upgrade.verify_archive(second)
    for name in ("journey.json", "routes.json", "db.json", "dispatch.json", "reads.json", "perf.json"):
        data = receipt(homes[b], name)
        assert json.loads(data)
        (out / name).write_bytes(data)
    (out / "journey.ndjson").write_bytes(b"".join(receipt(h, "journey.ndjson") for h in homes.values()))
    cases = json.loads((out / "journey.json").read_bytes())
    for case in cases:
        if case["status"] != "PASS" and re.fullmatch(r"FLOW-[A-Z]+", case["id"]):
            print("failed", case["id"], flush=True)
    assert cases and all(case["status"] == "PASS" for case in cases)
    report["status"] = "PASS"
    evidence("sealed-and-verified")
