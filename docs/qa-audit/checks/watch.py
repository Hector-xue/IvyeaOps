"""Join evidence against the previous reviewed observations. Never refresh them in CI."""

from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from gate import require, compare, inventory
from matrix import scrub

HERE = Path(__file__).resolve().parent


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def graph(source):
    graph = defaultdict(set)
    for f, relative in source["modules"]:
        target = os.path.normpath(os.path.join(os.path.dirname(f), relative))
        candidates = [
            target + x for x in ("", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.tsx", "/index.js", "/index.jsx")
        ]
        found = next((p for p in candidates if Path(p).is_file()), None)
        if found:
            graph[f].add(found)
    queue = []
    index = {}
    low = {}
    components = []
    on_stack = set()

    def visit(f):
        index[f] = low[f] = len(index)
        queue.append(f)
        on_stack.add(f)
        for g in sorted(graph.get(f, ())):
            if g not in index:
                visit(g)
                low[f] = min(low[f], low[g])
            elif g in on_stack:
                low[f] = min(low[f], index[g])
        if low[f] == index[f]:
            members = []
            while True:
                g = queue.pop()
                members.append(g)
                on_stack.remove(g)
                if f == g:
                    break
            if len(members) > 1 or f in graph.get(f, ()):
                components.append(sorted(members))

    for f in sorted(graph):
        if f not in index:
            visit(f)
    return {"relative_edges": sum(map(len, graph.values())), "components": components}


def static(p):
    client = load(p / "client.json")
    findings = graph(client)
    locations = []
    for prefix in ["client/src", "server/app"]:
        for path in sorted(Path(prefix).rglob("*")):
            if path.suffix not in (".ts", ".tsx", ".js", ".jsx", ".py") or "tests" in path.parts:
                continue
            for n, row in enumerate(path.read_text(encoding="utf8").splitlines(), 1):
                match = re.search(r"\b(TODO|FIXME|HACK)\b", row)
                if match:
                    locations.append([str(path), n, match[1]])
    findings["markers"] = locations
    (p / "static.json").write_text(json.dumps(findings, ensure_ascii=False, indent=1))
    compare(load(HERE / "inventory.json"), inventory(p))
    data = load(p / "journey.json")
    require(
        {r["id"] for r in data} == {r["id"] for r in load(HERE.parent / "evidence/journey.json")},
        "business flow set changed",
    )
    require(all(r["status"] == "PASS" for r in data), "incomplete or failed business flow")


def server(p):
    expected = set()
    with (HERE.parent / "evidence/tests.csv").open(encoding="utf-8-sig") as h:
        for r in csv.DictReader(h):
            if r["kind"] in ("pytest-compat", "pytest-native") and not r["entry"].startswith("::"):
                expected.add(r["entry"])
    actual = {
        scrub(t.get("classname", "") + "::" + t.get("name", "")) for t in ET.parse(p / "all.xml").findall(".//testcase")
    }
    calls = set()
    for line in (p / "api.ndjson").read_text().splitlines():
        method, path, code, test = json.loads(line)
        if test.startswith("tests/") and code and (code[0] == 101 or 200 <= code[0] < 300):
            calls.add(method + " " + path)
    baseline = load(HERE / "http-baseline.json")
    diff = {
        "removed": sorted(expected - actual),
        "added": sorted(actual - expected),
        "lost_responses": sorted(set(baseline) - calls),
    }
    (p / "coverage-change.json").write_text(json.dumps(diff, indent=1))
    print({k: len(v) for k, v in diff.items()})
    require(
        expected and actual and baseline and not diff["removed"] and not diff["lost_responses"],
        "previously exercised tests or endpoints missing",
    )


def trends(folders):
    history = defaultdict(list)
    for d in folders:
        with (d / "tests.csv").open(encoding="utf-8-sig") as h:
            current = {r["id"]: r["status"] for r in csv.DictReader(h)}
        for uid in set(history) | set(current):
            history[uid].append(current.get(uid, "MISSING"))
    totals = Counter()
    for uid, states in sorted(history.items()):
        if len(states) < 2:
            continue
        issue = (
            "lost"
            if states[-1] == "MISSING" or states[-2] == "PASS" and states[-1] != "PASS"
            else "repeatedly incomplete"
            if all(s in ("BLOCKED", "NOT TESTED", "PARTIAL") for s in states)
            else "mixed outcomes"
            if {"PASS", "FAIL"} <= set(states)
            else ""
        )
        if issue:
            print(uid, issue, states)
            totals[issue] += 1
    print(totals)
    require(not totals["lost"], "lost test or prior pass")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["audit", "server", "trends"])
    p.add_argument("dirs", type=Path, nargs="+")
    a = p.parse_args()
    if a.mode == "trends":
        require(len(a.dirs) > 1, "need two snapshots")
        trends(a.dirs)
    elif a.mode == "audit":
        static(a.dirs[0])
    else:
        server(a.dirs[0])
