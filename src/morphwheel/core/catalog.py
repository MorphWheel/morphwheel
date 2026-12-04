"""Wheel targets, and the plan for one drag: which slots are enabled, disabled, or skip files.

Rules (approved):

- **U2, as changed by DC-5 (RD-63): 8 slots, fixed per file family.** The wheel's layout follows
  the family of what is being dragged (images, PDF, Word, Excel, PowerPoint). Inside a family a
  slot keeps its position whether or not it applies to the dragged files. A slot is *disabled*
  when every dragged file is already in its format (``SOURCE``), or when any file can't be
  converted to it (``INCOMPATIBLE``). In a mixed drag, files already in the target format are
  *skipped*, and the slot stays enabled. A slot that means nothing for the dragged family is
  ``EMPTY`` and is not drawn.
- **Mixed families (DC-7).** A slot is offered only when the same action holds it in every family
  that is being dragged, and then only when every file can take it or is skipped.
- **Actions.** Builtin targets that share an id are one action offered by several converters:
  ``"pdf"`` from the image converter and from the Office converter is one slot, and each file is
  routed to the member that accepts its format (``Catalog.route``). The members must agree on
  everything the user sees (label, kind, output, slot) and must not overlap in what they accept.
- **U3, the More arc.** NW is reserved for "More". Actions without a slot, i.e. all plugin
  targets and unslotted builtin ones, go to an outer arc in the given order, filtered to those
  that mean something for the dragged families. At most ``MORE_ARC_MAX`` items are shown.
- **Builtin privilege comes from discovery.** ``Target.is_builtin`` is set by plugin discovery
  from the directory a manifest was found in (phase-4 §4.5). It is never inferred from an id or a
  provider name. Only builtin targets may claim a slot or share an id; a slot on any other target
  is ignored.
- **Animated inputs, and formats whose engine isn't installed (HEIC, A6), make the drag
  unsupported** (MVP).
- **A target may need an application** (``Target.requires``, RD-63 DC-2): its slot is drawn,
  disabled, with ``Reason.NEEDS_ENGINE`` and the engine, while that application isn't available.
  The other slots stay usable.
- **Combine** (``TargetKind.COMBINE``, DC-9) takes every dragged file into one output, so a file
  already in the output format is an input like the others, and it needs at least two files.

Reasons are keys (``Reason``), not sentences. The UI translates them for the hub.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType

from morphwheel.core.formats import Family, FileInfo, FormatId


class SlotPos(StrEnum):
    """Compass positions, clockwise from north (phase-3 §2.2)."""

    N = "n"
    NE = "ne"
    E = "e"
    SE = "se"
    S = "s"
    SW = "sw"
    W = "w"
    NW = "nw"


SLOT_ORDER: tuple[SlotPos, ...] = tuple(SlotPos)
MORE_SLOT = SlotPos.NW
MORE_ARC_MAX = 6
COMBINE_MIN_FILES = 2


class TargetKind(StrEnum):
    CONVERT = "convert"
    COMPRESS = "compress"  # same format in, same format out, smaller
    COMBINE = "combine"  # every dragged file into one output (RD-63, DC-9)


class Engine(StrEnum):
    """An application on the user's PC that a target drives (RD-63, DC-2). Never bundled."""

    WORD = "word"
    EXCEL = "excel"
    POWERPOINT = "powerpoint"


@dataclass(frozen=True)
class Target:
    id: str  # unique: "jpeg", "compress", "com.jdoe.heicpro:tiff"
    label: str  # shown on the wheel: "JPG"
    kind: TargetKind
    output_format: FormatId | None  # None for COMPRESS (keeps the input format)
    accepts: frozenset[FormatId]
    provider: str  # id of the plugin that provides it
    is_builtin: bool = False  # set by discovery from the manifest's location, never by the manifest
    slot: SlotPos | None = None  # honored only when is_builtin
    fanout: bool = False  # one file in, one or many files out (a PDF's pages); CONVERT only
    requires: Engine | None = None  # an application this target drives, or None
    # Set by the catalog only: the targets one action merges. A merged target is what the wheel
    # shows; a task always carries a member (``Catalog.route``), never the merged view.
    members: tuple[Target, ...] = ()

    def __post_init__(self) -> None:
        # Manifests (S3) deliver plain strings, and the core compares enums with ``is``: coerce
        # first, which also rejects unknown values (ValueError).
        coerce = object.__setattr__
        coerce(self, "kind", TargetKind(self.kind))
        if self.output_format is not None:
            coerce(self, "output_format", FormatId(self.output_format))
        coerce(self, "accepts", frozenset(FormatId(f) for f in self.accepts))
        if self.slot is not None:
            coerce(self, "slot", SlotPos(self.slot))
        if self.requires is not None:
            coerce(self, "requires", Engine(self.requires))
        if self.kind is not TargetKind.COMPRESS and self.output_format is None:
            raise ValueError(f"{self.kind.value} target {self.id!r} needs an output format")
        if self.kind is TargetKind.COMPRESS and self.output_format is not None:
            raise ValueError(f"compress target {self.id!r} must keep the input format")
        if self.fanout and self.kind is not TargetKind.CONVERT:
            raise ValueError(f"{self.id!r}: only a convert target can give several files")

    @property
    def families(self) -> frozenset[Family]:
        """The file families whose wheel this target belongs to: those it accepts, and for a
        plain conversion the output's own (a PDF drag shows PDF, as its source). A target that
        gives several files is not that: "a PDF's pages as JPG" is no part of the image wheel."""
        families = {f.family for f in self.accepts}
        if self.kind is TargetKind.CONVERT and not self.fanout and self.output_format is not None:
            families.add(self.output_format.family)
        return frozenset(families)


class Verdict(StrEnum):
    CONVERT = "convert"
    SKIP = "skip"  # already in the target format
    INCOMPATIBLE = "incompatible"


class SlotStatus(StrEnum):
    ENABLED = "enabled"
    SOURCE = "source"  # every file is already in this format
    INCOMPATIBLE = "incompatible"
    EMPTY = "empty"  # no target here (or More with nothing in it)


class PlanStatus(StrEnum):
    OK = "ok"
    NOT_SUPPORTED = "not_supported"
    NO_COMMON_FORMAT = "no_common_format"


class Reason(StrEnum):
    # Whole-drag reasons, in precedence order (the first one that applies is shown).
    NO_FILES = "no_files"
    FOLDER = "folder"
    NOT_LOCAL = "not_local"
    ENGINE_MISSING = "engine_missing"
    ANIMATED = "animated"
    UNKNOWN_FORMAT = "unknown_format"
    UNSUPPORTED_FORMAT = "unsupported_format"  # known, but no target converts it (e.g. PDF input)
    NO_COMMON_FORMAT = "no_common_format"
    # Per-slot reasons, shown in the hub while hovering a disabled slot.
    IS_SOURCE = "is_source"
    CONVERT_FIRST = "convert_first"  # Compress on a format it can't re-encode (e.g. HEIC)
    NOT_FOR_THESE_FILES = "not_for_these_files"
    NEEDS_MORE_FILES = "needs_more_files"  # Combine on a single file
    # Per slot, and for the whole drag when it is why nothing can be chosen.
    NEEDS_ENGINE = "needs_engine"  # the application the target drives isn't available


_DRAG_REASON_ORDER = (
    Reason.FOLDER,
    Reason.NOT_LOCAL,
    Reason.ENGINE_MISSING,
    Reason.ANIMATED,
    Reason.UNKNOWN_FORMAT,
    Reason.UNSUPPORTED_FORMAT,
)


@dataclass(frozen=True)
class SlotState:
    status: SlotStatus
    target: Target | None = None
    skip_count: int = 0
    reason: Reason | None = None
    engine: Engine | None = None  # with ``Reason.NEEDS_ENGINE``: which application

    @property
    def enabled(self) -> bool:
        return self.status is SlotStatus.ENABLED


@dataclass(frozen=True)
class WheelPlan:
    status: PlanStatus
    file_count: int
    slots: Mapping[SlotPos, SlotState]  # always all 8 positions
    more: tuple[SlotState, ...] = ()
    more_overflow: int = 0  # arc targets that didn't fit in the arc
    reason: Reason | None = None
    engine: Engine | None = None  # with ``Reason.NEEDS_ENGINE``

    @property
    def ok(self) -> bool:
        return self.status is PlanStatus.OK


@dataclass
class Catalog:
    """The targets on offer, validated once. ``plan()`` is called per drag."""

    targets: Sequence[Target]
    missing_engines: frozenset[FormatId] = frozenset()
    unavailable: frozenset[Engine] = frozenset()  # applications a target may need, not found
    _actions: dict[str, Target] = field(init=False, repr=False)
    _slotted: dict[tuple[SlotPos, Family], Target] = field(init=False, repr=False)
    _arc: tuple[Target, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._actions = _merge(self.targets)
        slotted: dict[tuple[SlotPos, Family], Target] = {}
        arc: list[Target] = []
        for action in self._actions.values():
            if action.is_builtin and action.slot is not None:
                if action.slot is MORE_SLOT:
                    raise ValueError(f"{action.id!r}: the NW slot is reserved for More")
                for family in sorted(action.families):  # a stable message
                    if (action.slot, family) in slotted:
                        raise ValueError(
                            f"slot {action.slot} claimed twice for {family.value} files"
                        )
                    slotted[action.slot, family] = action
            else:
                arc.append(action)  # third-party slots are ignored on purpose
        self._slotted = slotted
        self._arc = tuple(arc)

    @classmethod
    def of(
        cls,
        targets: Iterable[Target],
        *,
        missing_engines: Iterable[FormatId] = (),
        unavailable: Iterable[Engine] = (),
    ) -> Catalog:
        return cls(tuple(targets), frozenset(missing_engines), frozenset(unavailable))

    @property
    def arc_targets(self) -> tuple[Target, ...]:
        return self._arc

    def target(self, target_id: str) -> Target | None:
        """The action with this id: the target itself, or the merged view of its members."""
        return self._actions.get(target_id)

    def route(self, target_id: str, fmt: FormatId | None) -> Target | None:
        """The target whose converter takes a file of ``fmt`` for this action, or ``None``.
        This, never a merged view, is what a task carries."""
        action = self._actions.get(target_id)
        if action is None or fmt is None:
            return None
        return next((m for m in action.members or (action,) if fmt in m.accepts), None)

    # ----------------------------------------------------------------- per file
    @staticmethod
    def classify(info: FileInfo, target: Target) -> Verdict:
        if info.format is None:
            return Verdict.INCOMPATIBLE
        if target.kind is TargetKind.CONVERT and info.format is target.output_format:
            return Verdict.SKIP
        return Verdict.CONVERT if info.format in target.accepts else Verdict.INCOMPATIBLE

    def file_problem(self, info: FileInfo) -> Reason | None:
        """Why this file can't take part in any conversion, or ``None`` if it can."""
        if info.is_dir:
            return Reason.FOLDER
        if not info.is_local:
            return Reason.NOT_LOCAL
        if info.format is None:
            return Reason.UNKNOWN_FORMAT
        if info.format in self.missing_engines:
            return Reason.ENGINE_MISSING
        if info.animated:
            return Reason.ANIMATED
        if not any(self.classify(info, t) is Verdict.CONVERT for t in self._actions.values()):
            return Reason.UNSUPPORTED_FORMAT
        return None

    # ----------------------------------------------------------------- per drag
    def plan(self, files: Sequence[FileInfo]) -> WheelPlan:
        if not files:
            return self._blocked(files, Reason.NO_FILES)
        problems = {p for p in (self.file_problem(f) for f in files) if p is not None}
        if problems:
            reason = next(r for r in _DRAG_REASON_ORDER if r in problems)
            return self._blocked(files, reason)

        families = frozenset(f.format.family for f in files if f.format is not None)
        arc = tuple(t for t in self._arc if t.families >= families)
        more = tuple(self._state(t, files) for t in arc[:MORE_ARC_MAX])
        slots = {
            pos: SlotState(SlotStatus.ENABLED if arc else SlotStatus.EMPTY)
            if pos is MORE_SLOT  # with nothing to offer it reads as a gap (S9)
            else self._slot_state(pos, families, files)
            for pos in SLOT_ORDER
        }
        offered = [s for p, s in slots.items() if p is not MORE_SLOT] + list(more)
        usable = any(s.enabled for s in offered)
        # Nothing to choose, and an application that isn't there is why: say that, not
        # "no common format" (a Word drag on a PC without Word).
        blocker = None if usable else next((s for s in offered if s.engine is not None), None)
        return WheelPlan(
            status=PlanStatus.OK if usable else PlanStatus.NO_COMMON_FORMAT,
            file_count=len(files),
            slots=MappingProxyType(slots),
            more=more,
            more_overflow=max(0, len(arc) - MORE_ARC_MAX),
            reason=None
            if usable
            else (Reason.NEEDS_ENGINE if blocker is not None else Reason.NO_COMMON_FORMAT),
            engine=None if blocker is None else blocker.engine,
        )

    def _layout(self, pos: SlotPos, families: frozenset[Family]) -> Target | None:
        """The action at ``pos`` for a drag of these families: the same one in each, or none."""
        found = {self._slotted.get((pos, family)) for family in families}
        return next(iter(found)) if len(found) == 1 else None

    def _slot_state(
        self, pos: SlotPos, families: frozenset[Family], files: Sequence[FileInfo]
    ) -> SlotState:
        target = self._layout(pos, families)
        return SlotState(SlotStatus.EMPTY) if target is None else self._state(target, files)

    def _state(self, target: Target, files: Sequence[FileInfo]) -> SlotState:
        verdicts = [self.classify(f, target) for f in files]
        if Verdict.INCOMPATIBLE in verdicts:
            reason = (
                Reason.CONVERT_FIRST
                if target.kind is TargetKind.COMPRESS
                else Reason.NOT_FOR_THESE_FILES
            )
            return SlotState(SlotStatus.INCOMPATIBLE, target, reason=reason)
        skips = verdicts.count(Verdict.SKIP)
        if skips == len(verdicts):
            return SlotState(SlotStatus.SOURCE, target, skip_count=skips, reason=Reason.IS_SOURCE)
        if target.kind is TargetKind.COMBINE:
            if len(files) < COMBINE_MIN_FILES:
                return SlotState(SlotStatus.INCOMPATIBLE, target, reason=Reason.NEEDS_MORE_FILES)
            # One task, so one converter must take every file (the dispatcher's rule too).
            if not any(
                all(f.format in m.accepts for f in files) for m in target.members or (target,)
            ):
                return SlotState(SlotStatus.INCOMPATIBLE, target, reason=Reason.NOT_FOR_THESE_FILES)
        for info, verdict in zip(files, verdicts, strict=True):
            member = self.route(target.id, info.format) if verdict is Verdict.CONVERT else None
            if member is not None and member.requires in self.unavailable:
                return SlotState(
                    SlotStatus.INCOMPATIBLE,
                    target,
                    reason=Reason.NEEDS_ENGINE,
                    engine=member.requires,
                )
        return SlotState(SlotStatus.ENABLED, target, skip_count=skips)

    def _blocked(self, files: Sequence[FileInfo], reason: Reason) -> WheelPlan:
        """A plan where nothing can be selected: every slot shown dimmed (phase-3 §3.1).

        The layout is the dragged family's when the files are one family that something can
        convert; otherwise the image wheel, the one a user knows (a lone PDF, a folder).
        """
        family = self._blocked_family(files)
        slots = {}
        for pos in SLOT_ORDER:
            target = self._slotted.get((pos, family))
            status = SlotStatus.EMPTY if target is None else SlotStatus.INCOMPATIBLE
            slots[pos] = SlotState(status, target, reason=reason)
        return WheelPlan(
            status=PlanStatus.NOT_SUPPORTED,
            file_count=len(files),
            slots=MappingProxyType(slots),
            reason=reason,
        )

    def _blocked_family(self, files: Sequence[FileInfo]) -> Family:
        families = {f.format.family for f in files if f.format is not None}
        if len(families) == 1:
            (family,) = families
            if any(f.family is family for t in self._actions.values() for f in t.accepts):
                return family
        return Family.IMAGE


def _merge(targets: Sequence[Target]) -> dict[str, Target]:
    """Targets by id, in their given order; builtin targets that share an id become one action."""
    groups: dict[str, list[Target]] = {}
    for target in targets:
        groups.setdefault(target.id, []).append(target)
    actions: dict[str, Target] = {}
    for target_id, members in groups.items():
        first = members[0]
        if len(members) == 1:
            actions[target_id] = first
            continue
        if not all(m.is_builtin for m in members):
            raise ValueError(f"target ids must be unique: {target_id!r}")
        seen: set[FormatId] = set()
        for member in members:
            same = (member.label, member.kind, member.output_format, member.slot, member.fanout)
            if same != (first.label, first.kind, first.output_format, first.slot, first.fanout):
                raise ValueError(
                    f"target ids must be unique: the {target_id!r} targets differ in what they "
                    f"show, so they can't be one action"
                )
            if seen & member.accepts:
                raise ValueError(
                    f"target ids must be unique: two {target_id!r} targets accept the same format"
                )
            seen |= member.accepts
        actions[target_id] = replace(
            first, accepts=frozenset(seen), requires=None, members=tuple(members)
        )
    return actions
