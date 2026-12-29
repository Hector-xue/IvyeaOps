"""Bind platform deferrals to passing cases in this attempt's strict Linux suite."""

import json
from pathlib import Path
import sys


def verify_dependencies(data):
    from dependency_risk import CVE

    warnings = 0
    for kind in ("pip", "linux", "macos", "windows"):
        audit = data["audits"][kind + ".json"]
        if (audit["packages"] <= 0 or audit["skipped"] != 0 or audit["ids"] not in ([], [CVE])
                or audit["advisories"] != len(audit["ids"])):
            raise ValueError(f"Incomplete or unreviewed {kind} audit")
        warnings += audit["advisories"]
    if data["group"] != "dependencies" or any(data["npm"][key] for key in ("total", "high", "critical")):
        raise ValueError("Incorrect group or unresolved npm audit")
    if data.get("risk") != {"schema": 1, "blocked": 0, "warnings": warnings, "ids": [CVE] if warnings else []}:
        raise ValueError("Missing or inconsistent risk decision")
    print("Verified dependency receipts, warnings", warnings, data["risk"]["ids"])


def verify(root, attempt):
    names = ["app", *(f"backend-{i}" for i in range(5)),
             *(f"qa-{s}" for s in ("browser", "contracts", "dependencies", "metrics", "tools"))]
    missing = [name for name in names if not (root / f"{name}-{attempt}" / "results.json").is_file()]
    if missing:
        raise ValueError(f"Attempt {attempt} missing receipts {missing}. Re-run the complete candidate together.")

    def load(name, group):
        folder = root / f"{name}-{attempt}"
        summary = json.loads((folder / "results.json").read_text(encoding="utf8"))
        if summary["group"] != group:
            raise ValueError("incorrect suite: " + name)
        return summary

    for suite in ("browser", "contracts", "metrics", "dependencies"):
        data = load("qa-" + suite, suite)
        if suite == "dependencies":
            verify_dependencies(data)
        if suite == "contracts":
            records = data["junit"]["custody.xml"]["records"]
            if len({r[0] for r in records}) < 18 or any(r[2] != "passed" for r in records):
                raise ValueError("unverified Linux first enrollment cases")
    load("app", "app")
    tests = load("qa-tools", "tools")["junit"]["all.xml"]["records"]
    passed = {t[0] for t in tests if t[2] == "passed"}
    if not passed or any(t[2] != "passed" for t in tests):
        raise ValueError("strict Linux case outcomes incomplete")
    for i in range(5):
        rows = load("backend-" + str(i), "backend")["junit"]["backend.xml"]["records"]
        if not rows or any(r[2] not in ("passed", "skipped") for r in rows):
            raise ValueError("invalid platform outcomes")
        deferred = {r[0] for r in rows if r[2] == "skipped"}
        if deferred - passed:
            raise ValueError(f"backend-{i} has {len(deferred - passed)} unverified deferred cases")
        print(f"backend-{i}", len(rows), "deferred and verified on Linux", len(deferred))


if __name__ == "__main__":
    if sys.argv[1] == "--dependencies":
        verify_dependencies(json.loads(Path(sys.argv[2]).read_text(encoding="utf8")))
    else:
        verify(Path(sys.argv[1]), int(sys.argv[2]))
