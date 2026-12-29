"""Inject real source faults only into a disposable copy and check the exit code."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from gate import client, junit, require

ROOT = Path(__file__).resolve().parents[3]
if sys.flags.optimize:
    raise SystemExit("assertions disabled")


def main():
    with tempfile.TemporaryDirectory(prefix="ops-fault-") as td:
        d = Path(td)
        for src in ["app/core", "app/services/bi"]:
            shutil.copytree(ROOT / "server" / src, d / src, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        source = d / "app/services/bi/query.py"
        old = source.read_text()
        target = 'acos=_div(g("spend"), g("ad_sales_amount"))'
        require(old.count(target) == 1, "update mutation site")
        code = """from app.services.bi.query import derive
r=derive(dict(spend=20,amount=200,ad_sales_amount=80))
print(r['acos'],r['tacos'])
assert (r['acos'], r['tacos']) == (0.25,0.1)
"""
        for mode in ["clean", "mutant", "restored"]:
            source.write_text(
                old.replace(target, target.replace("ad_sales_amount", "amount")) if mode == "mutant" else old
            )
            proc = subprocess.run(
                [sys.executable, "-B", "-c", code],
                cwd=d,
                text=True,
                capture_output=True,
                env={"PATH": os.defpath, "HOME": td, "IVYEA_OPS_ROOT": td, "PYTHONUTF8": "1"},
            )
            print(mode, proc.returncode, proc.stdout.strip())
            if mode == "mutant":
                require(
                    proc.returncode == 1 and "AssertionError" in proc.stderr and proc.stdout.strip() == "0.1 0.1",
                    proc.stderr,
                )
            else:
                require(proc.returncode == 0, proc.stderr)
        x = d / "result.xml"
        for child in ["", "<failure/>", "<skipped/>", "<error/>"]:
            x.write_text("<testsuite><testcase>" + child + "</testcase></testsuite>")
            try:
                junit(x)
                blocked = False
            except ValueError:
                blocked = True
            require(blocked == bool(child), "incorrect junit decision")
            print(child or "passed", "block", blocked)
        calls = d / "calls.json"
        paths = d / "routes.json"
        paths.write_text(json.dumps([["GET", "/api/bi/overview"]]))
        for method in ["GET", "DELETE"]:
            calls.write_text(json.dumps({"calls": [["client", 1, method, "/api/bi/overview"]]}))
            blocked = bool(client(calls, paths))
            print("contract", method, "block", blocked)
            require(blocked == (method == "DELETE"), "incorrect contract decision")


if __name__ == "__main__":
    main()
