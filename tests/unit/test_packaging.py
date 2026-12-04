"""The packaging inputs that a test can hold (S7): the version resource and the license texts.

The build itself is proven by a real PyInstaller run (the S7 report), not here.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

import morphwheel

ROOT = Path(__file__).resolve().parents[2]
PACKAGING = ROOT / "packaging" / "pyinstaller"
sys.path.insert(0, str(PACKAGING))
from bundle_licenses import (  # noqa: E402
    FORBIDDEN_PACKAGES,
    QT_DISTRIBUTIONS,
    RUNTIME_DISTRIBUTIONS,
    WHOLE_TREES,
    datas,
    forbidden_present,
    license_files,
)

sys.path.pop(0)


def test_the_version_resource_matches_the_package_version() -> None:
    """``file_version_info.txt`` is committed; it must not drift from ``__version__``."""
    text = (PACKAGING / "file_version_info.txt").read_text(encoding="utf-8")
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", morphwheel.__version__)
    assert match is not None
    numbers = tuple(int(n) for n in match.groups())
    assert f"filevers=({numbers[0]}, {numbers[1]}, {numbers[2]}, 0)" in text
    assert f"prodvers=({numbers[0]}, {numbers[1]}, {numbers[2]}, 0)" in text
    assert f"StringStruct('ProductVersion', '{morphwheel.__version__}')" in text
    assert f"StringStruct('FileVersion', '{numbers[0]}.{numbers[1]}.{numbers[2]}.0')" in text


def test_every_runtime_dependency_ships_a_license_text() -> None:
    pairs = license_files()
    folders = {folder.lower().replace("-", "_") for _, folder in pairs}
    for name in RUNTIME_DISTRIBUTIONS:
        if name in QT_DISTRIBUTIONS:
            continue  # LGPL-3.0: no grant text in the wheels; packaging/licenses/ (next test)
        assert any(f.startswith(name.lower().replace("-", "_")) for f in folders), name
    assert any(f.startswith("python_3.") for f in folders)
    shipped = {(folder, src.name) for src, folder in pairs}
    for src, folder in pairs:
        assert src.is_file()
        if src.stat().st_size > 100:  # a text, not an empty file (Qt ships a 470-byte reference)
            continue
        # PDFium's wheel points at a shared text instead of repeating it: that text must ship.
        line = src.read_text(encoding="utf-8").strip()
        assert line.startswith("#include ./"), (src.name, line)
        target = line.removeprefix("#include ./")
        assert (f"{folder}/{target.rsplit('/', 1)[0]}", target.rsplit("/", 1)[1]) in shipped


def test_qt_license_texts_are_bundled() -> None:
    """PySide6's wheels carry only the commercial reference; the LGPL-3.0 and GPL-3.0 texts live
    under packaging/licenses/ (from gnu.org, verbatim) and must both reach the bundle."""
    qt_texts = {src.name: src for src, folder in license_files() if folder == "Qt"}
    assert sorted(qt_texts) == ["GPL-3.0.txt", "LGPL-3.0.txt"]
    lgpl = qt_texts["LGPL-3.0.txt"].read_text(encoding="utf-8")
    gpl = qt_texts["GPL-3.0.txt"].read_text(encoding="utf-8")
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in lgpl
    assert "GNU GENERAL PUBLIC LICENSE" in gpl
    assert lgpl.count("Version 3, 29 June 2007") == gpl.count("Version 3, 29 June 2007") == 1
    assert "END OF TERMS AND CONDITIONS" in gpl  # the whole text, not a stub


def test_the_extra_texts_are_bundled_per_folder() -> None:
    """``packaging/licenses/<folder>/*.txt`` reaches ``licenses/<folder>/``: today aom's LICENSE and
    PATENTS (the AV1 encoder compiled into Pillow's libavif; Pillow's license file omits them)."""
    aom = {src.name: src for src, folder in license_files() if folder == "aom"}
    assert sorted(aom) == ["LICENSE.txt", "PATENTS.txt"]
    assert "Alliance for Open Media" in aom["LICENSE.txt"].read_text(encoding="utf-8")
    assert "Patent License 1.0" in aom["PATENTS.txt"].read_text(encoding="utf-8")


def test_pillow_carries_no_gpl_or_lgpl_codec() -> None:
    """Pillow's SBOM lists libimagequant (GPL-3.0) and FriBiDi (LGPL-2.1) among the libraries its
    wheels *may* link; the Windows wheel links neither, and THIRD_PARTY_NOTICES.md says so. A
    Pillow upgrade that brings one in is the A6 class of problem and must fail here first. The aom
    encoder and dav1d decoder are what the notices name for AVIF."""
    from PIL import _avif, features

    assert features.check("libimagequant") is False
    assert features.check("raqm") is False  # raqm is what pulls FriBiDi in
    assert _avif.encoder_codec_available("aom") is True
    assert _avif.decoder_codec_available("dav1d") is True
    for codec in ("rav1e", "svt"):
        assert _avif.encoder_codec_available(codec) is False, codec  # not in the notices


def test_pdfiums_texts_ship_as_the_wheel_lays_them_out() -> None:
    """One text per library compiled into pdfium.dll, in the wheel's own folders, so a text that
    includes a shared one still finds it. The folders for other builds are left out."""
    pdfium = {
        f"{folder.split('/', 1)[1]}/{src.name}"
        for src, folder in license_files()
        if folder.startswith("pypdfium2-") and "/" in folder
    }
    for name in (
        "LICENSES/BSD-3-Clause.txt",
        "LICENSES/Apache-2.0.txt",
        "BUILD_LICENSES/pdfium.txt",
        "BUILD_LICENSES/freetype.txt",
        "BUILD_LICENSES/icu.txt",
        "BUILD_LICENSES/libjpeg_turbo.ijg",  # not a .txt, and no "license" in its name
        "BUILD_LICENSES/SHARED/Apache-2.0.txt",
        "BUILD_LICENSES/all_except_musl/llvm-libc.txt",
        "BUILD_LICENSES/pbin_and_sbuild/libyuv.txt",
    ):
        assert name in pdfium, name
    assert len(pdfium) >= 25
    for folder in WHOLE_TREES["pypdfium2"]:
        assert not any(f"/{folder}/" in name for name in pdfium), folder
    assert not any("v8" in name.lower() for name in pdfium)


def test_the_pdfium_build_has_no_javascript_engine() -> None:
    """A6's question for PDFium, answered by the wheel's own build record: no V8, no XFA. A
    script in a PDF then has nothing to run it. An upgrade that changes this must fail here."""
    import json

    import pypdfium2_raw

    record = json.loads(
        (Path(pypdfium2_raw.__file__).parent / "version.json").read_text(encoding="utf-8")
    )
    assert record["flags"] == []
    dll = Path(pypdfium2_raw.__file__).parent / "pdfium.dll"
    assert dll.is_file()
    assert dll.stat().st_size < 12 * 1024 * 1024  # a V8 build is several times this
    assert b"v8::" not in dll.read_bytes()


def test_nothing_forbidden_can_reach_the_build() -> None:
    """The spec excludes every forbidden package and proves it after the analysis; the release
    workflow refuses to build with one installed. Only pillow-heif may be here (the heic extra,
    for the tests)."""
    for name in ("pillow_heif", "pymupdf", "fitz", "pdf2docx", "pypandoc", "img2pdf", "fpdf"):
        assert name in FORBIDDEN_PACKAGES, name
    assert {line.split(":")[0] for line in forbidden_present()} <= {"pillow_heif"}
    spec = (PACKAGING / "morphwheel.spec").read_text(encoding="utf-8")
    assert "*FORBIDDEN_PACKAGES," in spec.split("EXCLUDES = [")[1].split("]")[0]
    assert "& set(FORBIDDEN_PACKAGES)" in spec
    for name in ("cryptography", "Crypto"):  # pypdf would use either if it found one
        assert f'"{name}",' in spec.split("EXCLUDES = [")[1].split("]")[0], name
    assert "the GUI analysis pulled in a PDF library (R5)" in spec


def test_every_bundled_plugin_is_in_the_build() -> None:
    """Its manifest as a data file for the GUI, its converter imported by the worker's entry."""
    from morphwheel.plugins.discovery import BUILTIN_IDS
    from morphwheel.plugins.manifest import bundled_manifest

    spec = (PACKAGING / "morphwheel.spec").read_text(encoding="utf-8")
    entry = (PACKAGING / "worker_entry.py").read_text(encoding="utf-8")
    listed = spec.split("BUNDLED_PLUGINS = (")[1].split(")")[0]
    assert {name.strip(' "') for name in listed.split(",") if name.strip()} == BUILTIN_IDS
    for plugin_id in BUILTIN_IDS:
        module = bundled_manifest(plugin_id).plugin.entry.partition(":")[0]
        assert f"import {module}\n" in entry, module


def test_the_datas_land_under_licenses() -> None:
    for src, dest in datas():
        assert Path(src).is_file()
        assert dest.startswith("licenses/")
        assert "\\" not in dest


def test_the_runtime_distribution_list_matches_pyproject() -> None:
    """Every runtime dependency ships a text, and nothing is listed that pyproject doesn't pin."""
    with (ROOT / "pyproject.toml").open("rb") as f:
        pinned = {
            re.split(r"[=<>!~ ]", dep, maxsplit=1)[0].lower().replace("-", "_")
            for dep in tomllib.load(f)["project"]["dependencies"]
        }
    listed = {name.lower() for name in RUNTIME_DISTRIBUTIONS}
    assert listed == pinned | {"shiboken6"}  # PySide6's own dependency, pulled in by it
