"""The bundled Office converter as the GUI sees it (S19): the manifest and the wheel plan.

The GUI reads ``plugin.toml`` only (R5). The plans are made from the three real manifests, as the
app builds its catalog, with and without each Office application (RD-63 DC-2/3, RD-71).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from morphwheel.core.catalog import Catalog, Engine, PlanStatus, Reason, SlotPos, SlotStatus
from morphwheel.core.formats import FileInfo, FormatId
from morphwheel.plugins.api import API_VERSION
from morphwheel.plugins.discovery import BUILTIN_IDS, discover
from morphwheel.plugins.manifest import (
    BUILTIN_PLUGIN_ID,
    OFFICE_PLUGIN_ID,
    PDF_TOOLS_PLUGIN_ID,
    builtin_manifest,
    bundled_manifest,
)
from morphwheel.plugins.registry import build_registry
from morphwheel.settings.model import PluginPrefs

F = FormatId
OFFICE = bundled_manifest(OFFICE_PLUGIN_ID)
PDF_TOOLS = bundled_manifest(PDF_TOOLS_PLUGIN_ID)
IMAGES = builtin_manifest()
DOCUMENTS = {F.DOCX: Engine.WORD, F.XLSX: Engine.EXCEL, F.PPTX: Engine.POWERPOINT}


def info(name: str, fmt: FormatId) -> FileInfo:
    return FileInfo(Path("C:/d") / name, fmt)


def catalog(found: frozenset[Engine] = frozenset(Engine)) -> Catalog:
    return Catalog.of(
        [*IMAGES.targets, *PDF_TOOLS.targets, *OFFICE.targets],
        unavailable=frozenset(Engine) - found,
    )


# --------------------------------------------------------------------------- the manifest
def test_the_manifest_declares_one_pdf_target_per_application() -> None:
    assert OFFICE.is_builtin
    assert OFFICE.plugin.api == API_VERSION
    assert OFFICE.plugin.entry == "morphwheel.builtin.office.converter:OfficeConverter"
    assert {(t.id, t.output_format, t.slot) for t in OFFICE.targets} == {("pdf", F.PDF, SlotPos.SW)}
    assert {next(iter(t.accepts)): t.requires for t in OFFICE.targets} == DOCUMENTS


def test_rtf_csv_and_the_old_formats_are_left_out() -> None:
    """RD-68 and RD-71: Office can reach the network from an RTF or a CSV, and the old binary
    formats can't be cleaned of remote references."""
    accepted = {f for t in OFFICE.targets for f in t.accepts}
    assert accepted == set(DOCUMENTS)
    for fmt in (F.RTF, F.CSV, F.DOC, F.XLS, F.PPT):
        assert catalog().route("pdf", fmt) is None


def test_all_three_bundled_plugins_are_offered(tmp_path: Path) -> None:
    assert frozenset({BUILTIN_PLUGIN_ID, PDF_TOOLS_PLUGIN_ID, OFFICE_PLUGIN_ID}) == BUILTIN_IDS
    offered = discover(tmp_path / "plugins")
    assert [m.plugin.id for m in offered.plugins] == ["pillow_images", "office", "pdf_tools"]
    registry = build_registry(offered, PluginPrefs())
    assert {t.provider for t in registry.targets} == {"office", "pdf_tools", "pillow_images"}
    Catalog.of(registry.targets)  # the three "pdf" members merge; no slot is claimed twice


# --------------------------------------------------------------------------- the wheel plan
@pytest.mark.parametrize("fmt", list(DOCUMENTS))
def test_a_document_drag_offers_pdf_on_its_slot(fmt: FormatId) -> None:
    plan = catalog().plan([info(f"report.{fmt.value}", fmt)])
    assert plan.status is PlanStatus.OK
    pdf = plan.slots[SlotPos.SW]
    assert pdf.enabled
    assert pdf.target is not None
    assert pdf.target.label == "PDF"
    assert catalog().route("pdf", fmt).provider == "office"  # type: ignore[union-attr]


@pytest.mark.parametrize(("fmt", "engine"), list(DOCUMENTS.items()))
def test_without_its_application_the_slot_says_what_it_needs(fmt: FormatId, engine: Engine) -> None:
    plan = catalog(frozenset(Engine) - {engine}).plan([info(f"r.{fmt.value}", fmt)])
    pdf = plan.slots[SlotPos.SW]
    assert pdf.status is SlotStatus.INCOMPATIBLE
    assert (pdf.reason, pdf.engine) == (Reason.NEEDS_ENGINE, engine)


def test_another_missing_application_doesnt_matter() -> None:
    plan = catalog(frozenset({Engine.WORD})).plan([info("r.docx", F.DOCX)])
    assert plan.slots[SlotPos.SW].enabled


def test_a_document_and_an_image_together_go_to_pdf_each_its_own_way() -> None:
    """DC-7: only what every file can take. PDF is one action with a member for each."""
    c = catalog()
    plan = c.plan([info("r.docx", F.DOCX), info("a.jpg", F.JPEG)])
    assert plan.slots[SlotPos.SW].enabled
    assert c.route("pdf", F.DOCX).provider == "office"  # type: ignore[union-attr]
    assert c.route("pdf", F.JPEG).provider != "office"  # type: ignore[union-attr]
    without_word = catalog(frozenset({Engine.EXCEL, Engine.POWERPOINT}))
    blocked = without_word.plan([info("r.docx", F.DOCX), info("a.jpg", F.JPEG)])
    assert blocked.slots[SlotPos.SW].reason is Reason.NEEDS_ENGINE


def test_a_document_is_never_combined() -> None:
    """Combine is the PDF tools', which don't take documents (RD-67d)."""
    plan = catalog().plan([info("a.docx", F.DOCX), info("b.docx", F.DOCX)])
    combine = plan.slots[SlotPos.W]
    assert not combine.enabled
