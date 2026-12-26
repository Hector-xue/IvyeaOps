"""Verify the public, unmodified first audit tree. Does not use the current working tree for source data."""
import hashlib
import json
from pathlib import Path
import subprocess

ORIGINAL = "74e66a8ac636a2ad6aaba9c87278b5970c278f0b"


def file_hashes(commit):
    files = subprocess.check_output(["git", "ls-tree", "--name-only", "-r", commit, "docs/qa-audit"]).decode().splitlines()
    return {name: hashlib.sha256(subprocess.check_output(["git", "show", commit + ":" + name])).hexdigest() for name in files}


if __name__ == "__main__":
    data = json.loads(Path(__file__).with_suffix(".json").read_text())
    expected = data["original_sha256"]
    if data["snapshot"] != ORIGINAL or len(expected) != 146 or file_hashes(ORIGINAL) != expected:
        raise SystemExit("Original QA snapshot or digests differ")
    print("Verified independent original snapshot", ORIGINAL, len(expected))
