"""Compile a conservative, joinable audit matrix from measurements, never pass by file name."""

from __future__ import annotations
import argparse
from collections import defaultdict, Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET
from gate import client

QA = Path(__file__).resolve().parents[1]


def load(file):
    return json.loads(file.read_text(encoding="utf8"))


def key(group, *parts):
    return group + "-" + hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:12].upper()


def scrub(text):
    return re.sub(
        r"[\w.+-]+@([\w.-]+\.\w{2,8})\b",
        lambda m: "fixture-" + hashlib.sha256(m[0].encode()).hexdigest()[:8] + "@" + m[1],
        text,
    ).replace("/root/", "$HOME/")


def save_csv(path, data):
    assert data
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]), lineterminator="\n")
        writer.writeheader()
        for r in data:
            vals = {k: scrub(re.sub(r"\s+", " ", str(v)).strip()) for k, v in r.items()}
            writer.writerow({k: "'" + v if v.startswith(("=", "+", "-", "@")) else v for k, v in vals.items()})


def record(uid, kind, entry, dep, expected, actual, status, evidence):
    assert status in {"PASS", "FAIL", "BLOCKED", "PARTIAL", "NOT TESTED", "NOT APPLICABLE"}, status
    return {
        "id": uid,
        "kind": kind,
        "entry": entry,
        "dependency": dep,
        "expected": expected,
        "actual": actual,
        "status": status,
        "evidence": evidence,
    }


def compile_matrix(src, out, base, head, current=False):
    out.mkdir(exist_ok=True, parents=True)
    cases = {}
    surfaces = {}

    def case(row):
        assert row["id"] not in cases, row
        cases[row["id"]] = row

    results = src if current else QA
    for kind, path in [
        ("data", results / "metrics/cases.json"),
        ("agent", results / "tools/cases.json"),
        ("ui", results / "ui/cases.json"),
        ("fixture", results / "ui/fixture-cases.json"),
        ("input", src / "inputs.json"),
        ("journey", src / "recheck/journey.json"),
        ("checks", src / "other.json"),
    ]:
        if not path.is_file():
            raise ValueError(path)
        for x in load(path):
            item = record(
                x["id"],
                x.get("kind", kind),
                x["entry"],
                x["dependency"],
                x["expected"],
                x["actual"],
                x["status"],
                x["evidence"],
            )
            case(item)
            if item["kind"] in ("tool", "skill", "flow", "journey", "business", "system"):
                surfaces[item["id"]] = item
    for f in sorted([*src.glob("*.xml"), *src.glob("browser2/*.xml")]):
        if f.stem in ["img", "tests", "zach", "skills"]:
            continue  # failed first attempts recorded as separate environment evidence
        if f.stem in {"api_partial", "apimore"} and (src / "api.xml").exists():
            continue
        for t in ET.parse(f).findall(".//testcase"):
            name = t.get("classname", "") + "::" + t.get("name", "")
            status = (
                "FAIL"
                if t.find("error") is not None or t.find("failure") is not None
                else "BLOCKED"
                if t.find("skipped") is not None
                else "PASS"
            )
            label = "pytest-" + ("compat" if f.stem == "gw" else "harness" if f.parent.name == "browser2" else f.stem)
            uid = key("T", label, name)
            if f.stem == "gw" and uid in cases:
                assert cases[uid]["status"] in ("BLOCKED", "FAIL")
                del cases[uid]
            detail = (
                "Python 3.9 缺 contextlib.aclosing，采集错误"
                if not current and name == "::tests.test_image_native"
                else status + " " + t.get("time", "?") + "s"
            )
            case(
                record(
                    uid,
                    label,
                    name,
                    "隔离环境 " + f.stem,
                    "原测试断言全部成立",
                    detail,
                    status,
                    "evidence/tests.csv#" + uid,
                )
            )
    node = src / "browser2/browser.ndjson"
    if node.exists():
        for line in node.read_text().splitlines():
            name, code, secs = json.loads(line)
            if name.startswith("harness"):
                continue
            case(
                record(
                    "NODE-" + name,
                    "node",
                    "client/e2e/" + name + ".mjs",
                    "Node 22 / 本地夹具",
                    "脚本中全部断言成立",
                    f"exit {code}, {secs}s",
                    "PASS" if code == 0 else "FAIL",
                    "evidence/browser.ndjson",
                )
            )
    trace = defaultdict(Counter)
    links = defaultdict(set)
    for f in [*src.glob("*.ndjson"), src / "recheck/journey.ndjson"]:
        for line in f.read_text().splitlines():
            method, path, status, test = json.loads(line)
            if not path.startswith("/"):
                continue
            trace[method, path][str(status[0]) if status else "exception"] += 1
            if test:
                links[method, path].add(test)
    save_csv(
        out / "http.csv",
        [
            {"method": m, "path": p, "codes": json.dumps(dict(h)), "cases": " ".join(sorted(links[m, p]))}
            for (m, p), h in sorted(trace.items())
        ],
    )
    dispatch = {(m, p): got for m, p, _, got, _ in load(src / "recheck/dispatch.json")}
    counts = Counter()
    for m, path, file, line, fun, sig, deps in load(src / "recheck/routes.json"):
        uid = key("API", m, path)
        matched = dispatch.get((m, path)) == path
        hit = trace[m, path]
        counts["matched"] += int(matched)
        counts["requested"] += int(bool(hit))
        counts["success"] += int(any(k.startswith("2") or k == "101" for k in hit))
        sign = re.sub(r" at 0x[a-f0-9]+", "", sig)
        actual = ("路由匹配 " if matched else "匹配错误 ") + (str(dict(hit)) if hit else "无 HTTP/WS 调用记录")
        refs = sorted(links[m, path])
        tests = " ".join(refs)
        inspected = [cases[k] for k in refs if k in cases and k.startswith("INPUT-")]
        if inspected:
            actual += " " + inspected[0]["expected"] + " " + inspected[0]["status"]
        item = record(
            uid,
            "api",
            m + " " + path,
            file + ":" + str(line) + " " + ",".join(deps),
            fun + sign,
            actual,
            "PARTIAL" if matched else "FAIL",
            "evidence/dispatch.json " + tests,
        )
        assert uid not in surfaces
        surfaces[uid] = item
    source = load(src / "client.json")
    used = Counter()
    for group, f, n, tag, label, attrs in source["entries"]:
        k = (group, f, tag, label)
        used[k] += 1
        uid = key(group.upper(), *k, used[k])
        ref = f + ":" + str(n)
        if group == "route":
            route = "/" + label.strip("/") if label != "index" else "/"
            aliases = {
                "/skill/*": "/skill/trash",
                "/bots/:id": "/bots/m0000000001",
                "/asin/:asin": "/asin/B0CHAIR001",
                "/*": "/__unknown",
            }
            checks = [
                x
                for x in cases.values()
                if f == "client/src/App.tsx"
                and x["id"].startswith("UI-R")
                and x["entry"].split("?")[0] == aliases.get(route, route)
            ]
            observed = " ".join(x["id"] + " " + x["status"] for x in checks)
            status = "PARTIAL" if checks else "NOT TESTED"
            surfaces[uid] = record(
                uid,
                group,
                label,
                ref,
                "打开 " + str(attrs),
                observed or "独立路由状态未定向验证",
                status,
                "ui/cases.json",
            )
        else:
            surfaces[uid] = record(
                uid,
                group,
                tag + " " + label,
                ref + " " + attrs,
                "交互产生对应状态、提示或导航",
                "静态登记，未建立该声明与操作的逐项追踪",
                "NOT TESTED",
                ref,
            )
    reg = load(QA / "checks/inventory.json")
    db = load(src / "recheck/db.json")
    tables = {
        t: ", ".join(fn for fn, ts in db.items() if t in ts)
        for ts in db.values()
        for t in ts
        if not t.startswith("sqlite_")
    }
    for name in sorted(set(reg["tables"]) | set(tables)):
        uid = key("DB", name)
        surfaces[uid] = record(
            uid,
            "table",
            name,
            tables.get(name, "SQL 声明"),
            "建表、持久化、迁移与读回",
            "临时库 quick_check 通过，未逐列核对" if name in tables else "未观测建表",
            "PARTIAL" if name in tables else "NOT TESTED",
            "evidence/db.json",
        )
    for name in reg["skills"]:
        entry = "SKILL/" + name.removeprefix("skills/").removesuffix("/SKILL.md")
        match = [x for x in surfaces.values() if x["kind"] == "skill" and x["entry"] == entry]
        if match:
            match[0]["dependency"] += " " + name
        else:
            uid = key("SKILL", name)
            surfaces[uid] = record(uid, "skill", name, name, "注册和读取", "未发现运行证据", "NOT TESTED", name)
    for group in ["tasks", "ci"]:
        for name in reg[group]:
            uid = key(group.upper(), name)
            surfaces[uid] = record(
                uid,
                group,
                name,
                name.split("#")[0],
                "装载并按预期清理、报告结果",
                "仅声明反查，尚无逐入口运行跟踪",
                "NOT TESTED",
                name,
            )
    issues = client(src / "client.json", src / "recheck/routes.json")
    rows = []
    for f, n, m, p in source["calls"]:
        rows.append(
            {
                "file": f,
                "line": n,
                "method": m,
                "path": p,
                "status": "UNRESOLVED" if [f, n, m, p] in issues else "POSSIBLE MATCH",
            }
        )
    save_csv(out / "contracts.csv", rows)
    changes = subprocess.check_output(["git", "diff", "--name-status", base, head], text=True).splitlines()
    diff = []
    for line in changes:
        change, *files = line.split("\t")
        f = files[-1]
        matches = [
            x["id"] for x in surfaces.values() if x["dependency"].startswith(f + ":") or x["entry"].startswith(f + "#")
        ]
        touched = [
            x["id"]
            for x in cases.values()
            if (f.endswith(".py") and Path(f).stem.startswith("test_") and Path(f).stem + "::" in x["entry"])
            or f == x["entry"]
        ]
        diff.append(
            {
                "file": f,
                "change": change,
                "inventory": " ".join(matches),
                "test_ids": " ".join(touched),
                "scope": "用例命中" if touched else "入口关联" if matches else "逐行覆盖未证实",
            }
        )
    save_csv(out / "diff.csv", diff)
    save_csv(out / "tests.csv", list(cases.values()))
    save_csv(out / "inventory.csv", list(surfaces.values()))

    def stats(records):
        groups = defaultdict(Counter)
        for r in records.values():
            groups["total"][r["status"]] += 1
            groups[r["kind"]][r["status"]] += 1
        return groups

    summary = {
        "cases": stats(cases),
        "features": stats(surfaces),
        "api": counts,
        "source_calls": len(rows),
        "unresolved": len(issues),
        "diff": len(diff),
    }
    (out / "totals.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(summary)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("src", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--base", default="v1.14.1")
    p.add_argument("--head", default="d414300")
    p.add_argument("--current", action="store_true", help="Read new evidence only")
    a = p.parse_args()
    compile_matrix(a.src, a.out, a.base, a.head, a.current)
