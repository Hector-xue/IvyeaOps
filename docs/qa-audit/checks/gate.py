"""Quality policy. A run with no evidence must not pass."""

from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent


def require(ok, message):
    if not ok:
        raise ValueError(message)


def baseline(kind, field):
    import csv

    with (HERE.parent / "evidence/tests.csv").open(encoding="utf-8-sig") as h:
        return {r[field] for r in csv.DictReader(h) if r["kind"] == kind}


# Stable baseline for Linux-only first enrollment. Parameter variations are independent cases.
CUSTODY = {
    "test_root_first_enrollment_and_admission",
    "test_refuse_invalid_service_source_or_changed_pin",
    "test_reject_pending_writes_before_copy",
    "test_recheck_source_after_archiving",
    *(f"test_refuse_markers[{name}]" for name in (
        ".ivyea-writer", ".ivyea-current", ".ivyea-writer.lock", ".ivyea-admitted-prior",
        ".check-member-grants", ".upgrade-incomplete", ".restore-quarantine", ".enrollment-heads",
    )),
    *(f"test_refuse_existing_control[{name}]" for name in (
        "current", "protected", "anchor", "ledger", "prior-ticket", "prior-archive",
    )),
}


def junit(file, platform=False):
    root = ET.parse(file).getroot()
    tests = root.findall(".//testcase")
    for suite in [root, *root.findall(".//testsuite")]:
        if "tests" in suite.attrib:
            require(int(suite.attrib["tests"]) == len(suite.findall(".//testcase")), "incomplete JUnit")
    kind = {"app.xml": "pytest-api", "harness.xml": "pytest-harness", "skills.xml": "pytest-skillfinal"}.get(Path(file).name)
    if kind:
        from matrix import scrub
        expected = baseline(kind, "entry")
        actual = {scrub(t.get("classname", "") + "::" + t.get("name", "")) for t in tests}
        require(expected and expected <= actual, f"{kind} missing {len(expected - actual)} cases")
    require(tests, "empty suite")
    if Path(file).name == "custody.xml":
        names = [t.get("name") for t in tests]
        require(CUSTODY <= set(names) and len(names) == len(set(names))
                and all(t.get("classname", "").split(".")[-1] == "test_stage_root" for t in tests),
                "missing or duplicated first enrollment checks")
    for t in tests:
        name = t.get("classname", "") + "::" + t.get("name", "")
        if t.find("skipped") is not None and platform:
            # Only platform specific checks also required on the dedicated Linux job.
            skip = t.find("skipped").get("message", "")
            reasons = {
                "data_gateway": ("Chromium",),
                "desk_agent": ("未检出配套的 IvyeaAgent",),
                "deliverable": ("这台机器没有 chrome",),
                "web_snapshot": ("没有 Chrome",),
                "token_usage_accounting": ("本机没有 zstd 命令",),
                "agent_backends": ("shebang",),
                "cli_accounts": ("shebang", "POSIX"),
                "custom_cli": ("假命令行是 sh 脚本",),
                "limit_resume": ("shebang",),
                "secrets_at_rest": ("POSIX",),
                "bots_triggers_git": ("这台机器没有 ffmpeg",),
                "agent_hub_chat": ("no echo binary",),
            }
            if any(
                re.search(r"test_" + key + r"([.:]|$)", name) and any(msg in skip for msg in choices)
                for key, choices in reasons.items()
            ):
                print("Deferred to mandatory Linux suite:", name)
                continue
        require(all(t.find(k) is None for k in ["error", "failure", "skipped"]), name)
    print("JUnit entries", len(tests))


def compare(base, observed):
    for key, expected in base.items():
        got = observed[key]
        require(got, key + " empty")
        left = set(expected) - set(got)
        right = set(got) - set(expected)
        require(
            not (left or right),
            f"{key} changed. Review cases and update inventory. Missing {sorted(left)[:10]} new {sorted(right)[:10]}",
        )


def client(manifest, routes):
    data = json.loads(Path(manifest).read_text())
    routes = json.loads(Path(routes).read_text())
    patterns = {}
    for m, p, *_ in routes:
        literal = re.sub(r"\{[^}:]+:path\}", "WILDCARD", p)
        literal = re.sub(r"\{[^}]+\}", "PARAMETER", literal)
        patterns.setdefault(m, []).append(
            re.compile(re.escape(literal).replace("WILDCARD", ".*").replace("PARAMETER", "[^/]+"))
        )
    normalized = {(m, re.sub(r"\{[^}]+\}", "{}", p)) for m, p, *_ in routes}
    bad = []
    for file, line, method, p in data["calls"]:
        # Ignore only suffixes that can vary with a URL query, not path components.
        possible = [p]
        if p.endswith("{}") and not p.endswith("/{}"):
            possible.append(p[:-2])
        if any(
            (method, path) in normalized or any(rx.fullmatch(path) for rx in patterns.get(method, ()))
            for path in possible
        ):
            continue
        if "{}" in p:
            # Dynamic actions can resolve to a small set of literal endpoints.
            action = re.compile(re.escape(p).replace(re.escape("{}"), "[^/]+"))
            if any(m == method and action.fullmatch(q) for m, q in normalized):
                continue
        bad.append([file, line, method, p])
    return bad


def changes(base):
    if not base or not base.strip("0"):
        return

    def git(*a):
        return subprocess.check_output(["git", *a], text=True).splitlines()

    paths = git("diff", "--name-only", base, "HEAD")
    active = [
        p
        for p in paths
        if p.startswith(("server/app/", "client/src/", "server/tools/", "skills/", "scripts/")) and "/tests/" not in p
    ]
    for p in active:
        require(
            any(
                t.startswith(
                    (
                        "server/tests/",
                        "server/app/tests/",
                        "client/harness/test",
                        "client/e2e/",
                        "docs/qa-audit/metrics/",
                        "docs/qa-audit/tools/",
                        "docs/qa-audit/ui/",
                        "docs/qa-audit/checks/",
                        "skills/amazon/",
                    )
                )
                and (
                    "/tests/" in t
                    or t.startswith(("client/e2e/", "client/harness/test", "docs/qa-audit/"))
                    and t.endswith((".py", ".mjs", ".cjs"))
                )
                and t != p
                for t in git("diff", "--diff-filter=AM", "--name-only", base, "HEAD")
            ),
            "missing automated test changes: " + p,
        )
        break
    if active:
        require(
            "docs/qa-audit/COVERAGE.md" in paths,
            "document changed workflows, test IDs and result evidence in COVERAGE.md",
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=["junit", "contracts", "tools", "changes", "cases"])
    parser.add_argument("file")
    parser.add_argument("--platform", action="store_true")
    args = parser.parse_args()
    p = Path(args.file)
    if args.kind == "junit":
        junit(p, args.platform)
    elif args.kind == "changes":
        changes(args.file)
    elif args.kind == "contracts":
        failures = client(p / "client.json", p / "routes.json")
        print("Static client contract mismatches", failures)
        live = [
            x
            for x in failures
            if x[0] != "client/src/api/agents.ts"
            or "agent-sessions" not in x[3]
            and "agent-chat" not in x[3]
            and not x[3].endswith("/agents/rediscover")
        ]
        require(not live, "resolve client contracts")
        # Retired adapters still appear in the static evidence. Block renewed imports.
        for f in Path("client/src").rglob("*"):
            if f.suffix in (".ts", ".tsx", ".js", ".jsx") and "/api/agents" in f.read_text():
                for imported in re.findall(
                    r'import\s*\{([^}]*)\}\s*from\s*["\'][^"\']*/api/agents["\']', f.read_text()
                ):
                    require(
                        {t.strip() for t in imported.split(",") if t.strip()} <= {"fetchAgents", "type AgentInfo"},
                        str(f),
                    )
        compare(json.loads((HERE / "inventory.json").read_text()), inventory(p))
    else:
        data = json.loads(p.read_text())
        require(bool(data) and len(data) == len({x["id"] for x in data}), "empty/duplicate IDs")
        if p.name == "inputs.json":
            require(baseline("input", "id") <= {r["id"] for r in data}, "missing API cases")
        if p.name == "cases.json" and p.parent.name != "ui" and args.kind == "cases":
            require(baseline("data", "id") <= {r["id"] for r in data}, "missing metric cases")
        if args.kind == "tools":
            base = json.loads((HERE.parent / "tools" / "results.json").read_text())
            observed = {x["id"]: x["status"] for x in data}
            compare({"tools": base}, {"tools": observed})
            for uid, record in base.items():
                if record["status"] == "PASS":
                    require(observed[uid] == "PASS", uid)
            for row in data:
                require(row["status"] in {"PASS", "PARTIAL", "FAIL"} and row.get("actual"), row["id"])
                if row["kind"] == "tool":
                    require("params" in base[row["id"]] and "required" in base[row["id"]], row["id"])
            # Live external readiness is a separate release decision.
            require(not any(x["status"] == "FAIL" for x in data), "tool test failure")
        else:
            require(all(x["status"] == "PASS" for x in data), "incomplete/failed required case")


def inventory(p):
    import ast

    routes = json.loads((p / "routes.json").read_text())
    entries = json.loads((p / "client.json").read_text())["entries"]
    groups = {
        "API": [m + " " + path for m, path, *_ in routes],
        "UI": [x[1] + ":" + x[4] for x in entries if x[0] == "route"],
        "skills": [str(x) for x in Path("skills").rglob("SKILL.md")],
        "tasks": [],
        "tables": [],
    }
    for f in Path("server/app").rglob("*.py"):
        if "tests" in f.parts:
            continue
        text = f.read_text(encoding="utf8")
        groups["tables"].extend(
            x.lower()
            for x in re.findall(r"create\s+table\s+(?:if\s+not\s+exists\s+)?(?!if\b)[\x60\x22\[]?(\w+)", text, re.I)
        )
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and re.search(
                r"(?:_loop$|^loop$|^run_|^tick$|^recover_|^schedule$|^start_background)", node.name
            ):
                groups["tasks"].append(f.as_posix() + "#" + node.name)
    groups["ci"] = [f.name for f in Path(".github/workflows").glob("*.yml")]
    return {k: sorted(set(v)) for k, v in groups.items()}


if __name__ == "__main__":
    main()
