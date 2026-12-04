"""Tests for ``core.catalog`` (U2, U3, builtin privilege) and ``core.jobs``.

Traceability (phase-4 §6): "source disabled, mixed-drag skip, incompatible" → U2 tests;
"8 fixed slots, More, plugins only in the More arc" → arc and impersonation tests.
"""

from __future__ import annotations

import copy
import pickle
from pathlib import Path

import pytest
from builtin_targets import BUILTINS, convert, file, plugin

from morphwheel.core.catalog import (
    MORE_ARC_MAX,
    Catalog,
    PlanStatus,
    Reason,
    SlotPos,
    SlotStatus,
    Target,
    TargetKind,
    Verdict,
)
from morphwheel.core.errors import ErrorCode
from morphwheel.core.formats import FileInfo, FormatId
from morphwheel.core.jobs import (
    CreatedFile,
    JobOutcome,
    JobResult,
    Task,
    TaskResult,
    TaskStatus,
)

F = FormatId
f = file


@pytest.fixture
def catalog() -> Catalog:
    return Catalog.of(BUILTINS)


# --------------------------------------------------------------------------- U2: slot states


@pytest.mark.parametrize(
    ("files", "pos", "status", "skips", "reason"),
    [
        (["a.png"], SlotPos.N, SlotStatus.ENABLED, 0, None),
        (["a.png"], SlotPos.NE, SlotStatus.SOURCE, 1, Reason.IS_SOURCE),
        (["a.png"], SlotPos.S, SlotStatus.ENABLED, 0, None),
        (["a.jpg"], SlotPos.N, SlotStatus.SOURCE, 1, Reason.IS_SOURCE),
        (["a.heic"], SlotPos.S, SlotStatus.INCOMPATIBLE, 0, Reason.CONVERT_FIRST),
        (["a.heic"], SlotPos.N, SlotStatus.ENABLED, 0, None),
        (["a.png", "b.jpg"], SlotPos.N, SlotStatus.ENABLED, 1, None),  # mixed: skip the JPG
        (["a.png", "b.jpg"], SlotPos.NE, SlotStatus.ENABLED, 1, None),
        (["a.jpg", "b.jpeg"], SlotPos.N, SlotStatus.SOURCE, 2, Reason.IS_SOURCE),
        (["a.png", "b.heic"], SlotPos.S, SlotStatus.INCOMPATIBLE, 0, Reason.CONVERT_FIRST),
        (["a.png"], SlotPos.NW, SlotStatus.EMPTY, 0, None),  # More without plugins: a gap (RD-56)
    ],
)
def test_slot_states(
    catalog: Catalog,
    files: list[str],
    pos: SlotPos,
    status: SlotStatus,
    skips: int,
    reason: Reason | None,
) -> None:
    plan = catalog.plan([f(n) for n in files])
    assert plan.status is PlanStatus.OK
    state = plan.slots[pos]
    assert (state.status, state.skip_count, state.reason) == (status, skips, reason)


def test_plan_always_has_all_eight_slots(catalog: Catalog) -> None:
    for files in ([f("a.png")], [f("a.txt")], []):
        assert set(catalog.plan(files).slots) == set(SlotPos)


# --------------------------------------------------------------------------- whole-drag reasons


@pytest.mark.parametrize(
    ("files", "reason"),
    [
        ([], Reason.NO_FILES),
        ([f("photos", is_dir=True)], Reason.FOLDER),
        ([f("a.png", is_local=False)], Reason.NOT_LOCAL),
        ([f("a.gif", animated=True)], Reason.ANIMATED),
        ([f("notes.txt")], Reason.UNKNOWN_FORMAT),
        ([f("doc.pdf")], Reason.UNSUPPORTED_FORMAT),  # PDF/ICO are outputs only in the MVP
        ([f("icon.ico")], Reason.UNSUPPORTED_FORMAT),
        ([f("a.png"), f("a.gif", animated=True)], Reason.ANIMATED),  # one bad file blocks the drag
        ([f("a.gif", animated=True), f("dir", is_dir=True)], Reason.FOLDER),  # precedence
    ],
)
def test_not_supported(catalog: Catalog, files: list[FileInfo], reason: Reason) -> None:
    plan = catalog.plan(files)
    assert plan.status is PlanStatus.NOT_SUPPORTED
    assert plan.reason is reason
    assert not any(s.enabled for s in plan.slots.values())


def test_static_gif_and_unknown_animation_are_convertible(catalog: Catalog) -> None:
    assert catalog.plan([f("a.gif", animated=False)]).ok
    assert catalog.plan([f("a.gif")]).ok  # animated=None: the worker validates


def test_heic_without_engine_is_not_supported_a6() -> None:
    plan = Catalog.of(BUILTINS, missing_engines=[F.HEIC]).plan([f("a.heic")])
    assert (plan.status, plan.reason) == (PlanStatus.NOT_SUPPORTED, Reason.ENGINE_MISSING)


def test_no_common_format() -> None:
    only_png = Target(
        "x", "X", TargetKind.CONVERT, F.TIFF, frozenset({F.PNG}), "p", True, SlotPos.N
    )
    only_jpg = Target(
        "y", "Y", TargetKind.CONVERT, F.BMP, frozenset({F.JPEG}), "p", True, SlotPos.E
    )
    plan = Catalog.of([only_png, only_jpg]).plan([f("a.png"), f("b.jpg")])
    assert (plan.status, plan.reason) == (PlanStatus.NO_COMMON_FORMAT, Reason.NO_COMMON_FORMAT)


# --------------------------------------------------------------------------- U3: More arc


def test_plugins_go_to_the_more_arc_in_order() -> None:
    plugins = [plugin(f"p{i}") for i in range(MORE_ARC_MAX + 2)]
    plan = Catalog.of([*BUILTINS, *plugins]).plan([f("a.heic")])
    assert plan.slots[SlotPos.NW].status is SlotStatus.ENABLED
    assert [s.target.id for s in plan.more if s.target] == [p.id for p in plugins[:MORE_ARC_MAX]]
    assert plan.more_overflow == 2
    assert all(s.enabled for s in plan.more)


def test_more_arc_items_get_their_own_states() -> None:
    plan = Catalog.of([*BUILTINS, plugin("heicpro")]).plan([f("a.png")])
    assert plan.more[0].status is SlotStatus.INCOMPATIBLE
    assert plan.ok  # the builtin slots still work


def test_third_party_cannot_claim_a_fixed_slot() -> None:
    """Impersonation: id/provider/slot all look builtin, but discovery didn't mark it builtin."""
    fake = plugin("jpeg2", slot=SlotPos.N, provider="builtin", accepts={F.PNG})
    catalog = Catalog.of([*BUILTINS, fake])
    plan = catalog.plan([f("a.png")])
    assert plan.slots[SlotPos.N].target is BUILTINS[0]
    assert catalog.arc_targets == (fake,)


@pytest.mark.parametrize(
    "targets",
    [
        [BUILTINS[0], BUILTINS[0]],  # duplicate id
        [BUILTINS[0], convert("jpeg-b", "JPG2", F.JPEG, SlotPos.N)],  # slot claimed twice
        [convert("bad", "BAD", F.PNG, SlotPos.NW)],  # NW is reserved for More
    ],
)
def test_catalog_validation(targets: list[Target]) -> None:
    with pytest.raises(ValueError, match=r"unique|twice|reserved"):
        Catalog.of(targets)


def test_target_validation() -> None:
    with pytest.raises(ValueError, match="output format"):
        Target("a", "A", TargetKind.CONVERT, None, frozenset(), "p")
    with pytest.raises(ValueError, match="keep the input"):
        Target("a", "A", TargetKind.COMPRESS, F.PNG, frozenset(), "p")


def test_plain_string_fields_are_coerced_to_enums() -> None:
    """RF-4: manifests (S3) deliver plain strings, and the core compares enums by identity."""
    raw = Target("tif", "TIFF", "convert", "tiff", ["png", "tiff"], "com.x")  # type: ignore[arg-type]
    assert raw.kind is TargetKind.CONVERT
    assert raw.output_format is F.TIFF
    assert raw.accepts == frozenset({F.PNG, F.TIFF})
    assert all(type(fmt) is FormatId for fmt in raw.accepts)
    assert Catalog.classify(f("a.tiff"), raw) is Verdict.SKIP
    slotted = Target("j", "J", "convert", "jpeg", frozenset({"png"}), "b", True, "n")  # type: ignore[arg-type]
    assert slotted.slot is SlotPos.N


@pytest.mark.parametrize(
    "fields",
    [
        ("transmogrify", "png", frozenset(), None),  # unknown kind
        ("convert", "jpg2", frozenset(), None),  # unknown output format
        ("convert", "png", frozenset({"jpg2"}), None),  # unknown input format
        ("convert", "png", frozenset(), "up"),  # unknown slot
        ("convert", None, frozenset(), None),  # still validated after coercion
    ],
)
def test_bad_plain_string_fields_are_rejected(fields: tuple[object, ...]) -> None:
    kind, out, accepts, slot = fields
    with pytest.raises(ValueError, match=r"is not a valid|output format"):
        Target("x", "X", kind, out, accepts, "p", True, slot)  # type: ignore[arg-type]


def test_classify(catalog: Catalog) -> None:
    jpeg, compress = BUILTINS[0], BUILTINS[4]
    assert catalog.classify(f("a.png"), jpeg) is Verdict.CONVERT
    assert catalog.classify(f("a.jpg"), jpeg) is Verdict.SKIP
    assert catalog.classify(f("a.pdf"), jpeg) is Verdict.INCOMPATIBLE
    assert catalog.classify(f("a.jpg"), compress) is Verdict.CONVERT  # compress never skips
    assert catalog.classify(f("a.txt"), compress) is Verdict.INCOMPATIBLE
    assert catalog.target("pdf") is BUILTINS[5]
    assert catalog.target("nope") is None


# --------------------------------------------------------------------------- jobs


def _result(status: TaskStatus, error: ErrorCode | None = None, intact: bool = True) -> TaskResult:
    return TaskResult("j", 0, Path("a.png"), status, error=error, source_intact=intact)


@pytest.mark.parametrize(
    ("statuses", "outcome"),
    [
        ([_result(TaskStatus.OK)], JobOutcome.SUCCESS),
        ([_result(TaskStatus.OK), _result(TaskStatus.SKIPPED)], JobOutcome.SUCCESS),
        ([_result(TaskStatus.SKIPPED)], JobOutcome.NOTHING_TO_DO),
        (
            [_result(TaskStatus.OK), _result(TaskStatus.FAILED, ErrorCode.UNREADABLE)],
            JobOutcome.PARTIAL,
        ),
        ([_result(TaskStatus.FAILED, ErrorCode.UNREADABLE)], JobOutcome.FAILED),
        ([_result(TaskStatus.FAILED, ErrorCode.NOT_SMALLER)], JobOutcome.ALREADY_COMPACT),
        (
            [
                _result(TaskStatus.FAILED, ErrorCode.NOT_SMALLER),
                _result(TaskStatus.FAILED, ErrorCode.TIMEOUT),
            ],
            JobOutcome.FAILED,
        ),
        ([_result(TaskStatus.OK), _result(TaskStatus.OK, intact=False)], JobOutcome.SOURCE_CHANGED),
        # RF-5: "already compact" is not a failure (phase-3 §5 shows it with ✓)
        (
            [_result(TaskStatus.OK), _result(TaskStatus.FAILED, ErrorCode.NOT_SMALLER)],
            JobOutcome.SUCCESS,
        ),
        (
            [
                _result(TaskStatus.OK),
                _result(TaskStatus.FAILED, ErrorCode.NOT_SMALLER),
                _result(TaskStatus.FAILED, ErrorCode.UNREADABLE),
            ],
            JobOutcome.PARTIAL,
        ),
    ],
)
def test_job_outcome(statuses: list[TaskResult], outcome: JobOutcome) -> None:
    assert JobResult("j", BUILTINS[0], tuple(statuses)).outcome is outcome


def test_already_compact_is_counted_apart_from_failures() -> None:
    compact = _result(TaskStatus.FAILED, ErrorCode.NOT_SMALLER)
    broken = _result(TaskStatus.FAILED, ErrorCode.UNREADABLE)
    job = JobResult("j", BUILTINS[4], (_result(TaskStatus.OK), compact, broken))
    assert job.already_compact == (compact,)
    assert job.failed == (broken,)


def _task(options: dict[str, object]) -> Task:
    return Task("j", 1, Path(r"C:\x\a.png"), BUILTINS[4], Path(r"C:\dl"), options)


def test_job_types_survive_pickling() -> None:
    """They cross a spawn boundary (A5)."""
    task = _task({"quality": 80})
    created = CreatedFile(Path(r"C:\x\a (compressed).png"), 10, 123, task.source)
    result = TaskResult("j", 1, task.source, TaskStatus.OK, output=created, duration_ms=1.5)
    job = JobResult("j", task.target, (result,))
    for obj in (task, result, job):
        assert pickle.loads(pickle.dumps(obj)) == obj
    assert job.outputs == (created,)
    assert job.ok_count == 1
    assert job.skipped_count == 0


def test_task_options_are_read_only_and_task_is_hashable() -> None:
    """RF-10: a frozen Task must hash, and its options must not change under it."""
    options: dict[str, object] = {"quality": 80}
    task = _task(options)
    options["quality"] = 10  # the caller's dict is copied, not shared
    assert task.options == {"quality": 80}
    with pytest.raises(TypeError):
        task.options["quality"] = 10  # type: ignore[index]
    assert hash(task) == hash(_task({"quality": 80}))
    for clone in (pickle.loads(pickle.dumps(task)), copy.copy(task), copy.deepcopy(task)):
        assert clone == task
        with pytest.raises(TypeError):
            clone.options["quality"] = 10  # type: ignore[index]


# --------------------------------------------------------------------------- S16: families (DC-5)

IMAGES = frozenset({F.JPEG, F.PNG, F.WEBP, F.AVIF, F.HEIC, F.BMP, F.TIFF, F.GIF})
WORD = frozenset({F.DOCX, F.DOC, F.RTF})
EXCEL = frozenset({F.XLSX, F.XLS, F.CSV})
POWERPOINT = frozenset({F.PPTX, F.PPT})


def builtin(
    tid: str, label: str, out: FormatId, accepts: frozenset[FormatId], **kw: object
) -> Target:
    kind = kw.pop("kind", TargetKind.CONVERT)
    return Target(tid, label, kind, out, accepts, str(kw.pop("provider", "builtin")), True, **kw)  # type: ignore[arg-type]


# The whole table of the discovery's section 3.2, as the later sprints will declare it.
OFFICE_PDF = (
    builtin("pdf", "PDF", F.PDF, WORD, slot=SlotPos.SW, provider="office", requires="word"),
    builtin("pdf", "PDF", F.PDF, EXCEL, slot=SlotPos.SW, provider="office", requires="excel"),
    builtin(
        "pdf", "PDF", F.PDF, POWERPOINT, slot=SlotPos.SW, provider="office", requires="powerpoint"
    ),
)
COMBINE = builtin(
    "combine",
    "Combine",
    F.PDF,
    IMAGES | {F.PDF},
    kind=TargetKind.COMBINE,
    slot=SlotPos.W,
    provider="pdf_tools",
)
PAGES_JPG = builtin(
    "pages-jpeg",
    "JPG",
    F.JPEG,
    frozenset({F.PDF}),
    slot=SlotPos.N,
    fanout=True,
    provider="pdf_tools",
)
PAGES_PNG = builtin(
    "pages-png",
    "PNG",
    F.PNG,
    frozenset({F.PDF}),
    slot=SlotPos.NE,
    fanout=True,
    provider="pdf_tools",
)
ICO_IN_MORE = builtin("ico", "ICO", F.ICO, IMAGES, provider="builtin")
FULL = Catalog.of([*BUILTINS[:6], ICO_IN_MORE, COMBINE, PAGES_JPG, PAGES_PNG, *OFFICE_PDF])


def drawn(plan: object) -> dict[SlotPos, str]:
    return {
        pos: state.target.id
        for pos, state in plan.slots.items()  # type: ignore[attr-defined]
        if state.target is not None
    }


@pytest.mark.parametrize(
    ("names", "layout"),
    [
        (
            ["a.png"],
            {
                SlotPos.N: "jpeg",
                SlotPos.NE: "png",
                SlotPos.E: "webp",
                SlotPos.SE: "avif",
                SlotPos.S: "compress",
                SlotPos.SW: "pdf",
                SlotPos.W: "combine",
            },
        ),
        (
            ["a.pdf"],
            {
                SlotPos.N: "pages-jpeg",
                SlotPos.NE: "pages-png",
                SlotPos.SW: "pdf",
                SlotPos.W: "combine",
            },
        ),
        (["a.docx"], {SlotPos.SW: "pdf"}),
        (["a.xlsx", "b.csv"], {SlotPos.SW: "pdf"}),
        (["a.pptx"], {SlotPos.SW: "pdf"}),
    ],
)
def test_the_wheel_has_one_layout_per_family(names: list[str], layout: dict[SlotPos, str]) -> None:
    plan = FULL.plan([f(n) for n in names])
    assert drawn(plan) == layout
    for pos in SlotPos:  # what isn't in the family's layout is not drawn at all
        if pos not in layout and pos is not SlotPos.NW:
            assert plan.slots[pos].status is SlotStatus.EMPTY


def test_the_image_wheel_is_what_it_was_before_families() -> None:
    """The control for DC-5: with today's targets an image drag plans exactly as before."""
    plan = Catalog.of(BUILTINS).plan([f("a.png"), f("b.jpg")])
    assert [(p, s.status, s.target.id if s.target else None) for p, s in plan.slots.items()] == [
        (SlotPos.N, SlotStatus.ENABLED, "jpeg"),
        (SlotPos.NE, SlotStatus.ENABLED, "png"),
        (SlotPos.E, SlotStatus.ENABLED, "webp"),
        (SlotPos.SE, SlotStatus.ENABLED, "avif"),
        (SlotPos.S, SlotStatus.ENABLED, "compress"),
        (SlotPos.SW, SlotStatus.ENABLED, "pdf"),
        (SlotPos.W, SlotStatus.ENABLED, "ico"),
        (SlotPos.NW, SlotStatus.EMPTY, None),
    ]


def test_a_pdf_drag_shows_pdf_as_its_source() -> None:
    plan = FULL.plan([f("a.pdf")])
    sw = plan.slots[SlotPos.SW]
    assert (sw.status, sw.reason) == (SlotStatus.SOURCE, Reason.IS_SOURCE)
    assert plan.slots[SlotPos.N].enabled  # its pages as JPG
    assert plan.ok


def test_a_target_that_gives_several_files_is_not_part_of_its_outputs_family() -> None:
    assert PAGES_JPG.families == {F.PDF.family}
    assert BUILTINS[0].families == {F.JPEG.family}  # image to JPG: the image wheel only
    assert BUILTINS[5].families == {F.JPEG.family, F.PDF.family}  # image to PDF: both wheels
    assert COMBINE.families == {F.JPEG.family, F.PDF.family}
    Catalog.of([BUILTINS[0], PAGES_JPG])  # both at N, in different families: no clash


# --------------------------------------------------------------------------- S16: actions


def test_builtin_targets_that_share_an_id_are_one_action() -> None:
    merged = FULL.target("pdf")
    assert merged is not None
    assert merged.accepts == (IMAGES | WORD | EXCEL | POWERPOINT)
    assert len(merged.members) == 4
    assert merged.requires is None  # a member's need is never the action's
    assert FULL.target("jpeg") is BUILTINS[0]  # one member: the target itself, as before
    assert FULL.route("pdf", F.PNG) is BUILTINS[5]
    word = FULL.route("pdf", F.DOCX)
    assert word is not None
    assert (word.provider, word.requires, word.members) == ("office", "word", ())
    assert FULL.route("pdf", F.PDF) is None  # already a PDF: skipped, never routed
    assert FULL.route("pdf", None) is None
    assert FULL.route("nope", F.PNG) is None
    assert FULL.route("jpeg", F.PNG) is BUILTINS[0]
    assert FULL.route("jpeg", F.DOCX) is None


@pytest.mark.parametrize(
    "second",
    [
        builtin("pdf", "PDF!", F.PDF, WORD, slot=SlotPos.SW),  # another label
        builtin("pdf", "PDF", F.PDF, WORD, slot=SlotPos.S),  # another slot
        builtin("pdf", "PDF", F.PDF, WORD | {F.PNG}, slot=SlotPos.SW),  # the same input twice
        builtin("pdf", "PDF", F.PDF, WORD, slot=SlotPos.SW, fanout=True),
        plugin("pdf", {F.DOCX}),  # a third party can never join an action
    ],
)
def test_an_action_s_members_must_agree(second: Target) -> None:
    with pytest.raises(ValueError, match="unique"):
        Catalog.of([BUILTINS[5], second])


def test_two_actions_cannot_share_a_slot_in_one_family() -> None:
    other = builtin("pdfa", "PDF/A", F.PDF, WORD, slot=SlotPos.SW)
    with pytest.raises(ValueError, match="slot sw claimed twice for pdf files"):
        Catalog.of([*OFFICE_PDF, other])


# ------------------------------------------------------------------- S16: mixed drags (DC-7)


@pytest.mark.parametrize(
    ("names", "enabled", "skips"),
    [
        (["a.docx", "b.xlsx", "c.pptx"], {"pdf"}, 0),  # each becomes its own PDF
        (["a.docx", "b.png"], {"pdf"}, 0),  # two converters, one slot
        (["a.docx", "b.png", "c.pdf"], {"pdf"}, 1),  # the PDF is skipped
        (["a.png", "b.pdf"], {"pdf", "combine"}, 1),  # PDF: the image converts, the PDF skips
    ],
)
def test_a_mixed_drag_is_offered_only_what_every_file_can_take(
    names: list[str], enabled: set[str], skips: int
) -> None:
    plan = FULL.plan([f(n) for n in names])
    assert plan.ok
    assert {s.target.id for s in plan.slots.values() if s.enabled and s.target} == enabled
    assert plan.slots[SlotPos.SW].skip_count == skips
    # A slot held by different actions in the two families (N: JPG, and a PDF's pages) is not
    # drawn: it would mean two different things in one drop.
    assert plan.slots[SlotPos.N].status is SlotStatus.EMPTY


def test_combine_takes_a_pdf_as_an_input_and_needs_two_files() -> None:
    assert Catalog.classify(f("a.pdf"), COMBINE) is Verdict.CONVERT  # not "already a PDF"
    one = FULL.plan([f("a.png")]).slots[SlotPos.W]
    assert (one.status, one.reason) == (SlotStatus.INCOMPATIBLE, Reason.NEEDS_MORE_FILES)
    assert FULL.plan([f("a.png"), f("b.png")]).slots[SlotPos.W].enabled
    assert FULL.plan([f("a.pdf"), f("b.pdf")]).slots[SlotPos.W].enabled  # a merge
    both = FULL.plan([f("a.pdf"), f("b.pdf")])
    assert both.slots[SlotPos.SW].status is SlotStatus.SOURCE


# --------------------------------------------------------------------------- S16: engines (DC-2)


def test_a_missing_application_disables_its_slot_and_says_which() -> None:
    no_word = Catalog.of(FULL.targets, unavailable=["word"])
    plan = no_word.plan([f("a.docx")])
    sw = plan.slots[SlotPos.SW]
    assert (sw.status, sw.reason, sw.engine) == (
        SlotStatus.INCOMPATIBLE,
        Reason.NEEDS_ENGINE,
        "word",
    )
    assert sw.target is not None  # drawn, dimmed: the user sees what would be there
    # Nothing else to choose, so the drag's own reason is the application, not "no common format".
    assert (plan.status, plan.reason, plan.engine) == (
        PlanStatus.NO_COMMON_FORMAT,
        Reason.NEEDS_ENGINE,
        "word",
    )
    assert no_word.plan([f("a.xlsx")]).ok  # Excel is there
    assert no_word.plan([f("a.png")]).ok  # and images never needed it
    mixed = no_word.plan([f("a.docx"), f("b.png")])
    assert mixed.slots[SlotPos.SW].engine == "word"  # one file that can't: the slot is off
    assert FULL.plan([f("a.docx")]).ok


def test_engines_are_a_closed_vocabulary() -> None:
    with pytest.raises(ValueError, match="libreoffice"):
        builtin("pdf", "PDF", F.PDF, WORD, requires="libreoffice")


# --------------------------------------------------------------------------- S16: More, blocked


def test_the_more_arc_holds_only_what_means_something_for_the_family() -> None:
    plan = FULL.plan([f("a.png")])
    assert [s.target.id for s in plan.more if s.target] == ["ico"]  # DC-6: ICO lives in More
    assert plan.slots[SlotPos.NW].enabled
    word = FULL.plan([f("a.docx")])
    assert word.more == ()
    assert word.slots[SlotPos.NW].status is SlotStatus.EMPTY  # an empty arc is never opened
    many = Catalog.of([*FULL.targets, *(plugin(f"p{i}") for i in range(MORE_ARC_MAX + 3))])
    assert many.plan([f("a.png")]).more_overflow == 4  # ICO and nine plugins, six shown
    assert many.plan([f("a.docx")]).more_overflow == 0


def test_a_blocked_drag_shows_its_own_family_or_the_image_wheel() -> None:
    lone_pdf = Catalog.of(BUILTINS).plan([f("a.pdf")])  # today: nothing converts a PDF
    assert lone_pdf.reason is Reason.UNSUPPORTED_FORMAT
    assert len(drawn(lone_pdf)) == 7  # the image wheel, dimmed, as before S16
    folder = FULL.plan([f("dir", is_dir=True)])
    assert len(drawn(folder)) == 7
    remote = FULL.plan([FileInfo(Path("a.docx"), F.DOCX, is_local=False)])
    assert remote.reason is Reason.NOT_LOCAL
    assert drawn(remote) == {SlotPos.SW: "pdf"}  # a Word drag keeps the Word wheel
    assert not any(s.enabled for s in remote.slots.values())


def test_target_validation_for_the_new_kinds() -> None:
    with pytest.raises(ValueError, match="output format"):
        Target("c", "C", TargetKind.COMBINE, None, frozenset({F.PNG}), "p")
    with pytest.raises(ValueError, match="several files"):
        Target("c", "C", TargetKind.COMBINE, F.PDF, frozenset({F.PNG}), "p", fanout=True)
    with pytest.raises(ValueError, match="several files"):
        Target("c", "C", TargetKind.COMPRESS, None, frozenset({F.PNG}), "p", fanout=True)


# --------------------------------------------------------------------------- S16: many in, many out

COMBINE_PDF = Target(
    "combine", "Combine", TargetKind.COMBINE, F.PDF, frozenset({F.PNG, F.JPEG, F.PDF}), "p"
)


def test_a_task_reads_its_first_source_and_the_others_in_order() -> None:
    one = _task({})
    assert one.more_sources == ()
    assert one.sources == (one.source,)

    a, b, c = Path(r"C:\x\a.png"), Path(r"C:\x\b.png"), Path(r"C:\x\c.pdf")
    many = Task("j", 1, a, COMBINE_PDF, Path(r"C:\dl"), more_sources=[b, c])  # type: ignore[arg-type]
    assert many.more_sources == (b, c)  # a list is frozen into a tuple, so the task still hashes
    assert many.sources == (a, b, c)
    assert hash(many) == hash(pickle.loads(pickle.dumps(many)))
    for clone in (pickle.loads(pickle.dumps(many)), copy.copy(many), copy.deepcopy(many)):
        assert clone == many
        assert clone.sources == (a, b, c)


def test_a_folder_of_pages_is_a_created_file_with_members() -> None:
    source = Path(r"C:\x\report.pdf")
    single = CreatedFile(Path(r"C:\x\report.jpg"), 10, 1, source)
    assert single.members == ()
    assert not single.is_folder

    folder = Path(r"C:\x\report")
    pages = tuple(
        CreatedFile(folder / f"page 00{n}.jpg", 10 * n, n, source, file_id=n) for n in (1, 2)
    )
    created = CreatedFile(folder, 30, 5, source, members=pages)
    assert created.is_folder
    assert created.members == pages
    result = TaskResult("j", 1, source, TaskStatus.OK, output=created)
    assert pickle.loads(pickle.dumps(result)) == result
    assert JobResult("j", BUILTINS[0], (result,)).outputs == (created,)


def test_a_failed_many_in_task_names_the_file_that_failed_it() -> None:
    a, b = Path(r"C:\x\a.png"), Path(r"C:\x\b.png")
    task = Task("j", 1, a, COMBINE_PDF, Path(r"C:\dl"), more_sources=(b,))
    plain = TaskResult.failure(task, ErrorCode.UNREADABLE)
    assert plain.culprit is None
    named = TaskResult.failure(task, ErrorCode.UNREADABLE, culprit=b)
    assert named.source == a  # the task's first source, as ever
    assert named.culprit == b
    assert pickle.loads(pickle.dumps(named)) == named


def test_a_job_counts_the_files_that_were_dropped() -> None:
    a = Path(r"C:\x\a.png")
    result = TaskResult("j", 1, a, TaskStatus.OK)
    assert JobResult("j", BUILTINS[0], (result, result)).file_count == 2  # one result per file
    combined = JobResult("j", COMBINE_PDF, (result,), input_count=5)  # one result for five files
    assert combined.file_count == 5
    assert combined.ok_count == 1
    assert combined.outcome is JobOutcome.SUCCESS
    assert pickle.loads(pickle.dumps(combined)) == combined
    assert JobResult("j", COMBINE_PDF, (), input_count=1).outcome is JobOutcome.NOTHING_TO_DO


def test_a_combine_served_by_two_plugins_needs_one_of_them_to_take_every_file() -> None:
    """One task, one converter: the plan must not enable what the dispatcher can only fail."""
    images = builtin("join", "Join", F.PDF, {F.PNG, F.JPEG}, kind=TargetKind.COMBINE)
    documents = builtin("join", "Join", F.PDF, {F.DOCX}, kind=TargetKind.COMBINE, provider="office")
    catalog = Catalog.of([images, documents])
    action = catalog.target("join")
    assert action is not None
    same = catalog._state(action, [f("a.png"), f("b.jpg")])
    assert same.status is SlotStatus.ENABLED
    mixed = catalog._state(action, [f("a.png"), f("b.docx")])
    assert mixed.status is SlotStatus.INCOMPATIBLE
    assert mixed.reason is Reason.NOT_FOR_THESE_FILES
