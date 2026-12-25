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
            "Test::test_case", "failure", "AssertionError"
        ]


if __name__ == "__main__":
    test_export()
