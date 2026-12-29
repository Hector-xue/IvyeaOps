"""Only for client/harness; images are synthetic. Never touch persistent profiles."""

import base64
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

import pytest


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    r = outcome.get_result()
    page = item.funcargs.get("page")
    if r.failed and page and r.when == "call":
        name = "failure-" + hashlib.sha256(item.nodeid.encode()).hexdigest()[:12] + ".png"
        try:
            b = page.call("Page.captureScreenshot", format="png")["data"]
            (Path(os.environ["QA_BROWSER_OUT"]) / name).write_bytes(base64.b64decode(b))
            print("capture", name)
        except Exception as e:
            print("capture failed", type(e).__name__)
    if r.when == "teardown" and r.passed and "tmp_path" in item.funcargs:
        profile = item.funcargs["tmp_path"] / "profile"
        tmp = Path(tempfile.gettempdir()).resolve()
        if (
            profile.is_dir()
            and profile.resolve() == profile
            and tmp in profile.parents
            and (profile / "DevToolsActivePort").exists()
            and not (profile / "SingletonLock").is_symlink()
        ):
            shutil.rmtree(profile)


def pytest_collection_finish(session):
    """Persist exact pytest IDs, including parametrizations carrying spaces and Unicode."""
    collection = os.environ.get("QA_BROWSER_IDS")
    if collection:
        import json

        Path(collection).write_text(json.dumps([item.nodeid for item in session.items]), encoding="utf-8")


def pytest_runtest_logreport(report):
    """Record progress even if the browser host dies before pytest writes the XML."""
    progress = os.environ.get("QA_BROWSER_PROGRESS")
    if progress:
        import json

        with Path(progress).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps([report.nodeid, report.when, report.outcome, round(report.duration, 3)]) + "\n")
