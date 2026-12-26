"""Normalize new local run.sh evidence for a fresh comparison, never copy old verdicts."""

import argparse
import json
from pathlib import Path
import shutil
from matrix import compile_matrix, load


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--base", required=True)
    p.add_argument("--head", default="HEAD")
    args = p.parse_args()
    d = args.out / "sources"
    d.mkdir(exist_ok=False, parents=True)
    files = {
        "metrics/cases.json": "metrics/cases.json",
        "tools/cases.json": "tools/cases.json",
        "tools/skills.xml": "skillfinal.xml",
        "tools/all.xml": "compat.xml",
        "tools/api.ndjson": "backend.ndjson",
        "contracts/client.json": "client.json",
        "contracts/inputs.json": "inputs.json",
        "contracts/inputs.ndjson": "inputs.ndjson",
        "browser/ui/cases.json": "ui/cases.json",
        "browser/ui/diagnostics/fixture-cases.json": "ui/fixture-cases.json",
        "browser/browser/browser.ndjson": "browser2/browser.ndjson",
        "browser/browser/harness.xml": "browser2/harness.xml",
        "app.xml": "api.xml",
    }
    for filename in ("journey.json", "journey.ndjson", "routes.json", "db.json", "dispatch.json", "perf.json"):
        files["contracts/" + filename] = "recheck/" + filename
    for old, new in files.items():
        (d / new).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.run / old, d / new)
    if (args.run / "app.ndjson").is_file():
        shutil.copyfile(args.run / "app.ndjson", d / "app.ndjson")
    extra = load(args.run / "scenarios.json")
    if not extra or len(extra) != len({r["id"] for r in extra}):
        raise ValueError("empty or duplicate current scenarios")
    (d / "other.json").write_text(json.dumps(extra, ensure_ascii=False), encoding="utf-8")
    compile_matrix(d, args.out, args.base, args.head, True)


if __name__ == "__main__":
    main()
