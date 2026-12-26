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
                    "junit": {
                        "all.xml": {"records": [["same", "", "passed", ""]]},
                        "backend.xml": {"records": [["same", "", "skipped", ""]]},
                    },
                }
                (out / "results.json").write_text(json.dumps(record))
        verify(root, 1)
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
    test_receipts()
