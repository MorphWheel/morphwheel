"""``core.versions``: which versions parse, which releases are offered, and how the installer's
digest is read from the signed list (RD-43, S8-3)."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from morphwheel.core.versions import (
    Release,
    ReleaseProblem,
    Version,
    installer_digest,
    offered,
    parse_release,
    parse_version,
)

REPO = "MorphWheel/morphwheel"
BASE = f"https://github.com/{REPO}/releases"
DIGEST = "ab" * 32


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0.2.0", Version(0, 2, 0)),
        ("v0.2.0", Version(0, 2, 0)),
        ("  v1.10.3 ", Version(1, 10, 3)),
        ("0.2", None),
        ("0.2.0.1", None),
        ("0.2.0rc1", None),  # a pre-release is never offered
        ("0.2.0-beta", None),
        ("v01.2.0", None),  # not canonical
        ("V0.2.0", None),
        ("", None),
        ("latest", None),
        ("99999.0.0", None),  # absurd
    ],
)
def test_parse_version(text: str, expected: Version | None) -> None:
    assert parse_version(text) == expected


def test_versions_order_numerically() -> None:
    assert Version(0, 10, 0) > Version(0, 9, 9)
    assert Version(1, 0, 0) > Version(0, 99, 99)
    assert str(Version(0, 2, 1)) == "0.2.1"


def _asset(name: str, tag: str = "v0.2.0", size: int = 25_000_000) -> dict[str, Any]:
    return {"name": name, "size": size, "browser_download_url": f"{BASE}/download/{tag}/{name}"}


def _release(tag: str = "v0.2.0") -> dict[str, Any]:
    version = tag[1:]
    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "html_url": f"{BASE}/tag/{tag}",
        "assets": [
            _asset(f"morphwheel-{version}-setup.exe", tag),
            _asset("SHA256SUMS.txt", tag, 93),
            _asset("SHA256SUMS.txt.sig", tag, 64),
        ],
    }


def test_a_complete_release_is_parsed() -> None:
    release = parse_release(_release(), REPO)
    assert release == Release(
        version=Version(0, 2, 0),
        page_url=f"{BASE}/tag/v0.2.0",
        installer_name="morphwheel-0.2.0-setup.exe",
        installer_url=f"{BASE}/download/v0.2.0/morphwheel-0.2.0-setup.exe",
        installer_size=25_000_000,
        sums_url=f"{BASE}/download/v0.2.0/SHA256SUMS.txt",
        signature_url=f"{BASE}/download/v0.2.0/SHA256SUMS.txt.sig",
    )


def _broken(change: str) -> dict[str, Any]:
    data = copy.deepcopy(_release())
    assets = data["assets"]
    if change == "draft":
        data["draft"] = True
    elif change == "prerelease":
        data["prerelease"] = True
    elif change == "no draft field":
        del data["draft"]
    elif change == "tag":
        data["tag_name"] = "0.2.0"
    elif change == "pre-release tag":
        data["tag_name"] = "v0.2.0rc1"
    elif change == "page elsewhere":
        data["html_url"] = "https://github.com/someone/fork/releases/tag/v0.2.0"
    elif change == "no installer":
        data["assets"] = assets[1:]
    elif change == "no signature":
        data["assets"] = assets[:2]
    elif change == "installer for another version":
        assets[0] = _asset("morphwheel-0.1.9-setup.exe")
    elif change == "installer from another host":
        assets[0]["browser_download_url"] = "https://evil.example/morphwheel-0.2.0-setup.exe"
    elif change == "installer from another tag":
        assets[0]["browser_download_url"] = f"{BASE}/download/v0.1.0/morphwheel-0.2.0-setup.exe"
    elif change == "sums from a fork":
        assets[1]["browser_download_url"] = (
            "https://github.com/x/y/releases/download/v0.2.0/SHA256SUMS.txt"
        )
    elif change == "no size":
        del assets[0]["size"]
    elif change == "zero size":
        assets[0]["size"] = 0
    elif change == "assets not a list":
        data["assets"] = {"name": "x"}
    return data


@pytest.mark.parametrize(
    "change",
    [
        "draft",
        "prerelease",
        "no draft field",
        "tag",
        "pre-release tag",
        "page elsewhere",
        "no installer",
        "no signature",
        "installer for another version",
        "installer from another host",
        "installer from another tag",
        "sums from a fork",
        "no size",
        "zero size",
        "assets not a list",
    ],
)
def test_a_release_that_doesnt_fit_is_a_problem(change: str) -> None:
    assert isinstance(parse_release(_broken(change), REPO), ReleaseProblem)


@pytest.mark.parametrize("answer", [None, [], "release", 3])
def test_an_answer_that_isnt_an_object_is_a_problem(answer: object) -> None:
    assert isinstance(parse_release(answer, REPO), ReleaseProblem)


@pytest.mark.parametrize(
    ("tag", "current", "skipped", "expected"),
    [
        ("v0.2.0", Version(0, 1, 0), "", True),
        ("v0.2.0", Version(0, 2, 0), "", False),  # the same version
        ("v0.2.0", Version(0, 3, 0), "", False),  # never a downgrade
        ("v0.2.0", Version(0, 1, 0), "0.2.0", False),  # skipped by the user
        ("v0.2.1", Version(0, 1, 0), "0.2.0", True),  # a later one is offered again
    ],
)
def test_offered(tag: str, current: Version, skipped: str, expected: bool) -> None:
    release = parse_release(_release(tag), REPO)
    assert isinstance(release, Release)
    assert offered(release, current, skipped) is expected


@pytest.mark.parametrize(
    ("sums", "expected"),
    [
        (f"{DIGEST}  morphwheel-0.2.0-setup.exe\n", DIGEST),
        (f"{DIGEST}  morphwheel-0.2.0-setup.exe\r\n", DIGEST),  # CRLF
        (f"{'cd' * 32}  other.zip\n{DIGEST}  morphwheel-0.2.0-setup.exe\n\n", DIGEST),
        (f"{DIGEST}  morphwheel-0.1.0-setup.exe\n", None),  # an older release's list
        (f"{DIGEST.upper()}  morphwheel-0.2.0-setup.exe\n", None),
        (f"{DIGEST} morphwheel-0.2.0-setup.exe\n", None),  # one space
        (f"{DIGEST} *morphwheel-0.2.0-setup.exe\n", None),  # binary-mode marker
        (f"{DIGEST}  morphwheel-0.2.0-setup.exe\ngarbage\n", None),  # any bad line: no trust
        (f"{DIGEST}  morphwheel-0.2.0-setup.exe\n{'cd' * 32}  morphwheel-0.2.0-setup.exe\n", None),
        (f"{DIGEST}  ../morphwheel-0.2.0-setup.exe\n", None),
        ("", None),
    ],
)
def test_installer_digest(sums: str, expected: str | None) -> None:
    assert installer_digest(sums, "morphwheel-0.2.0-setup.exe") == expected
