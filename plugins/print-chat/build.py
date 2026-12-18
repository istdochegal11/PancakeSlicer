import argparse
import base64
import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PKG = ROOT / "print_chat"
UI = ROOT / "ui"
SKIP = {"__pycache__", ".pytest_cache"}


def version():
    m = re.search(r'^VERSION = "([^"]+)"', (PKG / "controller.py").read_text(), re.M)
    return m.group(1) if m else "0.0.0"


def build_ui():
    npm = shutil.which("npm")
    if not npm:
        sys.exit("npm not found: install Node.js or pass --skip-ui")
    subprocess.run([npm, "ci" if (UI / "package-lock.json").exists() else "install", "--no-audit", "--no-fund"], cwd=UI, check=True)
    subprocess.run([npm, "run", "build"], cwd=UI, check=True)


def files():
    for path in sorted(PKG.rglob("*")):
        if path.is_file() and not any(part in SKIP for part in path.parts) and path.suffix not in (".pyc", ".tmp"):
            yield path


def record_line(name, data):
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{name},sha256={digest},{len(data)}"


def build_wheel(out):
    ver = version()
    dist = f"print_chat-{ver}.dist-info"
    metadata = "\n".join([
        "Metadata-Version: 2.1",
        "Name: print_chat",
        f"Version: {ver}",
        "Summary: Chat with Claude to design, slice and print models from PancakeSlicer",
        "Author: PancakeSlicer homelab",
        "Import-Name: print_chat",
        "",
    ])
    wheel = "Wheel-Version: 1.0\nGenerator: print-chat-build\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    records = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files():
            name = path.relative_to(ROOT).as_posix()
            data = path.read_bytes()
            zf.writestr(name, data)
            records.append(record_line(name, data))
        for name, text in ((f"{dist}/METADATA", metadata), (f"{dist}/WHEEL", wheel), (f"{dist}/top_level.txt", "print_chat\n")):
            data = text.encode()
            zf.writestr(name, data)
            records.append(record_line(name, data))
        records.append(f"{dist}/RECORD,,")
        zf.writestr(f"{dist}/RECORD", "\n".join(records) + "\n")
    return out


def main():
    p = argparse.ArgumentParser(description="Build the print chat plugin wheel")
    p.add_argument("--skip-ui", action="store_true", help="use the existing print_chat/ui.html")
    p.add_argument("-o", "--output", default=str(ROOT / "dist" / "print_chat.whl"))
    args = p.parse_args()
    if not args.skip_ui:
        build_ui()
    if not (PKG / "ui.html").exists():
        sys.exit("print_chat/ui.html is missing: build the UI first")
    out = build_wheel(Path(args.output))
    print(f"{out} ({out.stat().st_size // 1024} KiB, version {version()})")


if __name__ == "__main__":
    main()
