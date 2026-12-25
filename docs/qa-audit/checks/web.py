"""Run from client. A new browser profile is used by each upstream test."""

from __future__ import annotations
import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET


def main():
    p = argparse.ArgumentParser()
    p.add_argument("bundle", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--suite", choices=["all", "node", "harness"], default="all")
    p.add_argument("--checkpoint", action="store_true", help="Split local harness runs into resumable JUnit batches")
    args = p.parse_args()
    if args.checkpoint and args.suite != "harness":
        p.error("--checkpoint requires --suite harness")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    bundle = args.bundle.resolve(strict=True)
    assert "验证台" in (bundle / "index.html").read_text()
    os.environ.update(
        SHOTS=str(out),
        SHOT_DIR=str(out),
        HARNESS_PORT="15289",
        IVYEA_HARNESS_BUNDLE=str(bundle),
        IVYEA_E2E_SKIP_BUILD="1",
    )
    os.environ["QA_BROWSER_OUT"] = str(out)
    os.environ["PYTHONPATH"] = str(Path(__file__).resolve().parent)
    bad = []

    def run(label, cmd, timeout):
        start = time.monotonic()
        with (out / (label + ".txt")).open("w") as f:
            try:
                rc = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, timeout=timeout).returncode
            except subprocess.TimeoutExpired:
                rc = 124
        if rc:
            bad.append(label)
        row = [label, rc, round(time.monotonic() - start, 2)]
        print(row, flush=True)
        with (out / "browser.ndjson").open("a") as f:
            print(json.dumps(row), file=f)

    if args.suite != "node":
        with subprocess.Popen(
            [
                "node_modules/.bin/vite",
                "preview",
                "--config",
                "vite.harness.config.ts",
                "--host",
                "127.0.0.1",
                "--strictPort",
                "--port",
                "5217",
                "--outDir",
                str(bundle),
            ]
        ) as proc:
            try:
                for _ in range(100):
                    assert proc.poll() is None
                    with contextlib.suppress(OSError):
                        with urllib.request.urlopen("http://127.0.0.1:5217", timeout=2) as r:
                            if "验证台" in r.read().decode():
                                break
                    time.sleep(0.15)
                else:
                    raise RuntimeError("验证台未就绪")
                assert proc.poll() is None
                if args.checkpoint:
                    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ui"))
                    from batches import run as run_batches

                    bad.extend(run_batches(out, bundle))
                else:
                    run(
                        "harness",
                        [
                            sys.executable,
                            "-m",
                            "pytest",
                            "-p",
                            "web_evidence",
                            "harness",
                            "-q",
                            "--timeout=150",
                            "--tb=short",
                            "-rs",
                            "--junitxml=" + str(out / "harness.xml"),
                        ],
                        3000,
                    )
                    suite = ET.parse(out / "harness.xml")
                    if not suite.findall(".//testcase") or suite.findall(".//skipped"):
                        bad.append("missing tests")
            finally:
                proc.terminate()
    if args.suite != "harness":
        for file in sorted(Path("e2e").glob("*.mjs")):
            if file.stem not in {"cdp", "harnessServer"}:
                run(file.stem, ["node", str(file)], 360)
    if args.suite != "harness":
        from gate import baseline
        expected = {Path(f).stem for f in baseline("node", "entry")}
        observed = {json.loads(line)[0] for line in (out / "browser.ndjson").read_text().splitlines()}
        if not expected or expected - observed:
            bad.append("missing E2E cases")
    if bad:
        sys.exit(str(bad))


if __name__ == "__main__":
    main()
