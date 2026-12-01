"""The website's download section (S14, RD-61): one version everywhere, a direct link to the
installer, the GitHub release page as the second way, and the tool that moves them together."""

from __future__ import annotations

import json
import re
from pathlib import Path

import morphwheel
import site_version  # pyproject's pythonpath has tools/
from morphwheel.core.versions import parse_version

ROOT = Path(__file__).resolve().parents[2]
PAGE = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
STYLES = (ROOT / "site" / "styles.css").read_text(encoding="utf-8")
LATEST = "https://github.com/MorphWheel/morphwheel/releases/latest"


def test_the_page_names_one_version_and_never_a_newer_one_than_the_app() -> None:
    named = site_version.versions(PAGE)
    assert len(named) == 1, named
    offered = parse_version(next(iter(named)))
    current = parse_version(morphwheel.__version__)
    assert offered is not None
    assert current is not None
    assert offered <= current  # the page never offers what doesn't exist yet
    assert len(site_version.sizes(PAGE)) == 1  # one size, wherever it is said


def test_every_download_button_is_a_direct_link_to_the_installer() -> None:
    version = next(iter(site_version.versions(PAGE)))
    direct = site_version.direct_url(version)
    assert direct.endswith(f"/v{version}/morphwheel-{version}-setup.exe")
    buttons = re.findall(r'<a class="(?:button[^"]*|pill)" href="([^"]+)"', PAGE)
    assert len(buttons) == 3  # the header, the hero, the install steps
    assert set(buttons) == {direct}
    assert f"Version {version}" in PAGE  # said beside the button
    assert PAGE.count(LATEST) == 2  # the GitHub way: under the hero's button and in the note


def test_the_structured_data_matches_the_page() -> None:
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', PAGE, re.DOTALL)
    app, faq = (json.loads(block) for block in blocks)
    version = next(iter(site_version.versions(PAGE)))
    assert app["softwareVersion"] == version
    assert app["downloadUrl"] == site_version.direct_url(version)
    visible = {
        q: " ".join(re.sub(r"<[^>]+>", "", a).split())
        for q, a in re.findall(r"<summary>(.*?)</summary>\s*<p>(.*?)</p>", PAGE, re.DOTALL)
    }
    for entry in faq["mainEntity"]:  # the FAQ is written twice, word for word (docs/website.md)
        assert visible[entry["name"]] == entry["acceptedAnswer"]["text"], entry["name"]
    assert len(visible) == len(faq["mainEntity"])


def test_no_script_and_no_inline_style() -> None:
    """The Content-Security-Policy allows neither (site/_headers)."""
    assert re.findall(r"<script(?! type=\"application/ld\+json\")", PAGE) == []
    assert " style=" not in PAGE
    assert "onclick" not in PAGE


def test_the_brand_colour_carries_readable_text() -> None:
    assert "--accent: #ff5533;" in STYLES
    assert "--accent-text: #2a0c06;" in STYLES  # dark on coral; white would be 3.1:1


def test_the_tool_moves_every_mention_together() -> None:
    moved = site_version.rewrite(PAGE, "9.8.7", 31)
    assert site_version.versions(moved) == {"9.8.7"}
    assert site_version.sizes(moved) == {"31"}
    assert moved.count(site_version.direct_url("9.8.7")) == PAGE.count(
        site_version.direct_url(next(iter(site_version.versions(PAGE))))
    )
    assert moved.count(LATEST) == 2  # the GitHub links stay version-free
    assert site_version.rewrite(moved, "9.8.7", 31) == moved
