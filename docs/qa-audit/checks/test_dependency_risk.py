"""Offline controls for scanner failures, changed advisories and import denials."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

import dependency_risk as risk
from image_surface import check_imports


def finding(**changes):
    return {"id": risk.CVE, "aliases": [risk.GHSA], "fix_versions": [], **changes}


def package(**changes):
    return {"name": "pillow", "version": risk.PILLOW, "vulns": [finding()], **changes}


class RiskChecks(unittest.TestCase):
    def test_changed_upstream_or_new_stable_version_blocks(self):
        target = {"package": {"ecosystem": "pip", "name": "pillow"},
                  "vulnerable_version_range": "<= 13.0.0", "first_patched_version": None}
        advisory = {"ghsa_id": risk.GHSA, "cve_id": risk.CVE, "severity": "medium",
                    "withdrawn_at": None, "vulnerabilities": [target]}

        def lookup(data, latest=risk.PILLOW):
            return lambda url: data if "api.github.com" in url else {"info": {"version": latest}}

        with redirect_stdout(StringIO()):
            risk.verify_pillow(lookup(advisory))
        for change in ({"severity": "high"}, {"severity": "unknown"}, {"withdrawn_at": "today"},
                       {"vulnerabilities": [{**target, "first_patched_version": "14.0.0"}]}):
            with self.assertRaises(ValueError):
                risk.verify_pillow(lookup({**advisory, **change}))
        with self.assertRaises(ValueError):
            risk.verify_pillow(lookup(advisory, "13.0.1"))

    def test_unreviewed_python_findings_or_failed_scanner(self):
        self.assertEqual(risk.python_findings([package()], 1), [risk.CVE])
        self.assertEqual(risk.python_findings([package(vulns=[])], 0), [])
        for status, row in ((0, package()), (2, package()), (1, package(vulns=[])),
                            (1, package(name="other")), (1, package(version="11.3.0")),
                            (1, package(vulns=[finding(id="unknown")])),
                            (1, package(vulns=[finding(fix_versions=["13.0.1"])])),
                            (1, package(vulns=[finding(severity="HIGH")]))):
            with self.assertRaises(ValueError):
                risk.python_findings([row], status)

    def test_all_platforms_and_absent_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "npm.json").write_text('{"vulnerabilities":{},"metadata":{"vulnerabilities":{"total":0}}}')
            for name in ("linux", "macos", "windows", "pip"):
                packages = risk.lock("linux" if name == "pip" else name)
                records = [package(name=k, version=v, vulns=[finding()] if k == "pillow" else [])
                           for k, v in packages.items()]
                (root / (name + ".json")).write_text(json.dumps({"dependencies": records}))
                (root / (name + ".exit")).write_text("1")
            calls = []
            with redirect_stdout(StringIO()):
                risk.dependencies(root, lambda: calls.append(1))
            self.assertEqual(calls, [1])
            self.assertEqual(json.loads((root / "risk.json").read_text()),
                             {"schema": 1, "blocked": 0, "warnings": 4, "ids": [risk.CVE]})
            for incomplete in (records[:-1], records + records[:1],
                               [{**records[0], "skip_reason": "failure"}, *records[1:]]):
                (root / "pip.json").write_text(json.dumps({"dependencies": incomplete}))
                with self.assertRaises(ValueError):
                    risk.dependencies(root, self.fail)
            (root / "pip.json").unlink()
            with self.assertRaises(FileNotFoundError):
                risk.dependencies(root, self.fail)

    def test_image_review_must_match_every_field(self):
        approved = risk.reviewed_os()
        self.assertEqual(len(approved), 111)
        names = {"libxml2", "libsqlite3-0", "libexpat1", "python3.12", "google-chrome-stable",
                 "login", "passwd", "dpkg", "perl-base", "libc6", "libc-bin"}
        system = dict.fromkeys(names, "1")
        system.update({n: v for n, v, _, _ in approved})
        system.update({f"fixture-{i}": "1" for i in range(300)})
        python = {"ivyea-agent": "1.17.2", "pillow": risk.PILLOW, "playwright": "1",
                  "cryptography": "1", "imageio-ffmpeg": "1"}

        def group(kind, installed, items):
            return {"Class": kind, "Packages": [{"Name": n, "Version": v} for n, v in installed.items()],
                    "Vulnerabilities": [{"PkgName": n, "InstalledVersion": v, "VulnerabilityID": identifier,
                                         "Severity": level, "Status": "affected"} for n, v, identifier, level in items]}

        os_group = group("os-pkgs", system, approved)
        py_group = group("lang-pkgs", python, [("pillow", risk.PILLOW, risk.CVE, "MEDIUM")])
        report = {"Metadata": {"ImageID": "same", "OS": {"Family": "ubuntu", "Name": "24.04"}},
                  "Results": [os_group, py_group]}
        with redirect_stdout(StringIO()) as out:
            risk.image(report, "same", lambda: None)
        self.assertEqual(out.getvalue().count(" WARN"), 112)
        with self.assertRaises(ValueError):
            risk.image(report, "other", self.fail)
        for change in ({"FixedVersion": "next"}, {"Severity": "HIGH"}, {"Severity": "CRITICAL"},
                       {"Severity": "UNKNOWN"}, {"VulnerabilityID": "unreviewed"}, {"Status": "unknown"},
                       {"InstalledVersion": "changed"}, {"PkgName": "renamed"}):
            original = os_group["Vulnerabilities"][0]
            os_group["Vulnerabilities"][0] = {**original, **change}
            with redirect_stdout(StringIO()), self.assertRaises(ValueError):
                risk.image(report, "same", self.fail)
            os_group["Vulnerabilities"][0] = original
        report["Results"] = [os_group]
        with redirect_stdout(StringIO()), self.assertRaises(ValueError):
            risk.image(report, "same", self.fail)

    def test_only_blocked_legacy_gif_plugin_attempts(self):
        legacy = ("11.3.0", (3, 9))
        attempts = [("PIL.GifImagePlugin", "PIL.ImageMath")]
        with redirect_stdout(StringIO()):
            check_imports(*legacy, attempts, set())
        for origin in ("PIL.Image", "external"):
            with self.assertRaises(AssertionError):
                check_imports(*legacy, [(origin, "PIL.ImageMath")], set())
        for loaded in ("PIL.ImageMath", "PIL._imagingmath"):
            with self.assertRaises(AssertionError):
                check_imports(*legacy, attempts, {loaded})
        with self.assertRaises(AssertionError):
            check_imports(risk.PILLOW, (3, 12), attempts, set())


if __name__ == "__main__":
    unittest.main()
