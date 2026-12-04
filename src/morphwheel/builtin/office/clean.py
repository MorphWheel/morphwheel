"""The private copy that Office opens: the original's parts, with nothing that reaches out (RD-65).

Office never opens the user's file. This module writes a copy of it into a private folder, and
the copy is what Office opens, read-only. Writing the copy is also where it is cleaned:

- **Every relationship that points outside the file is pointed nowhere.** A ``.rels`` part lists
  the file's relationships; one marked ``TargetMode="External"``, or whose target is an absolute
  address whatever its mode says (a URL, a ``\\\\server\\share`` path, a drive path), makes
  Office fetch it on open: a remote template, a linked picture, a linked workbook, a linked
  object. Its target becomes a local path that doesn't exist (``BLOCKED_TARGET``). Hyperlinks
  are kept: Office doesn't follow them, and the PDF keeps them as links. Proven by the spike
  and S19's: a linked picture in a ``.docx``, ``.xlsx`` and ``.pptx`` made 1, 1 and 0 requests
  as is, and none after cleaning.
- **A file with macros or controls is refused** (``ActiveContentError``): a ``vbaProject.bin``,
  a macro-enabled content type, or ActiveX parts. Macros are also switched off in Office itself;
  this catches a ``.docm`` renamed to ``.docx`` before Office starts.
- **A file with an embedded web page or foreign document is refused** (``ActiveContentError``):
  an ``altChunk`` relationship, or a part declared as HTML, XHTML, MHT or RTF. Word imports such
  a chunk while opening, and an HTML chunk's picture was fetched from its URL (S19 review: three
  requests from a cleaned copy); its content isn't a relationship, so it can't be cleaned.
- **An OLE2 file under an Office name** is either an encrypted package (a password,
  ``PasswordProtectedError``) or an old binary file renamed (``UnreadableInputError``). Neither is
  opened.

The parts are copied as they are, member by member and streamed, except the ``.rels`` parts that
change, which are written again from what was parsed. Nothing is extracted to the disk: part
names are never paths here, so a hostile name can't escape the folder.

Limits keep a hostile archive from costing more than a real document: ``MAX_MEMBERS`` parts,
``MAX_UNPACKED`` bytes declared in all (the reader never inflates a member past its declared
size), and ``MAX_RELS`` bytes for one ``.rels`` part.
"""

from __future__ import annotations

import re
import shutil
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from urllib.parse import unquote
from xml.sax.saxutils import quoteattr

from morphwheel.plugins.api import (
    ActiveContentError,
    PasswordProtectedError,
    UnreadableInputError,
)

MAX_MEMBERS = 20_000
MAX_UNPACKED = 4 * 1024**3
MAX_RELS = 16 * 1024**2
BLOCKED_TARGET = "file:///C:/Morphwheel-blocked/none"

_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_HYPERLINK_TYPES = frozenset(
    {
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        "http://purl.oclc.org/ooxml/officeDocument/relationships/hyperlink",  # strict
    }
)
_ABSOLUTE = re.compile(r"^(?:[a-z][a-z0-9+.\-]*:|[\\/]{2})", re.IGNORECASE)  # scheme, drive, UNC
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_CHUNK_TYPE = "/afchunk"  # the end of an altChunk relationship's type, in both namespaces
# Content types Word imports as a document of their own (an altChunk's formats).
_FOREIGN_CONTENT = (
    "text/html",
    "application/xhtml+xml",
    "message/rfc822",
    "multipart/related",
    "application/rtf",
    "text/rtf",
)
_XML_NS = "{http://www.w3.org/XML/1998/namespace}"
_ENCRYPTED_STREAM = "EncryptedPackage".encode("utf-16-le")
_CHUNK = 1024 * 1024


def private_copy(source: Path, copy: Path) -> int:
    """Write the cleaned copy of ``source`` to ``copy`` (a new file); return how many
    relationships were pointed nowhere. Raises a ``ConversionError`` for a file it won't copy."""
    with source.open("rb") as f:
        head = f.read(len(_OLE2_MAGIC))
    if head == _OLE2_MAGIC:
        if _holds(source, _ENCRYPTED_STREAM):
            raise PasswordProtectedError("an encrypted Office package")
        raise UnreadableInputError("an old binary Office file under a new name")
    try:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            _check(members)
            _refuse_active_content(archive, members)
            blocked = 0
            with zipfile.ZipFile(copy, "x", zipfile.ZIP_DEFLATED, allowZip64=True) as out:
                for info in members:
                    if _is_rels(info.filename):
                        text, count = _clean_rels(archive.read(info))
                        if count:
                            blocked += count
                            out.writestr(_fresh(info), text)
                            continue
                    with (
                        archive.open(info) as src,
                        out.open(_fresh(info), "w") as dst,
                    ):
                        shutil.copyfileobj(src, dst, _CHUNK)
            return blocked
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        EOFError,
        NotImplementedError,
        zlib.error,  # a damaged compressed part
        RuntimeError,  # a part with zip encryption ("File is encrypted")
    ) as e:
        raise UnreadableInputError(f"not a readable Office file: {e}") from None


def _check(members: list[zipfile.ZipInfo]) -> None:
    if len(members) > MAX_MEMBERS:
        raise UnreadableInputError(f"{len(members)} parts, more than {MAX_MEMBERS}")
    if sum(m.file_size for m in members) > MAX_UNPACKED:
        raise UnreadableInputError("the parts unpack to more than the limit")
    for m in members:
        if _is_rels(m.filename) and m.file_size > MAX_RELS:
            raise UnreadableInputError("a relationship part larger than the limit")


def _refuse_active_content(archive: zipfile.ZipFile, members: list[zipfile.ZipInfo]) -> None:
    for m in members:
        name = _part_name(m.filename)
        if name.endswith(("vbaproject.bin", "vbadata.xml")) or "/activex/" in f"/{name}":
            raise ActiveContentError(f"the part {name!r} is macros or a control")
    types = next((m for m in members if _part_name(m.filename) == "[content_types].xml"), None)
    if types is None:
        raise UnreadableInputError("no [Content_Types].xml: not an Office file")
    if types.file_size > MAX_RELS:
        raise UnreadableInputError("[Content_Types].xml larger than the limit")
    declared = archive.read(types).decode("utf-8", "replace").lower()
    if "macroenabled" in declared or "vbaproject" in declared or "activex" in declared:
        raise ActiveContentError("a macro-enabled or ActiveX content type")
    for m in members:  # before anything is written: an altChunk is refused, not cleaned
        if (
            _is_rels(m.filename)
            and _CHUNK_TYPE in archive.read(m).decode("utf-8", "replace").lower()
        ):
            raise ActiveContentError("an altChunk: a web page or document Word would import")
    foreign = next((t for t in _FOREIGN_CONTENT if t in declared), None)
    if foreign is not None:
        raise ActiveContentError(f"a part declared as {foreign}: an embedded web page or document")


def _clean_rels(data: bytes) -> tuple[bytes, int]:
    """The part written again with every outward relationship pointed nowhere, and how many."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise UnreadableInputError(f"a relationship part doesn't parse: {e}") from None
    if root.tag != f"{{{_REL_NS}}}Relationships":
        raise UnreadableInputError(f"an unexpected relationship part: {root.tag!r}")
    rows: list[dict[str, str]] = []
    blocked = 0
    for child in root:
        if child.tag != f"{{{_REL_NS}}}Relationship":
            raise UnreadableInputError(
                f"an unexpected element in a relationship part: {child.tag!r}"
            )
        # A namespaced attribute is written back by its prefix (``xml:``) or, unknown, left out:
        # Office reads Id, Type, Target and TargetMode only.
        attrs = {
            (f"xml:{k[len(_XML_NS) :]}" if k.startswith(_XML_NS) else k): v
            for k, v in child.attrib.items()
            if not k.startswith("{") or k.startswith(_XML_NS)
        }
        target = attrs.get("Target", "").strip()
        external = attrs.get("TargetMode", "").strip().lower() == "external"
        if (external or _ABSOLUTE.match(target)) and attrs.get("Type") not in _HYPERLINK_TYPES:
            attrs["Target"] = BLOCKED_TARGET
            attrs["TargetMode"] = "External"
            blocked += 1
        rows.append(attrs)
    if not blocked:
        return data, 0
    body = "".join(
        "<Relationship" + "".join(f" {k}={quoteattr(v)}" for k, v in row.items()) + "/>"
        for row in rows
    )
    text = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
        f'<Relationships xmlns="{_REL_NS}">{body}</Relationships>'
    )
    return text.encode("utf-8"), blocked


def _part_name(member: str) -> str:
    """A part's name as Office reads it: percent-decoded, case-insensitive, no leading slash."""
    return unquote(member).replace("\\", "/").lstrip("/").lower()


def _is_rels(member: str) -> bool:
    return _part_name(member).endswith(".rels")


def _fresh(info: zipfile.ZipInfo) -> zipfile.ZipInfo:
    """The member's name and time, compressed anew (its old sizes and flags don't apply)."""
    copy = zipfile.ZipInfo(info.filename, date_time=info.date_time)
    copy.compress_type = zipfile.ZIP_DEFLATED
    copy.external_attr = info.external_attr
    # The size it will have, so ZIP64 is used only for a part that needs it: Office doesn't
    # open an archive whose every part has ZIP64 records.
    copy.file_size = info.file_size
    return copy


def _holds(path: Path, needle: bytes) -> bool:
    """Whether ``needle`` occurs anywhere in the file (read in chunks)."""
    tail = b""
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            window = tail + chunk
            if needle in window:
                return True
            tail = window[-(len(needle) - 1) :]  # what a match may still start in
    return False
