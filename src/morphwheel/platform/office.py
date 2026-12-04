"""Which Microsoft Office applications can be driven on this PC (RD-63, DC-2; S19).

Read from the registry only: no Office process is started and no COM object is made in the GUI.
An application counts as found when its automation ProgID (``Word.Application``…) names a class
whose ``LocalServer32`` command points at an executable that exists. A registration left behind
by an uninstall, without the program, is therefore not found.

Rules:

- **Both registry views.** A 64-bit process sees a 32-bit Office's class only through the 32-bit
  view of ``HKEY_CLASSES_ROOT`` (``KEY_WOW64_32KEY``); the 64-bit view is read first.
- **The result is a set of :class:`Engine`**, which the app hands to ``core.catalog`` as the
  complement (``Catalog.unavailable``): a slot that needs a missing application is drawn
  disabled with "Needs Microsoft Office", and the others stay usable.
- Read once at start-up (a few registry reads); installing Office while Morphwheel runs is seen
  at the next start. A conversion on a PC whose Office went away fails with its own toast
  (``APP_UNAVAILABLE``).
"""

from __future__ import annotations

import logging
import re
import winreg
from collections.abc import Callable
from pathlib import Path

from morphwheel.core.catalog import Engine

log = logging.getLogger("morphwheel.platform.office")

PROG_IDS: dict[Engine, str] = {
    Engine.WORD: "Word.Application",
    Engine.EXCEL: "Excel.Application",
    Engine.POWERPOINT: "PowerPoint.Application",
}
VIEWS = (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)

# (sub key under HKEY_CLASSES_ROOT, registry view) -> the key's default value, or None.
Reader = Callable[[str, int], str | None]

_EXE = re.compile(r"^.*?\.exe(?=$|\s)", re.IGNORECASE)


def read_default(sub_key: str, view: int) -> str | None:
    """The default value of ``HKEY_CLASSES_ROOT\\<sub_key>`` in ``view``, if it is a string."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, sub_key, 0, winreg.KEY_QUERY_VALUE | view
        ) as key:
            value, kind = winreg.QueryValueEx(key, "")
    except OSError:
        return None
    if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not isinstance(value, str):
        return None
    return winreg.ExpandEnvironmentStrings(value) if kind == winreg.REG_EXPAND_SZ else value


def server_path(command: str) -> Path | None:
    """The executable of a ``LocalServer32`` command: quoted, or unquoted with spaces in it
    (``C:\\Program Files\\...\\WINWORD.EXE /Automation``)."""
    command = command.strip()
    if command.startswith('"'):
        end = command.find('"', 1)
        return Path(command[1:end]) if end > 1 else None
    match = _EXE.match(command)
    return Path(match.group(0)) if match else None


def find_office(
    read: Reader = read_default, exists: Callable[[Path], bool] = Path.is_file
) -> frozenset[Engine]:
    """The Office applications that can be started for automation here."""
    found: set[Engine] = set()
    for engine, prog_id in PROG_IDS.items():
        path = _locate(prog_id, read)
        if path is not None and exists(path):
            found.add(engine)
            log.info("%s found: %s", prog_id, path)
        else:
            log.info("%s not found", prog_id)
    return frozenset(found)


def _locate(prog_id: str, read: Reader) -> Path | None:
    for view in VIEWS:
        clsid = read(f"{prog_id}\\CLSID", view)
        if not clsid:
            continue
        command = read(f"CLSID\\{clsid.strip()}\\LocalServer32", view)
        if command:
            path = server_path(command)
            if path is not None:
                return path
    return None
