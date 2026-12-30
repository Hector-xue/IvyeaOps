"""Wrap a local, already-built desktop executable without signing or publishing it."""
import argparse
import hashlib
import plistlib
import struct
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

# Microsoft.Web.WebView2 1.0.3405.78, x64. Verify before opening the output.
WEBVIEW2 = {
    "WebView2Loader.dll": "ae26d6ef7c8f6b533585ead76318b6cbf8efad708064953a312dd97f4761ba45",
    "LICENSE.txt": "0af8f1b807512aae39c2ac1aa4d0cae65cabecb6fd554b8439a5162a0d6eca55",
}
SOURCE = (
    "desktop.go", "desktop_test.go", "chooser_linux_test.go", "health.go", "health_test.go", "go.mod",
    "main_unix.go", "main_windows.go", "connections_windows.go", "com_windows.go",
    "webview_windows.go", "workspace_windows.go", "package.py", "README.md",
)


def entry(z, name, data, mode=0o644):
    item = ZipInfo(name)
    item.create_system = 3
    item.external_attr = (0o100000 | mode) << 16
    z.writestr(item, data, compress_type=ZIP_DEFLATED)


def package(binary, platform, output, webview2=None):
    payload = binary.read_bytes()
    if platform == "windows-amd64":
        offset = struct.unpack_from("<I", payload, 0x3C)[0]
        if (not payload.startswith(b"MZ") or payload[offset:offset+6] != b"PE\0\0\x64\x86"
                or struct.unpack_from("<H", payload, offset + 24 + 68)[0] != 2):
            raise ValueError("expected Windows x64 GUI executable")
        if webview2 is None:
            raise ValueError("Windows requires --webview2 DIR with WebView2Loader.dll and LICENSE.txt")
        runtime = {}
        for name, expected in WEBVIEW2.items():
            raw = (webview2 / name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != expected:
                raise ValueError("wrong Microsoft WebView2 SDK file: " + name)
            runtime[name] = raw
    elif platform.startswith("darwin"):
        arch = 0x100000C if platform.endswith("arm64") else 0x1000007
        if struct.unpack_from("<II", payload) != (0xFEEDFACF, arch):
            raise ValueError("expected matching 64-bit Mach-O executable")
    elif not payload.startswith(b"\x7fELF\x02\x01") or payload[18:20] != b"\x3e\0":
        raise ValueError("expected Linux x64 executable")

    with ZipFile(output, "x") as z:
        if platform == "windows-amd64":
            exe = "IvyeaOps.exe"
            entry(z, "WebView2Loader.dll", runtime["WebView2Loader.dll"])
            entry(z, "WebView2-LICENSE.txt", runtime["LICENSE.txt"])
            entry(z, "IvyeaOps.ico", (ROOT / "client/public/favicon.ico").read_bytes())
        elif platform.startswith("darwin"):
            folder = "IvyeaOps.app/Contents/"
            exe = folder + "MacOS/IvyeaOps"
            info = dict(CFBundleName="IvyeaOps", CFBundleDisplayName="IvyeaOps",
                        CFBundleExecutable="IvyeaOps", CFBundleIdentifier="com.ivyea.ops.desktop",
                        CFBundlePackageType="APPL", CFBundleVersion="1",
                        CFBundleIconFile="IvyeaOps.icns", NSHighResolutionCapable=True)
            entry(z, folder + "Info.plist", plistlib.dumps(info))
            png = (ROOT / "client/public/pwa-512.png").read_bytes()
            icon = b"icns" + struct.pack(">I", 16 + len(png)) + b"ic09" + struct.pack(">I", 8 + len(png)) + png
            entry(z, folder + "Resources/IvyeaOps.icns", icon)
        else:
            exe = "IvyeaOps"
        entry(z, exe, payload, 0o755)
        # ASCII entry names also work in legacy Windows ZIP tools. Keep the
        # Chinese guide readable in Notepad regardless of the system code page.
        guide = (HERE / "README.md").read_text(encoding="utf-8")
        entry(z, "README.txt", guide.replace("\n", "\r\n").encode("utf-8-sig"))
        entry(z, "LICENSE", (ROOT / "LICENSE").read_bytes())
        for name in SOURCE:
            entry(z, "source/apps/desktop/" + name, (HERE / name).read_bytes())
        for name in ("LICENSE", "client/public/favicon.ico", "client/public/pwa-512.png"):
            entry(z, "source/" + name, (ROOT / name).read_bytes())
    with ZipFile(output) as z:
        if any(not name.isascii() for name in z.namelist()):
            raise ValueError("non-portable ZIP path")
        if z.read("README.txt").decode("utf-8-sig").replace("\r\n", "\n") != guide:
            raise ValueError("guide encoding mismatch")
        if platform == "windows-amd64" and (
            z.read("WebView2Loader.dll") != runtime["WebView2Loader.dll"]
            or z.read("WebView2-LICENSE.txt") != runtime["LICENSE.txt"]
        ):
            raise ValueError("WebView2 payload mismatch")
        if z.testzip() is not None or z.read(exe) != payload:
            raise ValueError("package verification failed")
    print(platform, hashlib.sha256(output.read_bytes()).hexdigest(), output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("platform", choices=["windows-amd64", "darwin-arm64", "darwin-amd64", "linux-amd64"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--webview2", type=Path, help="Extracted Microsoft WebView2 x64 loader and license")
    args = parser.parse_args()
    package(args.binary, args.platform, args.output, args.webview2)
