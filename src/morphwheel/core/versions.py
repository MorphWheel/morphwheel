"""Versions and releases for the updater (RD-43, S8-3): pure rules, no network, no Qt.

Rules:

- **A version is ``X.Y.Z``** (an optional leading ``v``, as the tags spell it). Anything else, a
  pre-release included, is not a version the updater offers: GitHub's "latest release" never
  returns a pre-release, and a tag that doesn't parse is ignored, not guessed at.
- **A release is offered only when every part is where the release workflow puts it**
  (``tools/release.py``, ``release.yml``): a published, non-draft, non-pre-release release of
  this repository, whose tag is ``v`` + its version, with the installer
  (``morphwheel-<version>-setup.exe``), ``SHA256SUMS.txt`` and its signature
  ``SHA256SUMS.txt.sig`` among its assets, each downloaded from this repository's own release
  path. A release that doesn't fit is a ``ReleaseProblem``, never a partial offer.
- **The signed list binds the version:** the installer's line in ``SHA256SUMS.txt`` is looked up
  by the file name the release's version implies, so a validly signed list from an older release,
  re-uploaded under a newer tag, has no line for the installer the tag names and is refused.
- **Only a newer version is offered** (no downgrade), and not one the user chose to skip.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

INSTALLER_TEMPLATE = "morphwheel-{version}-setup.exe"
SUMS_NAME = "SHA256SUMS.txt"
SIGNATURE_NAME = "SHA256SUMS.txt.sig"
SIGNATURE_BYTES = 64  # ECDSA P-256: r and s, 32 bytes each (IEEE P1363), as CNG signs

_VERSION = re.compile(r"v?(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})")
_SUMS_LINE = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9._-]+)")


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


def parse_version(text: str) -> Version | None:
    """``0.2.0`` or ``v0.2.0``; ``None`` for anything else (a pre-release, a typo, junk)."""
    match = _VERSION.fullmatch(text.strip())
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return Version(major, minor, patch)


@dataclass(frozen=True)
class Release:
    """A release the updater may offer: every URL is this repository's own release path."""

    version: Version
    page_url: str  # the release page ("What's new")
    installer_name: str
    installer_url: str
    installer_size: int
    sums_url: str
    signature_url: str


@dataclass(frozen=True)
class ReleaseProblem:
    """Why a release isn't offered (logged; the user sees "Couldn't check" only if they asked)."""

    reason: str


def parse_release(data: object, repository: str) -> Release | ReleaseProblem:
    """The GitHub API's ``releases/latest`` answer for ``repository`` ("owner/name")."""
    if not isinstance(data, Mapping):
        return ReleaseProblem("the answer is not a JSON object")
    if data.get("draft") is not False or data.get("prerelease") is not False:
        return ReleaseProblem("a draft or a pre-release")
    tag = data.get("tag_name")
    version = parse_version(tag) if isinstance(tag, str) else None
    if version is None or tag != f"v{version}":
        return ReleaseProblem(f"the tag {tag!r} is not v<major>.<minor>.<patch>")
    base = f"https://github.com/{repository}/releases"
    page = data.get("html_url")
    if page != f"{base}/tag/{tag}":
        return ReleaseProblem(f"the release page {page!r} is not this repository's")
    assets = data.get("assets")
    if not isinstance(assets, list):
        return ReleaseProblem("no asset list")
    by_name: dict[str, Mapping[str, object]] = {}
    for asset in assets:
        if isinstance(asset, Mapping) and isinstance(asset.get("name"), str):
            by_name.setdefault(str(asset["name"]), asset)
    installer_name = INSTALLER_TEMPLATE.format(version=version)
    urls: dict[str, str] = {}
    for name in (installer_name, SUMS_NAME, SIGNATURE_NAME):
        asset = by_name.get(name)
        if asset is None:
            return ReleaseProblem(f"{name} is not attached")
        url = asset.get("browser_download_url")
        if url != f"{base}/download/{tag}/{name}":
            return ReleaseProblem(f"{name} is not downloaded from this repository's release")
        urls[name] = str(url)
    size = by_name[installer_name].get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        return ReleaseProblem(f"{installer_name} has no size")
    return Release(
        version=version,
        page_url=str(page),
        installer_name=installer_name,
        installer_url=urls[installer_name],
        installer_size=size,
        sums_url=urls[SUMS_NAME],
        signature_url=urls[SIGNATURE_NAME],
    )


def offered(release: Release, current: Version, skipped: str = "") -> bool:
    """Whether to tell the user: newer than the running version, and not the one they skipped."""
    return release.version > current and str(release.version) != skipped


def installer_digest(sums: str, installer_name: str) -> str | None:
    """The installer's SHA-256 from a ``SHA256SUMS.txt`` (``sha256sum`` lines, two spaces).
    ``None`` if the list is malformed in any line, names a file twice, or lacks the installer:
    a list that can't be read whole isn't trusted in part."""
    digests: dict[str, str] = {}
    for raw in sums.splitlines():
        if not raw.strip():
            continue
        match = _SUMS_LINE.fullmatch(raw)
        if match is None:
            return None
        digest, name = match.groups()
        if name in digests:
            return None
        digests[name] = digest
    return digests.get(installer_name)
