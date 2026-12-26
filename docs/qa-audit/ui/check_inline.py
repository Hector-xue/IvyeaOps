"""Diagnostic after stock agent-settings fails. Preserve its exit code and original assertion."""

from hashlib import sha256
from pathlib import Path
import re
import sys
from urllib.parse import unquote


def verify(log):
    source = Path(__file__).resolve().parents[3] / "client/src/components/quota/logos/claude.svg"
    first = log.read_text(encoding="utf-8").splitlines()[0]
    if "data:image/svg+xml," not in first:
        raise ValueError("Expected SVG data URI in original assertion failure")
    uri = first.partition("data:image/svg+xml,")[2]
    normalized = unquote(uri).replace("'", '"').strip().encode("utf-8")
    actual = sha256(normalized).hexdigest()
    expected = sha256(source.read_bytes().strip()).hexdigest()
    print("Assertion case-sensitive /claude/ matches src", bool(re.search("claude", uri)))
    print("Title", re.search(rb"<title>([^<]+)</title>", normalized).group(1).decode("utf-8"))
    print("Observed inline SVG SHA-256 after URL decoding and quote normalization", actual)
    print("Source claude.svg SHA-256 after trimming", expected)
    if actual != expected:
        raise AssertionError("Displayed graphic differs from source")
    print("Same SVG content. Original test failure retained. Later settings assertions did not run.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
