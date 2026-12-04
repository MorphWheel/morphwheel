"""Office files built in code for the tests: nothing binary is checked in.

These are the smallest archives each application opens. ``linked`` adds a picture that lives at
a URL (the network test points it at a listener on 127.0.0.1).
"""

from __future__ import annotations

import zipfile
from pathlib import Path

CT = "http://schemas.openxmlformats.org/package/2006/content-types"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
OD = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
RELS_TYPE = "application/vnd.openxmlformats-package.relationships+xml"


def rels(*rows: tuple[str, str, str, str | None]) -> str:
    """``(id, type suffix, target, mode)`` rows as a ``.rels`` part."""
    body = "".join(
        f'<Relationship Id="{i}" Type="{OD}/{t}" Target="{target}"'
        + (f' TargetMode="{mode}"' if mode else "")
        + "/>"
        for i, t, target, mode in rows
    )
    return f'{HEAD}<Relationships xmlns="{PR}">{body}</Relationships>'


def write(path: Path, parts: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


def docx_parts(
    text: str = "Hello from Morphwheel", *, linked: str | None = None
) -> dict[str, str | bytes]:
    picture = ""
    doc_rels = rels()
    if linked is not None:
        picture = (
            '<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/'
            'drawingml/2006/wordprocessingDrawing"><wp:extent cx="952500" cy="952500"/>'
            '<wp:docPr id="1" name="P"/><a:graphic xmlns:a="http://schemas.openxmlformats.org/'
            'drawingml/2006/main"><a:graphicData uri="http://schemas.openxmlformats.org/'
            'drawingml/2006/picture"><pic:pic xmlns:pic="http://schemas.openxmlformats.org/'
            'drawingml/2006/picture"><pic:nvPicPr><pic:cNvPr id="0" name="P"/><pic:cNvPicPr/>'
            f'</pic:nvPicPr><pic:blipFill><a:blip xmlns:r="{OD}" r:link="rIdL"/><a:stretch>'
            '<a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/>'
            '<a:ext cx="952500" cy="952500"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/>'
            "</a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline>"
            "</w:drawing></w:r></w:p>"
        )
        doc_rels = rels(("rIdL", "image", linked, "External"))
    return {
        "[Content_Types].xml": (
            f'{HEAD}<Types xmlns="{CT}">'
            f'<Default Extension="rels" ContentType="{RELS_TYPE}"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.wordprocessingml.document.main+xml"/></Types>'
        ),
        "_rels/.rels": rels(("rId1", "officeDocument", "word/document.xml", None)),
        "word/document.xml": (
            f'{HEAD}<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p>'
            f"{picture}</w:body></w:document>"
        ),
        "word/_rels/document.xml.rels": doc_rels,
    }


def xlsx_parts(value: str = "Hello from Morphwheel") -> dict[str, str | bytes]:
    return {
        "[Content_Types].xml": (
            f'{HEAD}<Types xmlns="{CT}">'
            f'<Default Extension="rels" ContentType="{RELS_TYPE}"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
        ),
        "_rels/.rels": rels(("rId1", "officeDocument", "xl/workbook.xml", None)),
        "xl/workbook.xml": (
            f'{HEAD}<workbook xmlns="{S}" xmlns:r="{OD}"><sheets>'
            '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": rels(("rId1", "worksheet", "worksheets/sheet1.xml", None)),
        "xl/worksheets/sheet1.xml": (
            f'{HEAD}<worksheet xmlns="{S}"><sheetData><row r="1"><c r="A1" t="inlineStr">'
            f"<is><t>{value}</t></is></c></row></sheetData></worksheet>"
        ),
    }
