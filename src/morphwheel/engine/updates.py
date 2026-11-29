"""The updater's network side (RD-43 S8-2/S8-3, RD-45): ask GitHub for the latest release, and
download and verify its installer. No Qt; the app runs these off the GUI thread.

Rules:

- **One request per check:** ``GET`` the GitHub API's ``releases/latest`` for this repository.
  It carries the app's version in the ``User-Agent`` (GitHub requires one) and nothing else of
  the user's; there is no account, no identifier, no cookie.
- **HTTPS to GitHub only:** every URL, and every redirect a download follows (a release asset
  redirects to GitHub's asset host), must be ``https`` on a host in ``ALLOWED_HOSTS``; anything
  else stops the download. Each response is capped in size and in time.
- **Nothing is trusted before the signature:** the installer is downloaded only after
  ``SHA256SUMS.txt`` verifies against the maintainer's public key (``verify``, injected: the app
  wires ``platform.signature`` in, R4), and it is kept only if its SHA-256 is the list's line for
  the installer the release's version names (``core.versions``). Any mismatch is an
  ``UpdateError`` and no file is left behind.
- **The installer lands in the app's own folder** (``%LOCALAPPDATA%\\Morphwheel\\updates``), never
  beside a user's file: written to a temporary name, then renamed. Older downloads there go.
- **Tests inject ``fetch``.** There is no switch, variable or setting that points the app at
  another server: the URLs come from this module and ``core.versions``.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from morphwheel import __version__
from morphwheel.core.versions import (
    SIGNATURE_BYTES,
    Release,
    ReleaseProblem,
    Version,
    installer_digest,
    offered,
    parse_release,
    parse_version,
)

log = logging.getLogger(__name__)

REPOSITORY = "MorphWheel/morphwheel"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ALLOWED_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",  # where release assets redirect
        "release-assets.githubusercontent.com",
    }
)
TIMEOUT_S = 30  # each socket operation
DEADLINE_S = 600  # a whole response: a server that drips bytes can't hold a job for ever
CHUNK = 64 << 10
MAX_API_BYTES = 1 << 20  # the release JSON, notes included
MAX_SUMS_BYTES = 64 << 10
MAX_INSTALLER_BYTES = 120 << 20  # T6 holds the installer under 45 MB; this is a hard stop
USER_AGENT = f"Morphwheel/{__version__}"

Fetch = Callable[[str, int], bytes]  # (url, at most this many bytes) -> the body
Verify = Callable[[bytes, bytes], bool]  # (message, signature) -> verified
FailureKind = Literal["network", "release", "integrity", "write"]


@dataclass(frozen=True)
class VerifiedInstaller:
    """The saved installer and the signed digest it matched: the app hashes the file again just
    before it starts it, since it may wait a while (a drag, a job) in a folder the user owns."""

    path: Path
    sha256: str

    def still_intact(self) -> bool:
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest() == self.sha256
        except OSError:
            return False


class UpdateError(Exception):
    """A check or a download that didn't succeed. ``kind`` picks the toast's wording."""

    def __init__(self, message: str, *, kind: FailureKind) -> None:
        super().__init__(message)
        self.kind: FailureKind = kind


def allowed(url: str) -> bool:
    """HTTPS to one of GitHub's hosts on the default port, no credentials; anything that doesn't
    parse is not allowed."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname in ALLOWED_HOSTS
        and port is None
        and not parts.username
        and not parts.password
    )


def check(fetch: Fetch, current: Version, skipped: str = "") -> Release | None:
    """The release to offer, or ``None`` when there is nothing newer (or it was skipped)."""
    import json

    body = fetch(API_URL, MAX_API_BYTES)
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise UpdateError(f"the release answer isn't JSON: {e}", kind="release") from e
    # A latest release that isn't newer is "up to date", whatever its assets: v0.1.0 predates the
    # signed list, and a check against it must not read as a failure.
    tag = data.get("tag_name") if isinstance(data, dict) else None
    latest = parse_version(tag) if isinstance(tag, str) else None
    if latest is not None and latest <= current:
        log.info("update check: %s is the latest; running %s", latest, current)
        return None
    release = parse_release(data, REPOSITORY)
    if isinstance(release, ReleaseProblem):
        raise UpdateError(f"the latest release isn't usable: {release.reason}", kind="release")
    if not offered(release, current, skipped):
        log.info("update check: %s is the latest; running %s", release.version, current)
        return None
    log.info("update check: %s is available; running %s", release.version, current)
    return release


def download(release: Release, fetch: Fetch, verify: Verify, folder: Path) -> VerifiedInstaller:
    """The verified installer, saved in ``folder``. Raises ``UpdateError``; leaves no file then."""
    sums = fetch(release.sums_url, MAX_SUMS_BYTES)
    signature = fetch(release.signature_url, SIGNATURE_BYTES)
    if len(signature) != SIGNATURE_BYTES or not verify(sums, signature):
        raise UpdateError("the checksum list's signature doesn't verify", kind="integrity")
    try:
        listed = installer_digest(sums.decode("utf-8"), release.installer_name)
    except UnicodeDecodeError:
        listed = None
    if listed is None:
        raise UpdateError(
            f"the signed list has no line for {release.installer_name}", kind="integrity"
        )
    if release.installer_size > MAX_INSTALLER_BYTES:
        raise UpdateError("the installer is larger than any Morphwheel installer", kind="release")
    data = fetch(release.installer_url, release.installer_size)
    if len(data) != release.installer_size or hashlib.sha256(data).hexdigest() != listed:
        raise UpdateError("the installer doesn't match the signed list", kind="integrity")
    return VerifiedInstaller(_save(folder, release.installer_name, data), listed)


def _save(folder: Path, name: str, data: bytes) -> Path:
    final = folder / name
    temp = folder / f"{name}.{os.getpid()}.part"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("morphwheel-*-setup.exe*"):
            if old.name != name:
                old.unlink(missing_ok=True)  # an earlier update's download
        with temp.open("xb") as f:  # exclusive: never into a file someone else holds
            f.write(data)
        temp.replace(final)
    except OSError as e:
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)  # a failed write or rename leaves nothing behind
        raise UpdateError(f"couldn't save the installer: {e}", kind="write") from e
    log.info("update downloaded and verified: %s", final)
    return final


class GitHubRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to an allowed URL; any other stops the download."""

    def redirect_request(  # type: ignore[no-untyped-def]
        self, req, fp, code, msg, headers, newurl
    ):
        if not allowed(newurl):
            raise UpdateError(f"refused a redirect to {newurl}", kind="network")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_https(url: str, limit: int) -> bytes:
    """The real ``Fetch``: HTTPS to GitHub's hosts only, every redirect checked, capped."""
    if not allowed(url):
        raise UpdateError(f"refused {url}", kind="network")
    opener = urllib.request.build_opener(GitHubRedirects())
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if url == API_URL:
        request.add_header("Accept", "application/vnd.github+json")
    try:
        with opener.open(request, timeout=TIMEOUT_S) as response:
            if not allowed(response.geturl()):
                raise UpdateError(f"ended at {response.geturl()}", kind="network")
            body = _read_capped(response, limit, time.monotonic() + DEADLINE_S)
    except UpdateError:
        raise
    except (OSError, ValueError) as e:  # URLError, HTTPError, timeouts, TLS, a malformed URL
        raise UpdateError(f"couldn't reach GitHub: {e}", kind="network") from e
    if len(body) > limit:
        raise UpdateError(f"{url} is larger than expected", kind="network")
    return body


def _read_capped(response: object, limit: int, deadline: float) -> bytes:
    """Up to ``limit + 1`` bytes (one more says "too large"), before ``deadline``."""
    parts: list[bytes] = []
    size = 0
    while size <= limit:
        if time.monotonic() > deadline:
            raise UpdateError("the download took too long", kind="network")
        chunk: bytes = response.read(min(CHUNK, limit + 1 - size))  # type: ignore[attr-defined]
        if not chunk:
            break
        parts.append(chunk)
        size += len(chunk)
    return b"".join(parts)
