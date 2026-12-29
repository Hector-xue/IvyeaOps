"""Produce public CI artifacts from synthetic jobs. Raw stdout, exceptions and XML stay on the runner."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
import re
import shutil
import xml.etree.ElementTree as ET


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_name(name):
    name = name.partition("[")[0]
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.:-]{0,200}", name) else "case"


def summarize(root, dest, group):
    dest.mkdir(parents=True, exist_ok=True)
    result = {"group": group, "junit": {}, "cases": {}, "events": {}, "captures": {}}

    def local(f):
        if f.is_symlink() or root.resolve() not in f.resolve().parents:
            raise ValueError("artifact not in isolated directory")
        return f

    for name in ("backend.xml", "app.xml", "metrics.xml", "skills.xml", "all.xml", "browser/harness.xml",
                 "downloads/junit.xml", "custody.xml"):
        f = root / name
        if not f.exists():
            continue
        tests = ET.parse(local(f)).findall(".//testcase")
        counts = Counter()
        records = []
        for t in tests:
            label = t.get("classname", "") + "::" + t.get("name", "")
            state = next((s for s in ("error", "failure", "skipped") if t.find(s) is not None), "passed")
            counts[state] += 1
            reason = ""
            if state != "passed":
                text = t.find(state).text or ""
                reason = next(
                    (
                        s
                        for s in (
                            "AssertionError",
                            "ImportError",
                            "ModuleNotFoundError",
                            "TimeoutError",
                            "KeyError",
                            "RuntimeError",
                            "FileNotFoundError",
                            "ValueError",
                            "TypeError",
                            "AttributeError",
                            "OperationalError",
                        )
                        if s in text
                    ),
                    state,
                )
            records.append([digest(label.encode())[:20], safe_name(label), state, reason])
        result["junit"][name] = {"counts": dict(counts), "records": records}
    if (root / "history.json").exists():
        trials = json.loads(local(root / "history.json").read_text())["runs"][0]["trials"]
        result["history"] = dict(Counter(
            (safe_name(t["history"]) + "." + safe_name(t["mode"]) + "." + safe_name(t["status"])) for t in trials
        ))
    for name in ("inputs.json", "cases.json", "journey.json", "ui/cases.json", "ui/diagnostics/fixture-cases.json",
                 "downloads/results.json"):
        f = root / name
        if not f.exists():
            continue
        rows = json.loads(local(f).read_text(encoding="utf8"))
        result["cases"][name] = [
            [
                safe_name(r["id"]),
                r["status"]
                if r["status"] in ("PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT TESTED", "NOT APPLICABLE")
                else "INVALID",
            ]
            for r in rows
        ]
    for name in (
        "log.txt",
        "diff.txt",
        "browser/browser.ndjson",
        "browser/harness.txt",
        "backend.log",
        "app.log",
        "console.log",
    ):
        f = root / name
        if not f.exists():
            continue
        raw = local(f).read_bytes()
        text = raw.decode("utf8", "replace")
        markers = (
            "ImportError",
            "ModuleNotFoundError",
            "Traceback",
            "AssertionError",
            "PermissionError",
            "TypeError",
            "TimeoutError",
            "ValueError",
            "OperationalError",
            "FileNotFoundError",
            "resolve client contracts",
            "incomplete or failed business flow",
            "tool test failure",
            "missing automated test changes",
            "All checks passed",
            "audit_log",
            "missing audit event",
            "Four in-memory mutations detected",
            "workflow",
            "failed",
            "passed",
            "skipped",
            "changed. Review cases",
            "missing tests",
        )
        result["events"][name] = {
            "bytes": len(raw),
            "sha256": digest(raw),
            "markers": {m: text.count(m) for m in markers if m in text},
        }
        if name.endswith(".ndjson"):
            result["browser"] = [
                [safe_name(n), int(code), round(float(secs), 2)]
                for n, code, secs in (json.loads(line) for line in text.splitlines())
            ]
    for name in ("npm.json", "pip.json", "linux.json", "macos.json", "windows.json"):
        f = root / name
        if not f.exists() or not f.stat().st_size:
            continue
        info = json.loads(local(f).read_text(encoding="utf8"))
        if name == "npm.json":
            result["npm"] = {
                s: int(info["metadata"]["vulnerabilities"][s])
                for s in ("low", "moderate", "high", "critical", "total")
                if "metadata" in info
            }
        else:
            packages = info["dependencies"]
            ids = {n["id"] for p in packages for n in p.get("vulns", [])}
            if name == "pip.json":
                result["python_advisories"] = len(ids)
            # Only publish advisory identifiers, never package origins or raw error text.
            result.setdefault("audits", {})[name] = {
                "packages": len(packages),
                "advisories": len(ids),
                "ids": sorted(n for n in ids if re.fullmatch(
                    r"CVE-[0-9]{4}-[0-9]{4,10}|GHSA-[a-z0-9]{4}(?:-[a-z0-9]{4}){2}|PYSEC-[0-9]{4}-[0-9]+", n)),
                "skipped": sum(bool(p.get("skip_reason")) for p in packages),
            }
    if group == "dependencies" and (root / "risk.json").is_file():
        from dependency_risk import CVE
        receipt = json.loads(local(root / "risk.json").read_text(encoding="utf8"))
        count = sum(a["advisories"] for a in result["audits"].values())
        expected = {"schema": 1, "blocked": 0, "warnings": count, "ids": [CVE] if count else []}
        if receipt != expected:
            raise ValueError("Invalid dependency receipt")
        result["risk"] = expected
    # Only locally rendered offline fixtures. Never publish live, profile, login or arbitrary runner screenshots.
    if group == "browser" and (root / "history/history.jsonl").exists():
        # Retain only scenario identifiers and local source line numbers.
        result["history_ui"] = []
        for line in local(root / "history/history.jsonl").read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            if row["kind"] not in ("playbook", "market") or row["width"] not in (1440, 390):
                raise ValueError("Unknown history browser case")
            result["history_ui"].append({
                "kind": row["kind"], "width": row["width"], "passed": row["status"] == "PASS",
                "checks": len(row["checks"]),
                "lines": [i for i in row.get("lines", []) if type(i) is int and 0 < i < 10000],
            })
    if group in {"browser", "metrics"}:
        for glob in (
            "ui/shots/UI-*.png",
            "ui/diagnostics/*.png",
            "browser/failure-*.png",
            "shots/*.png",
            "ui/shots/ads-*.png",
        ):
            for f in sorted(root.glob(glob)):
                if not re.fullmatch("[a-zA-Z0-9_.-]+", f.name):
                    continue
                raw = local(f).read_bytes()
                if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("not PNG")
                filename = digest(raw)[:20] + ".png"
                shutil.copyfile(f, dest / filename)
                result["captures"][filename] = f.name
    (dest / "results.json").write_text(json.dumps(result, ensure_ascii=True), encoding="utf8")
    print(
        "Public report",
        group,
        {n: v["counts"] for n, v in result["junit"].items()},
        {n: dict(Counter(r[1] for r in rows)) for n, rows in result["cases"].items()},
        "synthetic PNG",
        len(result["captures"]),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("group", choices=("backend", "app", "contracts", "metrics", "browser", "tools", "dependencies"))
    p.add_argument("root", type=Path)
    p.add_argument("dest", type=Path)
    a = p.parse_args()
    summarize(a.root, a.dest, a.group)
