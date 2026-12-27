"""Dry-run only the reviewed zip checks from release.yml. No credentials, tag creation or upload."""

import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

import yaml


def test_archives():
    workflow = yaml.load(Path(".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
    script = workflow["jobs"]["publish"]["steps"][1]["run"]
    if (
        hashlib.sha256(script.encode()).hexdigest()
        != "9e3e69b9b6124ccdc28fbada6b3761ae5b5408e9094ec7d1ecc28bf1fff36b22"
    ):
        raise ValueError("review the changed archive verification command before executing")
    tag = "v0.0.0"
    for case in ("complete", "missing", "extra", "corrupt", "different", "empty_notes"):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            (d / "RELEASE_NOTES.md").write_text("" if case == "empty_notes" else "fixture")
            for prefix in ("IvyeaOps", "IvyeaOps-Windows-x64", "IvyeaOps-macOS"):
                z = d / (prefix + ".zip")
                with zipfile.ZipFile(z, "w") as archive:
                    archive.writestr("sample.txt", prefix)
                if prefix == "IvyeaOps" and case == "corrupt":
                    z.write_bytes(b"invalid fixture")
                (d / f"{prefix}-{tag}.zip").write_bytes(z.read_bytes())
            if case == "extra":
                (d / "extra.zip").write_bytes(z.read_bytes())
            elif case == "missing":
                z.unlink()
            elif case == "different":
                z.write_bytes((d / "IvyeaOps.zip").read_bytes())
            run = subprocess.run(
                ["bash", "-eo", "pipefail", "-c", script],
                env={"PATH": os.defpath, "TAG": tag, "HOME": temp},
                cwd=d,
                capture_output=True,
                timeout=10,
            )
            print(case, run.returncode)
            if (run.returncode == 0) != (case == "complete"):
                raise AssertionError(case)


if __name__ == "__main__":
    test_archives()
