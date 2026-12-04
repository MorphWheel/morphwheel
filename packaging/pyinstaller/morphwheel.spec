# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Morphwheel (phase-4 §8): onedir, no UPX, version resource, two executables.

- ``morphwheel.exe``: the GUI, windowed, from ``src/morphwheel/__main__.py``.
- ``morphwheel-worker.exe`` (decision A5a): the Qt-free worker, from ``worker_entry.py``, built from
  its own Analysis that excludes PySide6, so PyInstaller's PySide6 runtime hook never runs in a
  worker (S0 finding 1). Both share one ``_internal`` folder.
- The builtin plugin's ``plugin.toml`` ships as a data file beside the code (read by path, R5).
- The wheel's four Fluent icons (``ui/wheel/fluent/*.svg``, RD-36) and the windows' five
  (``ui/fluent/*.svg``, RD-44) ship the same way, read by path through ``qsvg``. ``--worker-check`` fails if one doesn't load.

S0 built the drag probe from this spec; the probe now runs from source only. S7 finalizes the spec:
the icon (``assets/icon/morphwheel.ico``, rendered by ``tools/make_icon.py`` from the same painter
the windows use), the license texts under ``licenses/`` (``bundle_licenses.py`` beside this file), and
the two Qt image-format plugins the app may load (``qsvg`` for the Fluent icons, ``qico``); the
rest of ``imageformats`` stays out, as the S0 trim decided (images go through Pillow).

Build from the repo root::

    .venv\\Scripts\\pyinstaller.exe packaging\\pyinstaller\\morphwheel.spec --noconfirm ^
        --distpath packaging\\output\\dist --workpath packaging\\output\\build

Then check the workers in the frozen build (A5a): ``dist\\morphwheel\\morphwheel.exe --worker-check``
writes one line per worker to ``%LOCALAPPDATA%\\Morphwheel\\logs\\morphwheel.log`` with the worker's
executable and ``qt_loaded``, and exits 0 only when every worker came up Qt-free and the wheel's
icons load.
"""

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

HERE = Path(SPECPATH).resolve()  # noqa: F821 - SPECPATH is injected by PyInstaller
sys.path.insert(0, str(HERE))
from bundle_licenses import FORBIDDEN_PACKAGES, forbidden_present  # noqa: E402
from bundle_licenses import datas as license_datas  # noqa: E402

sys.path.remove(str(HERE))
ROOT = HERE.parents[1]
SRC = ROOT / "src"
ICON = ROOT / "assets" / "icon" / "morphwheel.ico"  # S7: the exe and the installer share it

GUI_ENTRY = SRC / "morphwheel" / "__main__.py"
WORKER_ENTRY = HERE / "worker_entry.py"
NAME = "morphwheel"
WORKER_NAME = "morphwheel-worker"
VERSION_FILE = str(HERE / "file_version_info.txt")

EXCLUDES = [
    # Never bundled: pillow-heif (GPLv2, A6), PyMuPDF (AGPL, DC-4), the LGPL PDF writers (DC-15).
    *FORBIDDEN_PACKAGES,
    # pypdf uses either when it finds one, for AES-encrypted PDFs. Combine refuses every
    # encrypted PDF, so neither is wanted, and a build must not differ by what happens to be
    # installed beside it.
    "cryptography",
    "Crypto",
    # Qt modules Morphwheel doesn't use (keeps the build small; revisit if a sprint needs one).
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtDesigner",
    "PySide6.QtUiTools",
    "PySide6.QtHelp",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtXml",
    "PySide6.QtConcurrent",
    "PySide6.QtPrintSupport",
    "PySide6.QtDBus",
    "tkinter",
]
# The worker must not contain Qt at all (R2, A5a).
WORKER_EXCLUDES = [*EXCLUDES, "PySide6", "shiboken6"]

# The bundled plugins' manifests: the GUI reads them by path and never imports the code (R5).
BUNDLED_PLUGINS = ("pillow_images", "office", "pdf_tools")
DATAS = [
    (str(SRC / "morphwheel" / "builtin" / plugin / "plugin.toml"), f"morphwheel/builtin/{plugin}")
    for plugin in BUNDLED_PLUGINS
]
FLUENT = SRC / "morphwheel" / "ui" / "wheel" / "fluent"
if not any(FLUENT.glob("*.svg")):  # an empty glob would abort the build without a word on why
    raise SystemExit(f"morphwheel.spec: the wheel's icons are missing from {FLUENT}")
DATAS.append((str(FLUENT / "*.svg"), "morphwheel/ui/wheel/fluent"))  # RD-36
SYMBOLS = SRC / "morphwheel" / "ui" / "fluent"  # the windows' icons (RD-44), the same way
if not any(SYMBOLS.glob("*.svg")):
    raise SystemExit(f"morphwheel.spec: the windows' icons are missing from {SYMBOLS}")
DATAS.append((str(SYMBOLS / "*.svg"), "morphwheel/ui/fluent"))
DATAS += license_datas()  # S7: every runtime dependency's text, Python's, Qt's
TRANSLATIONS = SRC / "morphwheel" / "i18n" / "translations"
if any(TRANSLATIONS.glob("*.qm")):  # tools/translations.py release; an empty glob aborts
    DATAS.append((str(TRANSLATIONS / "*.qm"), "morphwheel/i18n/translations"))

gui = Analysis(  # noqa: F821
    [str(GUI_ENTRY)],
    pathex=[str(SRC)],
    datas=DATAS,
    excludes=EXCLUDES,
    noarchive=False,
)
# comtypes is imported on the first Office task, never at the worker's start (S19), so
# PyInstaller can't see it: listed here, without its own tests.
COMTYPES = collect_submodules("comtypes", filter=lambda name: ".test" not in name)
worker = Analysis(  # noqa: F821
    [str(WORKER_ENTRY)],
    pathex=[str(SRC)],
    hiddenimports=COMTYPES,
    excludes=WORKER_EXCLUDES,
    noarchive=False,
)

# Native files Morphwheel never uses (S0 audit, ~28 MB). The wheel paints with QPainter's raster
# engine, images go through Pillow, and Qt makes no TLS connections. The "-3-x64" OpenSSL pair is
# whatever copy PyInstaller found on PATH for Qt's TLS backend (Git's MinGW build on the dev box),
# and nothing else imports it.
DROP_FILES = {"opengl32sw.dll", "libcrypto-3-x64.dll", "libssl-3-x64.dll", "qdirect2d.dll"}
DROP_DIRS = ("plugins/tls/", "plugins/imageformats/", "plugins/generic/", "plugins/networkinformation/")
KEEP_PLUGINS = (  # S7: SVG icons (the S4 carry-over) and .ico files, if ever loaded; by full path
    "plugins/imageformats/qsvg.dll",
    "plugins/imageformats/qico.dll",
)

# Python's own OpenSSL must stay: the frozen _ssl.pyd and _hashlib.pyd import exactly these, and the
# opt-in HEIC download (A6) uses urllib over HTTPS. Other copies with the same names are on PATH, so
# the build also checks that they come from this interpreter (RF-1).
PYTHON_OPENSSL = ("libcrypto-3.dll", "libssl-3.dll")
PYTHON_DLLS = os.path.normcase(os.path.realpath(os.path.join(sys.base_prefix, "DLLs")))


def _name(dest: str) -> str:
    return dest.replace("\\", "/").rsplit("/", 1)[-1].lower()


def _keep(dest: str) -> bool:
    dest = dest.replace("\\", "/")
    if dest.lower().endswith(KEEP_PLUGINS):
        return True
    return _name(dest) not in DROP_FILES and not any(d in dest for d in DROP_DIRS)


gui.binaries = [b for b in gui.binaries if _keep(b[0])]
worker.binaries = [b for b in worker.binaries if _keep(b[0])]

for dll in PYTHON_OPENSSL:
    sources = [src for dest, src, _ in gui.binaries if _name(dest) == dll]
    if [os.path.normcase(os.path.realpath(os.path.dirname(s))) for s in sources] != [PYTHON_DLLS]:
        raise SystemExit(f"morphwheel.spec: bundle {dll} once, from {PYTHON_DLLS}; got {sources}")

# The kept plugins need their Qt module beside them, or they fail to load without a word.
gui_dests = {dest.replace("\\", "/").lower() for dest, _, _ in gui.binaries}
missing = [p for p in KEEP_PLUGINS if not any(d.endswith(p) for d in gui_dests)]
if missing:
    raise SystemExit(f"morphwheel.spec: image-format plugins missing: {missing}")
if not any(d.endswith("/qt6svg.dll") for d in gui_dests):
    raise SystemExit("morphwheel.spec: qsvg.dll is kept but Qt6Svg.dll was not collected")

# The worker's own analysis must be Qt-free before anything is built (R2, A5a).
qt_in_worker = sorted(
    {m for m in worker.pure.filenames() if m.split(".")[0] in ("PySide6", "shiboken6")}
    if hasattr(worker.pure, "filenames")
    else {name for name, _, _ in worker.pure if name.split(".")[0] in ("PySide6", "shiboken6")}
)
if qt_in_worker:
    raise SystemExit(f"morphwheel.spec: the worker analysis pulled in Qt: {qt_in_worker[:5]}")


def _top_names(analysis) -> set[str]:
    pure = analysis.pure
    names = pure.filenames() if hasattr(pure, "filenames") else [name for name, _, _ in pure]
    return {name.split(".")[0] for name in names}


# Nothing forbidden in either executable, whatever the build environment has installed (A6,
# DC-4, DC-15). The excludes above are what keeps them out; this is the proof.
for label, analysis in (("GUI", gui), ("worker", worker)):
    bundled = sorted(_top_names(analysis) & set(FORBIDDEN_PACKAGES))
    if bundled:
        raise SystemExit(f"morphwheel.spec: the {label} analysis pulled in {bundled}")
for line in forbidden_present():
    print(f"morphwheel.spec: installed here and excluded from the build: {line}")

# The PDF libraries are converter code: the worker has them, the GUI never imports them (R5).
PDF_LIBRARIES = {"pypdf", "pypdfium2", "pypdfium2_raw"}
if _top_names(gui) & PDF_LIBRARIES:
    raise SystemExit("morphwheel.spec: the GUI analysis pulled in a PDF library (R5)")
if not PDF_LIBRARIES <= _top_names(worker):
    raise SystemExit("morphwheel.spec: the worker analysis is missing a PDF library")
if not any(_name(dest) == "pdfium.dll" for dest, _, _ in [*worker.binaries, *worker.datas]):
    raise SystemExit("morphwheel.spec: pdfium.dll was not collected for the worker")
# comtypes drives the user's Office from the worker only (S19, R5).
if "comtypes" in _top_names(gui):
    raise SystemExit("morphwheel.spec: the GUI analysis pulled in comtypes (R5)")
if "comtypes" not in _top_names(worker):
    raise SystemExit("morphwheel.spec: the worker analysis is missing comtypes")

gui_pyz = PYZ(gui.pure)  # noqa: F821
worker_pyz = PYZ(worker.pure)  # noqa: F821

gui_exe = EXE(  # noqa: F821
    gui_pyz,
    gui.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    upx=False,
    version=VERSION_FILE,
    icon=str(ICON),
)
worker_exe = EXE(  # noqa: F821
    worker_pyz,
    worker.scripts,
    [],
    exclude_binaries=True,
    name=WORKER_NAME,
    console=False,
    upx=False,
    version=VERSION_FILE,
    icon=str(ICON),  # Task Manager shows the workers under the same mark
)
coll = COLLECT(  # noqa: F821
    gui_exe,
    gui.binaries,
    gui.datas,
    worker_exe,
    worker.binaries,
    worker.datas,
    upx=False,
    name=NAME,
)
