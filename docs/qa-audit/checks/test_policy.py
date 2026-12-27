"""Execute quality decisions locally. Never call GitHub or alter a developer checkout."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml

from gate import changes, junit, require
from release import verify


def rejected(fn, *args):
    try:
        fn(*args)
    except (ValueError, KeyError, FileNotFoundError):
        return
    raise AssertionError("bad candidate accepted")


def report(suite, states):
    return {job: {"result": states.get(job, "success")} for job in suite["needs"]}


def workflow():
    folder = Path(".github/workflows")

    def jobs(name):
        return yaml.load((folder / (name + ".yml")).read_text(), Loader=yaml.BaseLoader)["jobs"]

    ci = jobs("ci")
    require(any("trio" in step.get("run", "").split() for step in ci["server"]["steps"]),
            "platform tests require the Trio backend")
    require("trio>=0.25" in Path("docs/qa-audit/checks/requirements.txt").read_text().splitlines(),
            "strict Linux tests require the Trio backend")
    steps = ci["audit"]["steps"]
    install = [s for s in steps if "pip install ../ivyea-agent" in s.get("run", "")]
    require(len(install) == 1 and install[0].get("if") == "matrix.suite == 'tools' || matrix.suite == 'metrics'",
            "metric and tool suites must install the paired Agent")
    require(steps.index(install[0]) < next(i for i, s in enumerate(steps) if "checks/run.sh " in s.get("run", "")),
            "paired Agent must be installed before running suites")
    target = ci["required"]
    require(set(target["needs"]) == set(ci) - {"required"}, "CI dependency omitted")
    release = jobs("release")
    publish = release["publish"]
    require(
        {"acceptance", "field-evidence", "build-and-release", "build-windows-x64", "build-macos-app"}
        == set(publish["needs"]),
        "release dependency omitted",
    )
    require("if" not in publish and release["acceptance"]["uses"] == "./.github/workflows/ci.yml", "release policy")
    require(
        [k for k, v in release.items() if v.get("permissions", {}).get("contents") == "write"] == ["publish"],
        "publish permissions",
    )
    command = target["steps"][0]["run"]
    for state in ["success", "failure", "cancelled", "skipped", ""]:
        for dep in target["needs"]:
            result = report(target, {dep: state})
            if not state:
                del result[dep]
            expr = command.split("jq -e '", 1)[1].split("'", 1)[0]
            run = subprocess.run(["jq", "-e", expr], input=json.dumps(result), text=True, capture_output=True)
            require(run.returncode == (0 if state == "success" else 1), "merge status aggregation " + dep + state)
        print("aggregate", state or "absent", "all dependencies exit", run.returncode)


def isolated(root):
    doc = root / "observation.txt"
    doc.write_text("offline policy unit test")
    row = {
        "file": doc.name,
        "status": "PASS",
        "observed": "ok",
        "environment": "policy-test",
        "sha256": hashlib.sha256(doc.read_bytes()).hexdigest(),
    }
    info = {"tag": "candidate", "agent": "paired", "tree": "tree", "reviewer": "test", "results": {"test": row}}
    args = (info, "candidate", "paired", "tree", ["test"], root)
    verify(*args)
    for state in ["FAIL", "PARTIAL", "BLOCKED", "NOT TESTED", "NOT APPLICABLE"]:
        row["status"] = state
        rejected(verify, *args)
    row["status"] = "PASS"
    doc.write_text("changed")
    rejected(verify, *args)
    print("Release evidence negative cases rejected")
    file = root / "junit.xml"
    file.write_text('<testsuite tests="2"><testcase name="single"/></testsuite>')
    rejected(junit, file)
    for name, reason, valid in [
        ("data_gateway", "需显式启用本机 Chromium 验收", True),
        ("data_gateway", "unexplained", False),
        ("other", "Chromium", False),
    ]:
        file.write_text(
            f'<testsuite><testcase classname="tests.test_{name}" name="test_read"><skipped message="{reason}"/></testcase></testsuite>'
        )
        rejected(junit, file)
        if valid:
            junit(file, True)
        else:
            rejected(junit, file, True)
    print("Platform and mandatory JUnit cases verified")


def git_policy(root):
    if any(os.getenv(k) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")):
        raise ValueError("use a clean environment")
    previous = Path.cwd()
    try:
        os.chdir(root)
        require(not (root / ".git").exists() and root == Path.cwd().resolve(), "wrong temporary root")

        def git(*args):
            return subprocess.check_output(
                [
                    "git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "-c",
                    "commit.gpgSign=false",
                    *args,
                ],
                text=True,
            ).strip()

        git("init", "--template=", "-q", "-b", "qa")
        require(Path(git("rev-parse", "--show-toplevel")).resolve() == root, "wrong git repository")

        def change(name):
            file = root / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text("temporary QA test fixture")
            git("add", "--", name)
            git("commit", "-qm", "policy test")

        change("README.md")
        base = git("rev-parse", "HEAD")
        change("server/app/a.py")
        rejected(changes, base)
        change("server/tests/test_a.py")
        rejected(changes, base)
        change("docs/qa-audit/COVERAGE.md")
        changes(base)
        print("Isolated git diff policy verified")
    finally:
        os.chdir(previous)


if __name__ == "__main__":
    require(not sys.flags.optimize, "disabled assertions")
    workflow()
    with tempfile.TemporaryDirectory(prefix="ops-policy-") as d:
        root = Path(d).resolve()
        isolated(root)
        git_policy(root)
