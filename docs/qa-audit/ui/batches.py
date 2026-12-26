"""Local-only recovery for long CDP suites. Keep raw JUnit XML and upstream assertions."""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def chunks(ids):
    # Give short suites an opportunity to finish first on a constrained host.
    files = Counter(row.split("::", 1)[0] for row in ids)
    for file in sorted(files, key=lambda p: (files[p], p)):
        rows = [row for row in ids if row.startswith(file + "::")]
        for start in range(0, len(rows), 12):
            yield f"{Path(file).stem}-{start // 12 + 1:02d}", rows[start : start + 12]


def run(out, bundle):
    if os.getenv("CI") or os.getenv("GITHUB_ACTIONS"):
        raise RuntimeError("Checkpoint mode is for an immutable local test copy only")
    ids_file = out / "collection.json"
    base = [sys.executable, "-m", "pytest", "-p", "web_evidence", "-q"]
    with (out / "collection.txt").open("w") as stream:
        subprocess.run(
            [*base, "harness", "--collect-only"],
            check=True,
            stdout=stream,
            stderr=subprocess.STDOUT,
            env={**os.environ, "QA_BROWSER_IDS": str(ids_file)},
        )
    ids = json.loads(ids_file.read_text())
    if not ids or len(set(ids)) != len(ids):
        raise RuntimeError("No unique harness cases")
    # Collection and Vite build must be identical for all resumed batches.
    files = [*Path("harness").glob("*.py"), *bundle.rglob("*.js"), bundle / "index.html"]
    manifest = {"hashes": {str(p): digest(p) for p in files}, "ids": ids}
    lock = out / "collection-lock.json"
    if lock.exists() and json.loads(lock.read_text()) != manifest:
        raise RuntimeError("Suite or bundle changed. Run again with an empty output directory.")
    lock.write_text(json.dumps(manifest))
    os.environ["QA_BROWSER_PROGRESS"] = str(out / "pytest-progress.ndjson")
    bad = []
    completed = 0
    for label, batch in chunks(ids):
        xml, done = out / (label + ".xml"), out / (label + ".done")
        if done.exists():
            row = json.loads(done.read_text())
            if digest(xml) != row["hash"] or row["ids"] != batch:
                raise RuntimeError("Inconsistent snapshot " + label)
            rc = row["rc"]
        else:
            start = time.monotonic()
            with (out / (label + ".txt")).open("w") as stream:
                cmd = [*base, *batch, "--timeout=150", "--tb=short", "-rs", "--junitxml=" + str(xml)]
                rc = subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT).returncode
            elapsed = round(time.monotonic() - start, 2)
            with (out / "browser.ndjson").open("a") as stream:
                print(json.dumps(["harness", rc, elapsed]), file=stream)
            if rc not in {0, 1} or not xml.exists():
                raise RuntimeError(f"Interrupted harness batch {label}: rc={rc}")
        tests = ET.parse(xml).findall(".//testcase")
        names = Counter(t.get("name") for t in tests)
        if Counter(row.split("::")[-1] for row in batch) != names:
            raise RuntimeError("Collected tests and XML disagree in " + label)
        if rc or any(t.find(tag) is not None for t in tests for tag in ("failure", "error", "skipped")):
            bad.append(label)
        if not done.exists():
            marker = {"hash": digest(xml), "ids": batch, "rc": rc}
            done.write_text(json.dumps(marker))
        completed += len(tests)
        print(label, rc, completed, "/", len(ids), flush=True)
    if completed != len(ids):
        raise RuntimeError("Harness case count mismatch")
    return bad
