"""Check measured evidence for release-only paths not exercised by offline CI."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from agent_release import pair
from gate import require

HERE = Path(__file__).resolve().parent.parent
# These tests require an authorized read-only integration or a controlled tenant.
SCENARIOS = {
    "ENV-MODEL",
    "ENV-REAL",
    "ENV-TOUCH",
    "ENV-WIN",
    "ENV-MAC",
    "ENV-SOAK",
    "ENV-DOCKER",
    "ENV-PROVIDER",
    "ENV-WRITE",
    "GAP-PROMPT",
    "GAP-MIGRATE",
}


def inventory():
    topics = {
        r["id"] for r in json.loads((HERE / "evidence/scenarios.json").read_text())
        if r["kind"] == "business" or r["id"].startswith(("ENV-", "GAP-"))
    }
    partial = {
        r["id"]
        for r in json.loads((HERE / "tools/cases.json").read_text())
        if r["kind"] in ("tool", "skill") and r["status"] != "PASS"
    }
    return sorted(SCENARIOS | topics | partial)


def fingerprint():
    files = subprocess.check_output(["git", "ls-tree", "-rz", "HEAD"])
    return hashlib.sha256(
        b"\0".join(
            line
            for line in files.split(b"\0")
            if line and not line.split(b"\t", 1)[1].startswith(b"docs/qa-audit/acceptance/")
        )
    ).hexdigest()


def verify(data, tag, agent, tree, required, folder, agent_sha):
    require(data.get("agent_sha") == agent_sha, "wrong Agent commit")
    require(data["tag"] == tag and data["agent"] == agent and data["tree"] == tree, "wrong version or source")
    require(data.get("reviewer", "").strip(), "missing review")
    for uid in required:
        row = data["results"].get(uid, {})
        require(
            row.get("status") == "PASS" and row.get("observed", "").strip() and row.get("environment", "").strip(),
            uid + " missing, incomplete or not passed",
        )
        evidence = (folder / row["file"]).resolve()
        require(
            folder.resolve() in evidence.parents and evidence.is_file() and evidence.stat().st_size > 0,
            uid + " missing evidence",
        )
        require(
            evidence.suffix in {".md", ".csv", ".txt", ".json", ".png"}
            and hashlib.sha256(evidence.read_bytes()).hexdigest() == row["sha256"],
            uid + " invalid evidence",
        )
    print("Verified release evidence references", len(required))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    parser.add_argument("agent")
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    require(args.agent, "missing Agent tag")
    _, agent_sha = pair(args.agent)
    tree = fingerprint()
    if args.plan:
        print(
            json.dumps(
                {
                    "tag": args.tag,
                    "agent": args.agent,
                    "agent_sha": agent_sha,
                    "tree": tree,
                    "reviewer": "",
                    "results": {
                        key: {"status": "NOT TESTED", "observed": "", "environment": "", "file": "", "sha256": ""}
                        for key in inventory()
                    },
                },
                indent=2,
            )
        )
    else:
        folder = HERE / "acceptance" / args.tag
        verify(json.loads((folder / "results.json").read_text()), args.tag, args.agent, tree, inventory(), folder, agent_sha)
