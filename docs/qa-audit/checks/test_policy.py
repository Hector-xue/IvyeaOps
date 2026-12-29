"""Execute quality decisions locally. Never call GitHub or alter a developer checkout."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml

from agent_release import URL, check_install, check_release, pair
from gate import CUSTODY, changes, junit, require
from release import verify


def rejected(fn, *args):
    try:
        fn(*args)
    except (ValueError, KeyError, FileNotFoundError):
        return
    raise AssertionError("bad candidate accepted")


def report(suite, states):
    return {job: {"result": states.get(job, "success")} for job in suite["needs"]}


def pairing():
    tag, sha = pair()
    other = "b" * 40 if sha != "b" * 40 else "c" * 40
    rejected(pair, "main")
    rejected(pair, tag + "-rc1")
    release = {"tag_name": tag, "published_at": "2026-01-01T00:00:00Z", "draft": False, "prerelease": False}
    ref = "refs/tags/" + tag
    lightweight = f"{sha}\t{ref}\n"
    annotated = f"{other}\t{ref}\n{sha}\t{ref}^{{}}\n"
    check_release(tag, sha, release, lightweight)
    check_release(tag, sha, release, annotated)
    for changed in ({"draft": True}, {"prerelease": True}, {"tag_name": "main"}, {"published_at": None}):
        rejected(check_release, tag, sha, {**release, **changed}, lightweight)
    for refs in ("", lightweight * 2, lightweight.replace(sha, other), lightweight + f"{other}\t{ref}^{{}}"):
        rejected(check_release, tag, sha, release, refs)
    vcs = {"vcs": "git", "commit_id": sha, "requested_revision": sha}
    source = {"url": URL, "vcs_info": vcs}
    check_install(tag, sha, tag[1:], source)
    rejected(check_install, tag, sha, "0.0.0", source)
    rejected(check_install, tag, sha, tag[1:], {**source, "url": "file:///local"})
    for changed in ({"commit_id": other}, {"requested_revision": tag}, {"vcs": "other"}):
        rejected(check_install, tag, sha, tag[1:], {**source, "vcs_info": {**vcs, **changed}})
    print("Release tag, commit, provider and install origin checked against offline fixtures")


def source_integrity():
    from agent_source import compare

    with tempfile.TemporaryDirectory() as directory:
        a, b = (Path(directory) / p for p in ("reference", "image"))
        for repo in (a, b):
            repo.mkdir()
            (repo / "__init__.py").write_bytes(b"")
        require(compare(a, b) == 1, "source comparison")
        (b / "__init__.py").write_bytes(b"# changed")
        rejected(compare, a, b)
        (b / "__init__.py").write_bytes(b"")
        (b / "extra.py").write_bytes(b"")
        rejected(compare, a, b)
        rejected(compare, b, a)
        (b / "extra.py").unlink()
        (b / "extra.json").write_bytes(b"{}")
        rejected(compare, a, b)
        (b / "extra.pyc").write_bytes(b"")
        rejected(compare, a, b)


def runtime_audits():
    from types import SimpleNamespace
    from agent_source import AGENT, CONTROL, advisories, coverage, locked

    tag, sha = pair()
    ok = {"vulns": [{"id": "OSV-2020-484"}]}
    result = {"results": [{}, ok]}

    def lookup(github, osv):
        def fetch(url, body=None):
            if url.startswith("https://api.github.com/repos/Hector-xue/ivyea-agent/security-advisories?"):
                require(body is None and "state=published" in url, "unexpected GitHub request")
                return github
            require(url == "https://api.osv.dev/v1/querybatch"
                    and body == {"queries": [{"commit": sha}, {"commit": CONTROL}]}, "incorrect commit")
            return osv
        return fetch

    advisories(sha, lookup([], result))
    for malformed in (None, {}, {"results": []}, {"results": [{}, {}]}, {"results": [ok, ok]},
                      {"results": [{"next_page_token": "incomplete"}, ok]}):
        rejected(advisories, sha, lookup([], malformed))
    for github in (None, {}, [{"ghsa_id": "published"}]):
        rejected(advisories, sha, lookup(github, result))

    version = tag[1:]
    expected = locked(version)
    installed = [SimpleNamespace(name=n, version=str(v), read_text=lambda _: None) for n, v in expected.items()]
    agent = {"name": AGENT, "skip_reason": f"Dependency not found on PyPI and could not be audited: {AGENT} ({version})"}
    packages = [{"name": n, "version": str(v), "vulns": []} for n, v in expected.items() if n != AGENT]
    rows = [agent, *packages]
    coverage(installed, rows, version)
    for incomplete in (installed[1:], installed[:-1], installed + installed[:1]):
        rejected(coverage, incomplete, rows, version)
    for incomplete in (rows[1:], rows[:-1], rows + rows[1:2], [{**agent, "skip_reason": "timeout"}, *packages],
                       [agent, {**packages[0], "skip_reason": "ignored"}, *packages[1:]],
                       [agent, {**packages[0], "version": "0"}, *packages[1:]],
                       [agent, {**packages[0], "vulns": [{"id": "fixture"}]}, *packages[1:]]):
        rejected(coverage, installed, incomplete, version)
    installed[-1].read_text = lambda _: "{}"
    rejected(coverage, installed, rows, version)
    print("Runtime origin, OSV positive control, incomplete responses, skipped and vulnerable packages verified")


def workflow():
    with tempfile.TemporaryDirectory() as d:
        file = Path(d) / "custody.xml"
        require(len(CUSTODY) == 18, "Linux enrollment coverage changed")
        rows = [f'<testcase classname="custody.test_stage_root" name="{name}"/>' for name in CUSTODY]
        file.write_text("<testsuite>" + "".join(rows) + "</testsuite>")
        junit(file)
        for bad in (rows[:-1], rows + rows[:1], [rows[0].replace("/>", "><skipped/></testcase>"), *rows[1:]]):
            file.write_text("<testsuite>" + "".join(bad) + "</testsuite>")
            rejected(junit, file)
    require("pytest custody/test_stage_root.py" in Path("docs/qa-audit/checks/cold_journey.sh").read_text()
            and 'junit "$out/custody.xml"' in Path("docs/qa-audit/checks/run.sh").read_text(),
            "missing Linux first enrollment gate")
    from gate import baseline
    from web import verify_node_inventory
    entries, ids = baseline("node", "entry"), baseline("node", "id")
    scripts = {f.stem for f in Path("client/e2e").glob("*.mjs")} - {"cdp", "harnessServer"}
    require(len(ids) >= 32, "browser script inventory was reduced")
    verify_node_inventory(entries, ids, scripts, scripts)
    rejected(verify_node_inventory, {""}, ids, scripts, scripts)
    rejected(verify_node_inventory, entries, ids - {min(ids)}, scripts, scripts)
    rejected(verify_node_inventory, entries, ids, scripts - {Path(min(entries)).stem}, scripts)
    for script in scripts:
        rejected(verify_node_inventory, entries, ids, scripts, scripts - {script})
    print("Verified browser script entries and missing outcomes", len(ids), len(scripts))
    source_integrity()
    runtime_audits()
    folder = Path(".github/workflows")

    def jobs(name):
        return yaml.load((folder / (name + ".yml")).read_text(), Loader=yaml.BaseLoader)["jobs"]

    ci = jobs("full")
    require(any("trio" in step.get("run", "").split() for step in ci["server"]["steps"]),
            "platform tests require the Trio backend")
    require("trio>=0.25" in Path("docs/qa-audit/checks/requirements.txt").read_text().splitlines(),
            "strict Linux tests require the Trio backend")
    native = ci["server"]["steps"]
    probe, = [step for step in native if step.get("run") == "python -IB docs/qa-audit/checks/image_surface.py"]
    receipt, = [step for step in native if step.get("uses", "").startswith("actions/upload-artifact@")]
    require(native.index(probe) > native.index(receipt)
            and probe["if"] == "always() && needs.lint.outputs.docs_only != 'true'"
            and "continue-on-error" not in probe, "native Pillow check must run independently after test receipts")
    steps = ci["audit"]["steps"]
    install = [s for s in steps if "pip install ../ivyea-agent" in s.get("run", "")]
    require(len(install) == 1 and install[0].get("if") == "matrix.suite == 'tools' || matrix.suite == 'metrics'",
            "metric and tool suites must install the paired Agent")
    require(steps.index(install[0]) < next(i for i, s in enumerate(steps) if "checks/run.sh " in s.get("run", "")),
            "paired Agent must be installed before running suites")
    backend = next(s for s in ci["server"]["steps"] if "ivyea-agent.git@" in s.get("run", ""))
    for job, step, origin in (("server", backend, "agent_release.py --installed"),
                              ("audit", install[0], "rev-parse HEAD")):
        flow = ci[job]["steps"]
        resolver = next(t for t in flow if t.get("id") == "reviewed")
        require(flow.index(resolver) < flow.index(step) and resolver["if"] == step["if"]
                and "agent_release.py --resolve" in resolver["run"]
                and "vars.IVYEA_AGENT_REF" in resolver["env"]["OVERRIDE"], "unverified Agent release in " + job)
        require(step["env"]["SHA"] == "${{ steps.reviewed.outputs.sha }}" and "GH_TOKEN" not in step["env"]
                and '"$AGENT_SHA" == "$SHA"' in step["run"] and origin in step["run"]
                and ("git@$SHA" if job == "server" else 'rev-parse HEAD)" = "$SHA"') in step["run"],
                "installation not bound to verified Agent commit in " + job)
    container = next(s for s in steps if "checks/container.sh " in s.get("run", ""))
    require("github.event_name == 'pull_request'" in container["if"], "PR image checks missing")
    require("agent_release.py --resolve" in container["run"], "container must resolve the reviewed pair")
    require("agent_source.py" in Path("docs/qa-audit/checks/image_scan.sh").read_text(),
            "missing first-party Agent file comparison")
    for check in ("python", "trivy"):
        scan = [s for s in steps if s.get("run") == "bash docs/qa-audit/checks/image_scan.sh " + check]
        require(len(scan) == 1 and steps.index(scan[0]) > steps.index(container)
                and scan[0].get("if") == "always() && " + container["if"]
                and "continue-on-error" not in scan[0], "paired image scan missing or bypassed: " + check)
    target = ci["required"]
    require(set(target["needs"]) == set(ci) - {"required"}, "CI dependency omitted")
    ci = jobs("ci")
    target = ci["required"]
    require(set(target["needs"]) == set(ci) - {"required"} == {"server", "client", "dependencies", "container"}
            and target["if"] == "always()" and target["name"] == "IvyeaOps core", "core dependencies")
    for name in ("server", "container"):
        flow = ci[name]["steps"]
        resolver = next(t for t in flow if t.get("id") == "reviewed")
        install = next(t for t in flow if "SHA" in t.get("env", {}))
        require(flow.index(resolver) < flow.index(install) and "agent_release.py --resolve" in resolver["run"]
                and install["env"]["SHA"] == "${{ steps.reviewed.outputs.sha }}" and "$SHA" in install["run"]
                and not any("continue-on-error" in step for step in flow), "core Agent binding")
    for name, snippets in (
        ("container", ["container.sh", "image_scan.sh python", "image_scan.sh trivy"]),
        ("server", ["agent_release.py --installed", "image_surface.py", "test_report_history.py"]),
        ("client", ["npm run build", "check-agent-neutral.mjs"]),
        ("dependencies", ["run.sh dependencies", "verify_reports.py --dependencies", "test_dependency_risk.py"]),
    ):
        body = "\n".join(step.get("run", "") for step in ci[name]["steps"])
        require(all(check in body for check in snippets), "missing core checks in " + name)
    release = jobs("release")
    require(any("release_source.sh" in step.get("run", "") for step in release["agent-ref"]["steps"]),
            "missing same-tree check")
    source = Path(".github/release_source.sh").read_text()
    require(all(item in source for item in ["HEAD^{tree}", "merge-base --is-ancestor",
                "actions/workflows/ci.yml/runs", '.conclusion == "success"', ".merge_commit_sha == $sha"]),
            "unverified release source")
    require(any("agent_release.py --resolve" in step.get("run", "") for step in release["agent-ref"]["steps"]),
            "verify published release before resolving the pair")
    for job in ("build-windows-x64", "build-macos-app", "build-and-release"):
        body = "\n".join(step.get("run", "") for step in release[job]["steps"])
        contract = "rev-parse HEAD" if job == "build-and-release" else "agent_release.py --installed"
        require("needs.agent-ref.outputs.sha" in body and contract in body, "Agent origin not verified by " + job)
    require("IVYEA_AGENT_SHA" in Path("docs/qa-audit/checks/container.sh").read_text()
            and ".github/agent-release.json" in Path("Dockerfile").read_text()
            and "git+${IVYEA_AGENT_REPO}@${IVYEA_AGENT_SHA}" in Path("Dockerfile").read_text(),
            "container release must install the exact Agent commit")
    publish = release["publish"]
    require(
        {"agent-ref", "build-and-release", "build-windows-x64", "build-macos-app"}
        == set(publish["needs"]),
        "release dependency omitted",
    )
    require("if" not in publish and release["build-and-release"]["needs"] == "agent-ref"
            and "SHA256SUMS.txt" in publish["steps"][-1]["with"]["files"]
            and any("verify_archives.py" in step.get("run", "") for step in publish["steps"]),
            "release policy")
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
    args = (info, "candidate", "paired", "tree", ["test"], root, "a" * 40)
    info["agent_sha"] = "a" * 40
    verify(*args)
    info["agent_sha"] = "b" * 40
    rejected(verify, *args)
    info["agent_sha"] = "a" * 40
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
    pairing()
    workflow()
    with tempfile.TemporaryDirectory(prefix="ops-policy-") as d:
        root = Path(d).resolve()
        isolated(root)
        git_policy(root)
