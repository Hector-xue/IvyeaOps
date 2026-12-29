"""Side-effect-free browser discovery, including before the first service start."""
import os
import sys
from pathlib import Path
from typing import Optional


def _browser_bin() -> Optional[str]:
    """Locate a local Chromium-family browser, or None when the machine has none."""
    import shutil
    for name in ("google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    candidates: list[Path] = []
    if os.name == "nt":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        for root in (pf, pf86, local):
            if not root:
                continue
            candidates += [Path(root) / "Google/Chrome/Application/chrome.exe",
                           Path(root) / "Microsoft/Edge/Application/msedge.exe"]
    elif sys.platform == "darwin":
        candidates += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                       Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                       Path("/Applications/Chromium.app/Contents/MacOS/Chromium")]
    for c in candidates:
        try:
            if c.is_file():
                return str(c)
        except OSError:
            continue
    return None
