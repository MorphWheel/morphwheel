"""The license texts the frozen app ships (S7; the S0 audit found none in the bundle).

Collected at build time from the installed distributions of the runtime dependencies (their
``dist-info`` license files) plus Python's own ``LICENSE.txt`` and the texts under
``packaging/licenses/`` that a wheel doesn't carry: the ``*.txt`` at its top are Qt's (LGPL-3.0 and
GPL-3.0: the PySide6 wheels ship only the commercial reference file), and each subfolder is a
component of its own (``aom/``: the AV1 encoder inside Pillow's libavif, whose texts Pillow's
license file omits). The spec adds the result to the bundle as ``licenses/<name>/<file>``;
``THIRD_PARTY_NOTICES.md`` is the human summary.

pypdfium2 is collected whole (``WHOLE_TREES``): its wheel carries one text per library compiled
into PDFium, in files named after the library, sorted into folders by the builds they apply to.
The folders for other builds are left out: Android, the musl Linux wheels, and the V8 and XFA
build (the Windows wheel has no JavaScript engine; a test holds that).

``FORBIDDEN_PACKAGES`` are the libraries that must never reach the installer (A6, DC-4, DC-15):
the spec excludes them and refuses to build while one is importable, and the release workflow
checks the same before it builds.

Qt-free and importable by the spec (``packaging/pyinstaller`` put on ``sys.path`` for the import,
then taken off) and by a test.
"""

from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

RUNTIME_DISTRIBUTIONS = (
    "PySide6_Essentials",
    "shiboken6",
    "Pillow",
    "platformdirs",
    "tomli_w",
    "pypdf",
    "pypdfium2",
    "comtypes",
)
# Distributions whose whole ``licenses`` tree ships, less the folders that are for other builds.
WHOLE_TREES = {"pypdfium2": frozenset({"android", "cibw_musl", "pbin_musl", "v8_xfa"})}
# Import names that must never be bundled, and why.
FORBIDDEN_PACKAGES = {
    "pillow_heif": "GPL-2.0 (x265); HEIC is an opt-in download (A6)",
    "fitz": "PyMuPDF, AGPL-3.0 (DC-4)",
    "pymupdf": "AGPL-3.0 (DC-4)",
    "pdf2docx": "needs PyMuPDF, AGPL-3.0 (DC-4)",
    "pypandoc": "pandoc, GPL-2.0-or-later",
    "img2pdf": "LGPL-3.0 (DC-15)",
    "fpdf": "fpdf2, LGPL-3.0 (DC-15)",
}
QT_DISTRIBUTIONS = ("PySide6_Essentials", "shiboken6")  # LGPL-3.0: the text is not in the wheels
_LICENSE_FILE = re.compile(r"(licen[cs]e|copying|notice|authors)", re.IGNORECASE)
_TEXT_SUFFIXES = {"", ".txt", ".md", ".rst"}
EXTRA_TEXTS = Path(__file__).resolve().parents[1] / "licenses"  # packaging/licenses/


def _normalised(name: str) -> str:
    """``tomli_w`` and ``Pillow`` as one style: lowercase, hyphens (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _is_license_text(name: str) -> bool:
    """A license, notice or authors file in a text form; not the commercial-reference stub Qt's
    wheels carry (it grants nothing and would sit beside the real LGPL text)."""
    if name.startswith("LicenseRef-"):
        return False
    return bool(_LICENSE_FILE.search(name)) and Path(name).suffix.lower() in _TEXT_SUFFIXES


class LicenseError(RuntimeError):
    """A dependency without a license text: the build must not ship without one."""


def license_files() -> list[tuple[Path, str]]:
    """``(source path, destination folder)`` pairs for every text, destination relative to
    ``licenses/``. Raises if a runtime dependency has no license file at all."""
    found: list[tuple[Path, str]] = []
    for name in RUNTIME_DISTRIBUTIONS:
        dist = metadata.distribution(name)
        folder = f"{_normalised(dist.metadata['Name'])}-{dist.version}"
        if name in WHOLE_TREES:
            tree = _whole_tree(dist, folder, WHOLE_TREES[name])
            if not tree:
                raise LicenseError(f"{name} {dist.version} ships no license file")
            found += tree
            continue
        files = [
            Path(str(dist.locate_file(f)))
            for f in dist.files or []
            if _is_license_text(Path(str(f)).name)
        ]
        files = [f for f in files if f.is_file()]
        if not files and name not in QT_DISTRIBUTIONS:  # Qt's text comes from packaging/licenses/
            raise LicenseError(f"{name} {dist.version} ships no license file")
        found += [(f, folder) for f in files]
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        raise LicenseError(f"Python's LICENSE.txt not found at {python_license}")
    found.append((python_license, f"Python-{sys.version_info.major}.{sys.version_info.minor}"))
    qt_texts = sorted(EXTRA_TEXTS.glob("*.txt")) if EXTRA_TEXTS.is_dir() else []
    if not qt_texts:  # the test fails on this; the build says it, so a measuring build can run
        print(f"licenses: no Qt texts under {EXTRA_TEXTS}; the bundle must not ship without them")
    found += [(p, "Qt") for p in qt_texts]
    if EXTRA_TEXTS.is_dir():
        for folder in sorted(p for p in EXTRA_TEXTS.iterdir() if p.is_dir()):
            texts = sorted(folder.glob("*.txt"))
            if not texts:
                raise LicenseError(f"{folder} holds no .txt license text")
            found += [(p, folder.name) for p in texts]
    return found


def _whole_tree(
    dist: metadata.Distribution, folder: str, skip: frozenset[str]
) -> list[tuple[Path, str]]:
    """Every file under the distribution's ``licenses`` folder, keeping its subfolders, except
    those under a folder named in ``skip``."""
    found: list[tuple[Path, str]] = []
    for f in dist.files or []:
        parts = Path(str(f)).parts
        if "licenses" not in parts or not parts[0].endswith(".dist-info"):
            continue
        inside = parts[parts.index("licenses") + 1 :]
        if not inside or skip.intersection(inside[:-1]):
            continue
        src = Path(str(dist.locate_file(f)))
        if src.is_file():
            found.append((src, "/".join((folder, *inside[:-1]))))
    return found


def forbidden_present() -> list[str]:
    """The forbidden packages that are importable here, each with its reason."""
    from importlib.util import find_spec

    return [f"{name}: {why}" for name, why in FORBIDDEN_PACKAGES.items() if find_spec(name)]


def datas() -> list[tuple[str, str]]:
    """PyInstaller ``datas`` entries: each text under ``licenses/<folder>/``."""
    return [(str(src), f"licenses/{folder}") for src, folder in license_files()]


if __name__ == "__main__":  # the release workflow: python bundle_licenses.py --check-forbidden
    if sys.argv[1:] != ["--check-forbidden"]:
        sys.exit("usage: bundle_licenses.py --check-forbidden")
    present = forbidden_present()
    for line in present:
        print(f"installed in the build environment, and never bundled: {line}")
    sys.exit(1 if present else 0)
