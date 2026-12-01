"""Point the website's download at a published release (S14, RD-61).

The page has no script (its Content-Security-Policy allows none), so the version, the size and
the direct link to the installer are written into ``site/index.html``. After a release is
**published**, run:

    .venv\\Scripts\\python.exe tools\\site_version.py 0.3.1 --size-mb 25

and push the change: every "Version x.y.z", every "NN MB" beside it, the JSON-LD's
``softwareVersion`` and the three direct links move together. ``--check`` reports what the page
names now and fails if its mentions disagree with each other.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "site" / "index.html"
REPOSITORY = "https://github.com/MorphWheel/morphwheel"
VERSION = r"\d+\.\d+\.\d+"
DIRECT = re.compile(
    rf"{re.escape(REPOSITORY)}/releases/download/v({VERSION})/morphwheel-({VERSION})-setup\.exe"
)
LABEL = re.compile(rf"Version ({VERSION})")
SCHEMA = re.compile(rf'"softwareVersion": "({VERSION})"')
SIZE = re.compile(r"(\d+) MB")


def direct_url(version: str) -> str:
    return f"{REPOSITORY}/releases/download/v{version}/morphwheel-{version}-setup.exe"


def versions(page: str) -> set[str]:
    """Every version the page names: in its links, its labels and its structured data."""
    found: set[str] = set()
    for tag, name in DIRECT.findall(page):
        found.update((tag, name))
    found.update(LABEL.findall(page))
    found.update(SCHEMA.findall(page))
    return found


def sizes(page: str) -> set[str]:
    return set(SIZE.findall(page))


def rewrite(page: str, version: str, size_mb: int | None = None) -> str:
    page = DIRECT.sub(direct_url(version), page)
    page = LABEL.sub(f"Version {version}", page)
    page = SCHEMA.sub(f'"softwareVersion": "{version}"', page)
    if size_mb is not None:
        page = SIZE.sub(f"{size_mb} MB", page)
    return page


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Point the site's download at a release")
    parser.add_argument("version", nargs="?", help="the published version, e.g. 0.3.1")
    parser.add_argument("--size-mb", type=int, help="the installer's size, in whole megabytes")
    parser.add_argument("--check", action="store_true", help="report the page's version")
    args = parser.parse_args(argv)
    raw = PAGE.read_bytes()
    crlf = b"\r\n" in raw
    page = raw.decode("utf-8").replace("\r\n", "\n")
    if args.check or args.version is None:
        named = versions(page)
        print("the page names:", ", ".join(sorted(named)) or "no version")
        return 0 if len(named) == 1 and len(sizes(page)) == 1 else 1
    if not re.fullmatch(VERSION, args.version):
        print("not a release version:", args.version)
        return 2
    new = rewrite(page, args.version, args.size_mb)
    PAGE.write_bytes((new.replace("\n", "\r\n") if crlf else new).encode("utf-8"))
    print(f"site/index.html now offers {args.version}: {direct_url(args.version)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
