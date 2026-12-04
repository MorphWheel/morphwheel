"""The bundled PDF tools as the GUI sees them (S17, S18): the manifest and the wheel plan.

The GUI reads ``plugin.toml`` and nothing else (R5). The wheel's layouts for images, PDFs and the
two together are planned here from the real manifests (DC-5 to DC-7, RD-70).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from morphwheel.core.catalog import (
    Catalog,
    PlanStatus,
    Reason,
    SlotPos,
    SlotStatus,
    TargetKind,
)
from morphwheel.core.formats import FileInfo, FormatId
from morphwheel.plugins.api import API_VERSION
from morphwheel.plugins.discovery import BUILTIN_IDS, BrokenKind, discover
from morphwheel.plugins.manifest import (
    BUILTIN_PLUGIN_ID,
    MANIFEST_NAME,
    PDF_TOOLS_PLUGIN_ID,
    ManifestError,
    builtin_manifest,
    bundled_manifest,
    parse_manifest,
)
from morphwheel.plugins.registry import build_registry
from morphwheel.settings.model import PluginPrefs

F = FormatId
PDF_TOOLS = bundled_manifest(PDF_TOOLS_PLUGIN_ID)
IMAGES = builtin_manifest()


def info(name: str, fmt: FormatId) -> FileInfo:
    return FileInfo(Path("C:/d") / name, fmt)


# --------------------------------------------------------------------------- the manifest
def test_the_manifest_declares_combine_and_the_two_page_targets() -> None:
    assert PDF_TOOLS.is_builtin
    assert PDF_TOOLS.plugin.id == "pdf_tools"
    assert PDF_TOOLS.plugin.api == API_VERSION == (0, 2)  # many files in, many out
    assert PDF_TOOLS.plugin.entry == "morphwheel.builtin.pdf_tools.converter:PdfConverter"
    by_id = {t.id: t for t in PDF_TOOLS.targets}
    assert sorted(by_id) == ["combine", "pages_jpeg", "pages_png", "pdf"]
    combine = by_id["combine"]
    assert (combine.kind, combine.output_format, combine.slot) == (
        TargetKind.COMBINE,
        F.PDF,
        SlotPos.W,
    )
    assert F.PDF in combine.accepts  # a merge is a Combine of PDFs
    one = by_id["pdf"]  # one image as a PDF: the same code as Combine (RD-70)
    assert (one.kind, one.output_format, one.slot, one.fanout) == (
        TargetKind.CONVERT,
        F.PDF,
        SlotPos.SW,
        False,
    )
    assert combine.accepts - {F.PDF} == one.accepts
    assert "pdf" not in {t.id for t in IMAGES.targets}
    for tid, output, slot in (("pages_jpeg", F.JPEG, SlotPos.N), ("pages_png", F.PNG, SlotPos.NE)):
        target = by_id[tid]
        assert (target.kind, target.fanout, target.output_format, target.slot) == (
            TargetKind.CONVERT,
            True,
            output,
            slot,
        )
        assert target.accepts == {F.PDF}
        assert target.label == next(t for t in IMAGES.targets if t.output_format is output).label


@pytest.mark.parametrize("module", ["pypdf", "pypdfium2", "pypdfium2_raw"])
def test_a_third_party_plugin_cannot_be_named_like_a_bundled_library(module: str) -> None:
    text = (
        '[plugin]\nid = "com.example.x"\nname = "X"\nversion = "1"\napi = "0.2"\n'
        f'entry = "{module}:Converter"\n'
        '[[targets]]\nid = "t"\nlabel = "T"\noutput = "png"\naccepts = ["jpeg"]\n'
    )
    with pytest.raises(ManifestError, match="entry"):
        parse_manifest(text, directory=Path("C:/plugins/com.example.x"), is_builtin=False)


# --------------------------------------------------------------------------- bundled
def test_both_bundled_plugins_are_offered(tmp_path: Path) -> None:
    assert frozenset({BUILTIN_PLUGIN_ID, PDF_TOOLS_PLUGIN_ID}) == BUILTIN_IDS
    offered = discover(tmp_path / "plugins")
    assert [m.plugin.id for m in offered.plugins] == ["pillow_images", "pdf_tools"]
    assert all(m.is_builtin for m in offered.plugins)
    registry = build_registry(offered, PluginPrefs())
    assert {t.provider for t in registry.targets} == {"pdf_tools", "pillow_images"}
    assert {s.plugin_id: s.directory for s in registry.specs} == {
        "pdf_tools": None,
        "pillow_images": None,
    }
    Catalog.of(registry.targets)  # no slot is claimed twice


def test_a_bundled_id_is_taken(tmp_path: Path) -> None:
    """A user plugin can't slip in under the id the bundled converter is keyed by."""
    folder = tmp_path / "plugins" / "pdf_tools"
    folder.mkdir(parents=True)
    (folder / MANIFEST_NAME).write_text(
        '[plugin]\nid = "pdf_tools"\nname = "X"\nversion = "1"\napi = "0.1"\n'
        'entry = "pdf_tools_x:Converter"\n'
        '[[targets]]\nid = "t"\nlabel = "T"\noutput = "png"\naccepts = ["jpeg"]\n',
        encoding="utf-8",
    )
    d = discover(tmp_path / "plugins")
    assert [m.plugin.id for m in d.plugins] == ["pillow_images", "pdf_tools"]
    (broken,) = d.broken
    assert (broken.kind, broken.plugin_id) == (BrokenKind.ID_TAKEN, "pdf_tools")


def test_ico_is_in_the_more_menu_and_counts_toward_its_limit(tmp_path: Path) -> None:
    """DC-6: the west slot is Combine's. ICO has no slot, so it is the More arc's first item."""
    ico = next(t for t in IMAGES.targets if t.id == "ico")
    assert ico.slot is None
    registry = build_registry(discover(tmp_path / "plugins"), PluginPrefs())
    assert registry.more_overflow == 0  # one of six


def test_a_bundle_without_the_pdf_tools_is_a_packaging_bug(tmp_path: Path) -> None:
    builtin = tmp_path / "builtin" / "pillow_images"
    builtin.mkdir(parents=True)
    (builtin / MANIFEST_NAME).write_text(
        (IMAGES.directory / MANIFEST_NAME).read_text(encoding="utf-8"), encoding="utf-8"
    )
    with pytest.raises(ManifestError, match="expected \\['pdf_tools', 'pillow_images'\\]"):
        discover(tmp_path / "plugins", builtin_dir=tmp_path / "builtin")


# --------------------------------------------------------------------------- the wheel plan
@pytest.fixture
def catalog() -> Catalog:
    """Both manifests, as the app builds its catalog."""
    return Catalog.of([*PDF_TOOLS.targets, *IMAGES.targets])


def test_one_pdf_shows_its_pages_as_jpg_and_png(catalog: Catalog) -> None:
    plan = catalog.plan([info("report.pdf", F.PDF)])
    assert plan.status is PlanStatus.OK
    shown = {pos: s for pos, s in plan.slots.items() if s.status is not SlotStatus.EMPTY}
    assert sorted(shown) == [SlotPos.N, SlotPos.NE, SlotPos.SW, SlotPos.W]
    assert (shown[SlotPos.N].target.id, shown[SlotPos.N].enabled) == ("pages_jpeg", True)  # type: ignore[union-attr]
    assert (shown[SlotPos.NE].target.id, shown[SlotPos.NE].enabled) == ("pages_png", True)  # type: ignore[union-attr]
    assert shown[SlotPos.SW].status is SlotStatus.SOURCE  # PDF, outlined: it is one already
    assert shown[SlotPos.W].reason is Reason.NEEDS_MORE_FILES  # Combine needs two
    assert plan.more == ()  # ICO is no part of a PDF's wheel


def test_two_pdfs_can_be_merged_or_turned_into_pages(catalog: Catalog) -> None:
    plan = catalog.plan([info("a.pdf", F.PDF), info("b.pdf", F.PDF)])
    assert plan.slots[SlotPos.W].enabled
    assert plan.slots[SlotPos.W].target.id == "combine"  # type: ignore[union-attr]
    assert plan.slots[SlotPos.N].enabled
    assert plan.slots[SlotPos.NE].enabled


def test_images_keep_their_wheel_and_gain_combine(catalog: Catalog) -> None:
    one = catalog.plan([info("a.jpg", F.JPEG)])
    assert one.slots[SlotPos.N].status is SlotStatus.SOURCE  # the image JPG, not the pages one
    assert one.slots[SlotPos.N].target.id == "jpeg"  # type: ignore[union-attr]
    assert one.slots[SlotPos.NE].target.id == "png"  # type: ignore[union-attr]
    assert one.slots[SlotPos.W].reason is Reason.NEEDS_MORE_FILES
    assert [s.target.id for s in one.more] == ["ico"]  # type: ignore[union-attr]
    two = catalog.plan([info("a.jpg", F.JPEG), info("b.png", F.PNG)])
    assert two.slots[SlotPos.W].enabled
    assert two.slots[SlotPos.SW].enabled  # each to its own PDF, as before


def test_images_and_pdfs_together_offer_combine_and_pdf_only(catalog: Catalog) -> None:
    """DC-7 and RD-67c: the pages targets and the image targets are not for a mixed drag."""
    plan = catalog.plan([info("scan.jpg", F.JPEG), info("report.pdf", F.PDF)])
    enabled = {pos for pos, s in plan.slots.items() if s.enabled}
    assert enabled == {SlotPos.W, SlotPos.SW}
    assert plan.slots[SlotPos.SW].skip_count == 1  # the PDF is one already
    assert plan.slots[SlotPos.N].status is SlotStatus.EMPTY
    assert plan.slots[SlotPos.NE].status is SlotStatus.EMPTY
    assert plan.more == ()


def test_every_file_of_a_combine_goes_to_the_pdf_tools(catalog: Catalog) -> None:
    for fmt in (F.JPEG, F.PNG, F.HEIC, F.PDF):
        member = catalog.route("combine", fmt)
        assert member is not None
        assert member.provider == "pdf_tools"
    assert catalog.route("pdf", F.JPEG).provider == "pdf_tools"  # type: ignore[union-attr]
    assert catalog.route("pages_jpeg", F.JPEG) is None
