"""Verify the reviewed release pair. Never select an unpublished candidate for ordinary CI."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess

REPO = "Hector-xue/ivyea-agent"
URL = f"https://github.com/{REPO}.git"
LOCK = Path(__file__).resolve().parents[3] / ".github/agent-release.json"


def pair(tag=""):
    data = json.loads(LOCK.read_text(encoding="utf-8"))
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", data["tag"]) or not re.fullmatch(r"[a-f0-9]{40}", data["sha"]):
        raise ValueError("Invalid Agent release lock")
    if tag and tag != data["tag"]:
        raise ValueError("Agent tag differs from the reviewed release lock")
    return data["tag"], data["sha"]


def check_release(tag, sha, record, refs):
    if (record.get("tag_name") != tag or not record.get("published_at")
            or record.get("draft") is not False or record.get("prerelease") is not False):
        raise ValueError("A published stable Agent release is required")
    ref = f"refs/tags/{tag}"
    hashes = {}
    for line in refs.splitlines():
        digest, name = line.split()
        if name not in {ref, ref + "^{}"} or name in hashes or not re.fullmatch("[a-f0-9]{40}", digest):
            raise ValueError("Unexpected Agent tag response")
        hashes[name] = digest
    if ref not in hashes or hashes.get(ref + "^{}", hashes[ref]) != sha:
        raise ValueError("Agent tag does not resolve to the reviewed commit")


def check_install(tag, sha, version, source):
    vcs = source.get("vcs_info", {})
    if (f"v{version}" != tag or source.get("url") != URL or vcs.get("vcs") != "git"
            or vcs.get("commit_id") != sha or vcs.get("requested_revision") != sha):
        raise ValueError("Installed Agent origin, revision or version differs from the reviewed release")


def resolve():
    tag, sha = pair(os.getenv("OVERRIDE", ""))
    release = subprocess.check_output(["gh", "api", f"repos/{REPO}/releases/tags/{tag}"], timeout=45)
    ref = f"refs/tags/{tag}"
    refs = subprocess.check_output(
        ["git", "ls-remote", "--exit-code", URL, ref, ref + "^{}"], text=True, timeout=45,
        env={k: v for k, v in os.environ.items() if k != "GH_TOKEN"},
    )
    check_release(tag, sha, json.loads(release), refs)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as out:
        out.write(f"ref={tag}\nsha={sha}\n")
    print("Verified published Agent", tag, sha)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--resolve", action="store_true")
    mode.add_argument("--installed", action="store_true")
    args = parser.parse_args()
    if args.resolve:
        resolve()
    else:
        pkg = importlib.metadata.distribution("ivyea-agent")
        check_install(*pair(), pkg.version, json.loads(pkg.read_text("direct_url.json") or "{}"))
