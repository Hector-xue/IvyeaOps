"""Read-only export of GitHub job outcomes. Keep raw logs, actors and free text off the report."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

REPO = "Hector-xue/IvyeaOps"


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", "--method", "GET", "repos/" + REPO + "/" + path]))


def summarize(run, jobs):
    if run["status"] != "completed" or not jobs:
        raise ValueError("run incomplete or missing jobs")
    result = {k: run[k] for k in ("id", "name", "event", "head_sha", "conclusion", "created_at", "run_attempt")}
    result["jobs"] = []
    for job in jobs:
        if not job["conclusion"]:
            raise ValueError("job incomplete")
        row = {k: job[k] for k in ("name", "id", "conclusion", "started_at", "completed_at")}
        row["steps"] = dict(Counter(s["conclusion"] for s in job["steps"]))
        row["failed_steps"] = [s["number"] for s in job["steps"] if s["conclusion"] == "failure"]
        result["jobs"].append(row)
    return result


def verify(pr, workflow, rules):
    expected = {
        e["context"]
        for rule in rules["rules"]
        if rule["type"] == "required_status_checks"
        for e in rule["parameters"]["required_status_checks"]
        if e["integration_id"] == 15368
    }
    names = {c["name"] for c in pr["required"]}
    if len(names) != 11 or len(pr["required"]) != 11 or names != expected:
        raise ValueError("missing or ambiguous required checks")
    if workflow["head_sha"] != pr["pr"]["headRefOid"]:
        raise ValueError("not the current head")
    for c in pr["required"]:
        (job,) = [j for j in workflow["jobs"] if j["name"] == c["name"]]
        link = f"https://github.com/{REPO}/actions/runs/{workflow['id']}/job/{job['id']}"
        if job["conclusion"].upper() != c["state"] or c["link"] != link:
            raise ValueError("job mismatch")
    return dict(Counter(c["state"] for c in pr["required"]))


def get_pr(num):
    meta = api(f"pulls/{num}")
    command = [
        "gh",
        "pr",
        "checks",
        str(num),
        "--repo",
        REPO,
        "--required",
        "--json",
        "name,state,bucket,link,workflow",
    ]
    p = subprocess.run(command, capture_output=True, text=True)
    if p.returncode not in (0, 1):
        raise ValueError("required jobs not terminal")
    return {
        "pr": {
            "number": num,
            "isDraft": meta["draft"],
            "state": meta["state"].upper(),
            "headRefOid": meta["head"]["sha"],
            "baseRefOid": meta["base"]["sha"],
            "mergeStateStatus": meta["mergeable_state"].upper(),
        },
        "required": json.loads(p.stdout),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=int)
    parser.add_argument("out", type=Path)
    parser.add_argument("--pr", type=int)
    args = parser.parse_args()
    url = f"actions/runs/{args.run}"
    data = api(url)
    jobs = api(url + "/jobs?per_page=100")
    if jobs["total_count"] != len(jobs["jobs"]):
        raise ValueError("incomplete page")
    doc = summarize(data, jobs["jobs"])
    if args.pr:
        details = get_pr(args.pr)
        doc["counts"] = verify(
            details, doc, json.loads((Path(__file__).parents[1] / "checks/ruleset.json").read_text())
        )
        doc.update(details)
        print(doc["counts"])
    with args.out.open("x", encoding="utf8") as h:
        json.dump(doc, h, indent=2, ensure_ascii=False)
        h.write("\n")
    raise SystemExit(0 if doc["conclusion"] == "success" else 1)
