"""Regression test for the public artifact boundary."""

from tempfile import TemporaryDirectory
import json
from pathlib import Path
from public_evidence import summarize


def test_export():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        out = root / "public"
        canary = "qa-private-sentinel"
        (root / "backend.log").write_text(canary)
        (root / "backend.xml").write_text(
            f'<testsuite><testcase classname="Test" name="test_case[{canary}]">'
            f"<failure>AssertionError {canary}</failure></testcase></testsuite>"
        )
        summarize(root, out, "backend")
        serialized = (out / "results.json").read_text()
        assert canary not in serialized and len(list(out.iterdir())) == 1
        assert json.loads(serialized)["junit"]["backend.xml"]["records"][0][1:] == [
            "Test::test_case",
            "failure",
            "AssertionError",
        ]


def test_history_browser_redaction():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        out = root / "public"
        canary = "qa-private-sentinel"
        (root / "history").mkdir()
        record = {"kind": "market", "width": 390, "status": "FAIL", "checks": [[canary, 3]],
                  "error": canary, "lines": [208, canary, True, 0], "responses": [[canary]]}
        (root / "history/history.jsonl").write_text(json.dumps(record))
        summarize(root, out, "browser")
        serialized = (out / "results.json").read_text()
        assert canary not in serialized
        assert json.loads(serialized)["history_ui"] == [
            {"kind": "market", "width": 390, "passed": False, "checks": 1, "lines": [208]}]


def test_platform_and_download_evidence():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        out = root / "public"
        canary = "qa-private-sentinel"
        (root / "downloads").mkdir()
        (root / "downloads/junit.xml").write_text(
            f'<testsuite><testcase classname="Test" name="test_full_download[{canary}]"/></testsuite>'
        )
        (root / "downloads/results.json").write_text(json.dumps(
            [{"id": "DATA-031", "status": "PASS", "actual": canary}]
        ))
        (root / "downloads/example.csv").write_text(canary)
        for filename in ("pip", "linux", "macos", "windows"):
            data = {"dependencies": [{"name": canary, "vulns": [
                {"id": "GHSA-rr9w-vmjp-9cg9", "description": canary}, {"id": canary}
            ]}, {"name": canary, "skip_reason": canary}]}
            (root / (filename + ".json")).write_text(json.dumps(data))
        summarize(root, out, "metrics")
        serialized = (out / "results.json").read_text()
        assert canary not in serialized and len(list(out.iterdir())) == 1
        report = json.loads(serialized)
        assert report["junit"]["downloads/junit.xml"]["counts"] == {"passed": 1}
        assert report["cases"]["downloads/results.json"] == [["DATA-031", "PASS"]]
        assert report["python_advisories"] == 2
        assert report["audits"] == {k + ".json": {
            "packages": 2, "advisories": 2, "ids": ["GHSA-rr9w-vmjp-9cg9"], "skipped": 1
        } for k in ("pip", "linux", "macos", "windows")}


def test_receipts():
    from verify_reports import verify

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for group in ("app", "metrics", "browser", "contracts", "dependencies", "tools", "backend"):
            names = (
                [f"backend-{n}" for n in range(5)]
                if group == "backend"
                else ["app" if group == "app" else "qa-" + group]
            )
            for name in names:
                out = root / (name + "-1")
                out.mkdir()
                record = {
                    "group": group,
                    "audits": {key + ".json": {"packages": 44, "advisories": 0, "skipped": 0, "ids": []}
                               for key in ("pip", "linux", "macos", "windows")},
                    "npm": {"total": 0, "high": 0, "critical": 0},
                    "risk": {"schema": 1, "blocked": 0, "warnings": 0, "ids": []},
                    "junit": {
                        "custody.xml": {"records": [[str(i), "", "passed", ""] for i in range(18)]},
                        "all.xml": {"records": [["same", "", "passed", ""]]},
                        "backend.xml": {"records": [["same", "", "skipped", ""]]},
                    },
                }
                (out / "results.json").write_text(json.dumps(record))
        verify(root, 1)
        path = root / "qa-dependencies-1" / "results.json"
        original = path.read_text()
        for key, value in (("skipped", 1), ("packages", 0), ("advisories", 1)):
            changed = json.loads(original)
            changed["audits"]["windows.json"][key] = value
            path.write_text(json.dumps(changed))
            try:
                verify(root, 1)
            except ValueError:
                continue
            raise AssertionError(key)
        from dependency_risk import CVE
        changed = json.loads(original)
        changed["audits"]["linux.json"].update(advisories=1, ids=[CVE])
        changed["risk"].update(warnings=1, ids=[CVE])
        path.write_text(json.dumps(changed))
        verify(root, 1)
        for invalid in (None, {**changed["risk"], "blocked": 1}, {**changed["risk"], "ids": []}):
            path.write_text(json.dumps({**changed, "risk": invalid}))
            try:
                verify(root, 1)
            except ValueError:
                continue
            raise AssertionError("accepted invalid risk receipt")
        path.write_text(original)
        path = root / "qa-contracts-1" / "results.json"
        original = path.read_text()
        for problem in ("missing", "skipped", "failure", "duplicate"):
            changed = json.loads(original)
            tests = changed["junit"]["custody.xml"]["records"]
            if problem == "missing":
                tests.pop()
            elif problem == "duplicate":
                tests[-1] = tests[0]
            else:
                tests[-1][2] = problem
            path.write_text(json.dumps(changed))
            try:
                verify(root, 1)
            except ValueError:
                continue
            raise AssertionError(problem)
        path.write_text(original)
        for scenario in ("new_attempt", "other_case", "missing"):
            if scenario == "other_case":
                record["junit"]["backend.xml"]["records"][0][0] = "different"
                (out / "results.json").write_text(json.dumps(record))
            if scenario == "missing":
                (out / "results.json").unlink()
            try:
                verify(root, 2 if scenario == "new_attempt" else 1)
            except (FileNotFoundError, ValueError):
                continue
            raise AssertionError(scenario)


if __name__ == "__main__":
    test_export()
    test_history_browser_redaction()
    test_platform_and_download_evidence()
    test_receipts()
