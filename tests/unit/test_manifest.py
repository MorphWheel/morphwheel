"""``plugins.manifest``: the schema table, the impostor builtin, API compatibility, the toml.

Traceability (phase-4 §6): "8 fixed slots, More, plugins only in the More arc", including a
third-party plugin that impersonates a builtin (id and slot) and stays in the arc.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from morphwheel.core.catalog import MORE_SLOT, SLOT_ORDER, Catalog, Engine, SlotPos, TargetKind
from morphwheel.core.formats import FileInfo, FormatId
from morphwheel.plugins.manifest import (
    MAX_MANIFEST_BYTES,
    PDF_TOOLS_PLUGIN_ID,
    Manifest,
    ManifestError,
    api_compatible,
    builtin_manifest,
    bundled_manifest,
    load_manifest,
    parse_manifest,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from builtin_targets import BUILTINS

GOOD = """
[plugin]
id = "com.example.heicpro"
name = "HEIC Pro"
version = "1.2.0"
api = "0.1"
entry = "heic_pro:Converter"

[[targets]]
id = "tiff"
label = "TIFF"
output = "tiff"
accepts = ["heic", "jpeg"]
slot = "N"
"""


def parse(text: str, *, builtin: bool = False) -> Manifest:
    return parse_manifest(text, directory=Path("C:/plugins/x"), is_builtin=builtin)


def test_good_third_party_manifest_is_namespaced_and_keeps_no_slot() -> None:
    m = parse(GOOD)
    assert m.plugin.id == "com.example.heicpro"
    assert m.plugin.api == (0, 1)
    assert m.plugin.entry == "heic_pro:Converter"
    assert not m.is_builtin
    (t,) = m.targets
    assert t.id == "com.example.heicpro:tiff"
    assert t.provider == "com.example.heicpro"
    assert t.kind is TargetKind.CONVERT
    assert t.output_format is FormatId.TIFF
    assert t.accepts == {FormatId.HEIC, FormatId.JPEG}
    assert t.slot is None
    assert not t.is_builtin


def test_impostor_builtin_stays_in_the_more_arc() -> None:
    """A third-party manifest claiming the builtin's id and the N slot gets neither."""
    impostor = GOOD.replace('id = "com.example.heicpro"', 'id = "pillow_images"').replace(
        'id = "tiff"', 'id = "jpeg"'
    )
    m = parse(impostor)
    (t,) = m.targets
    assert t.id == "pillow_images:jpeg"  # never the plain "jpeg"
    catalog = Catalog.of([*BUILTINS, t])
    plan = catalog.plan([FileInfo.from_path(Path("a.heic"))])
    assert plan.slots[SlotPos.N].target is not None
    assert plan.slots[SlotPos.N].target.id == "jpeg"  # the real builtin keeps N
    assert [s.target.id for s in plan.more if s.target] == ["pillow_images:jpeg"]


def test_builtin_location_grants_the_slot_and_the_plain_id() -> None:
    m = parse(GOOD, builtin=True)
    (t,) = m.targets
    assert t.is_builtin
    assert t.slot is SlotPos.N
    assert t.id == "tiff"


@pytest.mark.parametrize(
    ("declared", "current", "ok"),
    [
        ((0, 1), (0, 1), True),
        ((0, 2), (0, 1), False),  # written for a newer app
        ((0, 1), (0, 2), True),  # an older plugin keeps working (S16)
        ((0, 2), (0, 2), True),
        ((0, 3), (0, 2), False),
        ((0, 9), (1, 0), False),
        ((1, 0), (0, 1), False),
        ((1, 0), (1, 3), True),
        ((1, 9), (1, 0), True),
        ((2, 0), (1, 3), False),
    ],
)
def test_api_compatibility(declared: tuple[int, int], current: tuple[int, int], ok: bool) -> None:
    assert api_compatible(declared, current) is ok


@pytest.mark.parametrize(
    ("edit", "field"),
    [
        (("[plugin]", "[plugin\n"), "TOML"),
        (('id = "com.example.heicpro"', 'id = "Com Example"'), "plugin.id"),
        (('api = "0.1"', 'api = "0.3"'), "plugin.api"),
        (('api = "0.1"', 'api = "1.0"'), "plugin.api"),
        (('output = "tiff"', 'output = "tiff"\nfanout = true'), "targets[0].fanout"),  # needs 0.2
        (('output = "tiff"', 'output = "tiff"\nrequires = "word"'), "targets[0].requires"),
        (('output = "tiff"', 'kind = "combine"\noutput = "tiff"'), "targets[0].kind"),
        (('api = "0.1"', 'api = "one"'), "plugin.api"),
        (('entry = "heic_pro:Converter"', 'entry = "heic_pro.Converter"'), "plugin.entry"),
        (('name = "HEIC Pro"', 'name = ""'), "plugin.name"),
        (('output = "tiff"', 'output = "tif"'), "targets[0].output"),
        (('output = "tiff"', ""), "targets[0].output"),
        (('accepts = ["heic", "jpeg"]', "accepts = []"), "targets[0].accepts"),
        (('accepts = ["heic", "jpeg"]', 'accepts = ["heic", "tiff"]'), "targets[0].accepts"),
        (('accepts = ["heic", "jpeg"]', 'accepts = "heic"'), "targets[0].accepts"),
        (('slot = "N"', 'slot = "center"'), "targets[0].slot"),
        (('label = "TIFF"', 'label = "A very long label indeed"'), "targets[0].label"),
        (('id = "tiff"', 'id = "TIFF:x"'), "targets[0].id"),
        (('output = "tiff"', 'kind = "compress"\noutput = "tiff"'), "targets[0].output"),
        (('output = "tiff"', 'kind = "shrink"\noutput = "tiff"'), "targets[0].kind"),
    ],
)
def test_invalid_manifests_name_the_field(edit: tuple[str, str], field: str) -> None:
    text = GOOD.replace(*edit)
    with pytest.raises(ManifestError, match=field.replace("[", r"\[").replace("]", r"\]")):
        parse(text)


def test_missing_targets_and_duplicate_ids() -> None:
    head = GOOD.split("[[targets]]")[0]
    with pytest.raises(ManifestError, match="targets"):
        parse(head)
    with pytest.raises(ManifestError, match="unique"):
        parse(GOOD + GOOD[GOOD.index("[[targets]]") :])


def test_a_bundled_manifest_may_repeat_an_id_for_the_catalog_to_merge() -> None:
    """S19: one "pdf" per Office application, each with what it needs. Only where the slots are
    honored too; the catalog still refuses two that overlap or disagree."""
    office = GOOD_02.replace('id = "tiff"', 'id = "pdf"')
    office = office.replace('output = "tiff"', 'output = "pdf"')
    word = office.replace('accepts = ["heic", "jpeg"]', 'accepts = ["docx"]\nrequires = "word"')
    excel = (
        word[word.index("[[targets]]") :]
        .replace('["docx"]', '["xlsx"]')
        .replace('"word"', '"excel"')
    )
    m = parse(word + excel, builtin=True)
    assert [(t.id, t.requires) for t in m.targets] == [("pdf", Engine.WORD), ("pdf", Engine.EXCEL)]
    catalog = Catalog.of(m.targets)
    assert catalog.route("pdf", FormatId.XLSX) is m.targets[1]
    with pytest.raises(ManifestError, match="unique"):
        parse(word + excel)  # the same text from a plugin folder
    overlapping = parse(word + excel.replace('["xlsx"]', '["docx"]'), builtin=True)
    with pytest.raises(ValueError, match="same format"):
        Catalog.of(overlapping.targets)


GOOD_02 = GOOD.replace('api = "0.1"', 'api = "0.2"')


def test_api_0_2_declares_many_in_and_many_out() -> None:
    """S16: combine, fanout and requires. What a 0.1 manifest can say is unchanged."""
    (plain,) = parse(GOOD_02).targets
    assert (plain.kind, plain.fanout, plain.requires) == (TargetKind.CONVERT, False, None)
    assert parse(GOOD_02).plugin.api == (0, 2)

    (pages,) = parse(GOOD_02.replace('output = "tiff"', 'output = "tiff"\nfanout = true')).targets
    assert pages.fanout

    (office,) = parse(
        GOOD_02.replace('output = "tiff"', 'output = "tiff"\nrequires = "word"')
    ).targets
    assert office.requires is Engine.WORD

    combine = GOOD_02.replace('output = "tiff"', 'kind = "combine"\noutput = "pdf"').replace(
        'accepts = ["heic", "jpeg"]', 'accepts = ["jpeg", "pdf"]'
    )
    (joined,) = parse(combine).targets
    assert joined.kind is TargetKind.COMBINE
    assert joined.output_format is FormatId.PDF
    assert FormatId.PDF in joined.accepts  # PDFs go into one PDF: only convert forbids this
    assert joined.slot is None  # still third-party: no slot


@pytest.mark.parametrize(
    ("edit", "field"),
    [
        (('output = "tiff"', 'output = "tiff"\nfanout = "yes"'), "targets[0].fanout"),
        (('output = "tiff"', 'kind = "compress"\nfanout = true'), "targets[0].fanout"),
        (
            ('output = "tiff"', 'kind = "combine"\noutput = "pdf"\nfanout = true'),
            "targets[0].fanout",
        ),
        (('output = "tiff"', 'output = "tiff"\nrequires = "libreoffice"'), "targets[0].requires"),
        (('output = "tiff"', 'kind = "combine"'), "targets[0].output"),
        (('accepts = ["heic", "jpeg"]', 'accepts = ["heic", "tiff"]'), "targets[0].accepts"),
    ],
)
def test_invalid_0_2_manifests_name_the_field(edit: tuple[str, str], field: str) -> None:
    with pytest.raises(ManifestError, match=field.replace("[", r"\[").replace("]", r"\]")):
        parse(GOOD_02.replace(*edit))


def test_two_bundled_plugins_may_share_an_id_and_the_catalog_merges_them() -> None:
    """The "pdf" action: images from one plugin, documents from another (S16)."""
    images = GOOD_02.replace('id = "tiff"', 'id = "pdf"').replace(
        'output = "tiff"', 'output = "pdf"'
    )
    documents = (
        images.replace('id = "com.example.heicpro"', 'id = "office"')
        .replace('accepts = ["heic", "jpeg"]', 'accepts = ["docx"]')
        .replace('label = "TIFF"', 'label = "TIFF"\nrequires = "word"')
    )
    a, b = parse(images, builtin=True).targets[0], parse(documents, builtin=True).targets[0]
    assert a.id == b.id == "pdf"
    catalog = Catalog.of([a, b])
    merged = catalog.target("pdf")
    assert merged is not None
    assert merged.accepts == {FormatId.HEIC, FormatId.JPEG, FormatId.DOCX}
    assert catalog.route("pdf", FormatId.DOCX) is b
    assert catalog.route("pdf", FormatId.JPEG) is a
    # Third-party ids are namespaced, so they can never land in someone else's action.
    assert parse(images).targets[0].id == "com.example.heicpro:pdf"


def test_compress_target_has_no_output() -> None:
    text = GOOD.replace('output = "tiff"', 'kind = "compress"')
    (t,) = parse(text).targets
    assert t.kind is TargetKind.COMPRESS
    assert t.output_format is None


def test_load_manifest_from_disk_and_missing_file(tmp_path: Path) -> None:
    (tmp_path / "plugin.toml").write_text(GOOD, encoding="utf-8")
    m = load_manifest(tmp_path / "plugin.toml", is_builtin=False)
    assert m.directory == tmp_path
    with pytest.raises(ManifestError, match="can't read"):
        load_manifest(tmp_path / "nope" / "plugin.toml", is_builtin=False)


def test_bundled_manifest_matches_the_slot_map() -> None:
    """Phase-3 §2.2 as changed by DC-6 and RD-70: five slotted image targets, ICO in the More
    menu, and west (Combine) and south-west (PDF) left to the PDF tools. HEIC accepted
    everywhere."""
    m = builtin_manifest()
    assert m.is_builtin
    assert m.plugin.id == "pillow_images"
    assert m.plugin.entry.startswith("morphwheel.builtin.pillow_images.converter:")
    by_slot = {t.slot: t for t in m.targets}
    assert set(by_slot) == set(SLOT_ORDER) - {MORE_SLOT, SlotPos.W, SlotPos.SW} | {None}
    assert by_slot[None].id == "ico"
    assert by_slot[SlotPos.N].id == "jpeg"
    assert by_slot[SlotPos.S].kind is TargetKind.COMPRESS
    for t in m.targets:
        if t.kind is TargetKind.CONVERT:
            assert FormatId.HEIC in t.accepts
            assert t.output_format not in t.accepts
    assert by_slot[SlotPos.S].accepts == {FormatId.JPEG, FormatId.PNG, FormatId.WEBP, FormatId.AVIF}
    # With the PDF tools, the same slots the S1/S2 test builders fill, except west.
    both = [*m.targets, *bundled_manifest(PDF_TOOLS_PLUGIN_ID).targets]
    plan = Catalog.of(both).plan([FileInfo.from_path(Path("photo.png"))])
    expected = Catalog.of(BUILTINS).plan([FileInfo.from_path(Path("photo.png"))])
    for pos in set(SLOT_ORDER) - {MORE_SLOT, SlotPos.W}:
        got, want = plan.slots[pos], expected.slots[pos]
        assert (got.status, got.target and got.target.id) == (
            want.status,
            want.target and want.target.id,
        ), pos
    assert plan.slots[SlotPos.W].target.id == "combine"  # type: ignore[union-attr]
    assert [s.target.id for s in plan.more if s.target] == ["ico"]


def test_a_bom_is_tolerated_and_a_binary_file_is_a_manifest_error(tmp_path: Path) -> None:
    """PowerShell's Out-File writes a BOM; a binary file must not escape as UnicodeDecodeError."""
    path = tmp_path / "plugin.toml"
    path.write_bytes(b"\xef\xbb\xbf" + GOOD.encode("utf-8"))
    assert load_manifest(path, is_builtin=False).plugin.id == "com.example.heicpro"
    path.write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(ManifestError, match="not UTF-8 text"):
        load_manifest(path, is_builtin=False)


def test_a_manifest_is_read_up_to_the_cap_whatever_its_size_says(tmp_path: Path) -> None:
    path = tmp_path / "plugin.toml"
    path.write_text(GOOD + "#" * MAX_MANIFEST_BYTES, encoding="utf-8")
    with pytest.raises(ManifestError, match="larger than 64 KiB"):
        load_manifest(path, is_builtin=False)
    path.write_bytes((GOOD + "#" * (MAX_MANIFEST_BYTES - len(GOOD.encode()))).encode())
    assert load_manifest(path, is_builtin=False).plugin.id == "com.example.heicpro"


@pytest.mark.parametrize(
    "entry", ["json:Converter", "morphwheel.x:C", "PIL.Image:Image", "os.path:join"]
)
def test_a_third_party_entry_named_like_the_app_or_python_is_refused(entry: str) -> None:
    """RD-28: a worker's import of such a name would never find the plugin's own file."""
    text = GOOD.replace('entry = "heic_pro:Converter"', f'entry = "{entry}"')
    with pytest.raises(ManifestError, match=r"plugin[.]entry: the module name"):
        parse(text)
    parse(text, builtin=True)  # the bundled plugin is a morphwheel module: allowed
