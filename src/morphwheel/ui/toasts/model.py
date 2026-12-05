"""What a toast says (phase-3 §5): a ``JobResult`` or an undo outcome becomes a ``ToastModel``.

Pure data in, data plus translatable strings out. The strings live here, in the UI layer, so the
core never carries sentences (D3, D3a). Every string goes through ``ui.text.tr`` with the
context ``"Toast"``.

Timing rules (phase-3 §5): success and info disappear after 6 s, errors after 12 s, a critical
alert never by itself, and a working toast stays until its job's result replaces it. A working
toast for a single file appears only when the job runs longer than ``WORKING_DELAY_MS`` (§3).

Buttons (the §5 mockups), as ``ToastAction``s the widget turns into buttons:

- a success with outputs: *Show in folder* and *Undo* (*Undo all* for several outputs);
- a partial batch: *Details* and *Show in folder*; an error: *Details*;
- the critical alert: *Details* and *Show in folder* (the changed source);
- "Not undone": *Show in folder* for a file that is still there; everything else has none.

An action carries data, never a command: *Undo* carries the job id and the app asks the undo
registry (D5); *Show in folder* carries a path the app created or the user dragged; *Details*
carries the full text (every failed file with its whole path and the converter's own message,
not only the three names the body shows).

*Undo* asks first (RD-60): its action carries a ``ToastConfirm``, the question the toast turns
into before anything goes to the Recycle Bin. Unanswered for ``CONFIRM_MS``, the result comes
back and nothing is done.

Every failure says what happened and what to do next (RD-59, RD-60).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from morphwheel.core.catalog import TargetKind
from morphwheel.core.errors import ErrorCode
from morphwheel.core.jobs import JobOutcome, JobResult, TaskResult
from morphwheel.engine.undo import UndoOutcome, UndoStatus
from morphwheel.i18n import translate

SUCCESS_MS = 6_000
ERROR_MS = 12_000
CONFIRM_MS = 10_000  # an unanswered question goes back to the result (RD-60)
STICKY = 0  # never disappears by itself
WORKING_DELAY_MS = 1_000  # a single file shows "working" only after about a second (phase-3 §3)
BODY_LINES = 3  # the body names at most this many files; Details has them all


class ToastKind(StrEnum):
    WORKING = "working"
    SUCCESS = "success"
    INFO = "info"  # an expected non-result: "Already small", "Nothing to convert"
    WARNING = "warning"  # a partial batch, "Not undone"
    ERROR = "error"
    CRITICAL = "critical"  # the source changed: persistent (phase-3 §5)
    HINT = "hint"  # a how-to note: the first-run bubble (phase-3 §6.3)


class ActionKind(StrEnum):
    SHOW_IN_FOLDER = "show_in_folder"  # payload: the Path to select in Explorer
    UNDO = "undo"  # payload: the job id (D5: the registry decides what, if anything, goes)
    DETAILS = "details"  # payload: the full text
    DISMISS = "dismiss"  # "Got it": the toast just goes (every action dismisses its toast)
    SETTINGS = "settings"  # payload: the settings page to open
    INSTALL_HEIC = "install_heic"  # the offer's button (A6): the app asks for consent first
    UPDATE = "update"  # download, verify, install and restart (RD-43)
    RELEASE_NOTES = "release_notes"  # payload: the release page's URL
    SKIP_VERSION = "skip_version"  # payload: the version never to offer again
    HELP = "help"  # open the "How to use" window (RD-57)
    RESUME = "resume"  # end the pause (RD-57): the settings store answers


class EngineFailure(StrEnum):
    """Why an engine install failed, in the engine's words (``EngineInstallError.kind``) so the
    toast can say it in ours."""

    DOWNLOAD = "download"
    MISMATCH = "mismatch"
    ARCHIVE = "archive"
    WRITE = "write"  # the engines folder couldn't be written (an OSError)


@dataclass(frozen=True)
class ToastConfirm:
    """The question an action asks inside its toast before it acts (RD-60)."""

    title: str
    body: str
    accept: str  # the button that goes ahead
    cancel: str  # the button that keeps things as they are


@dataclass(frozen=True)
class ToastAction:
    kind: ActionKind
    label: str
    payload: Path | str = ""  # see ``ActionKind``; DISMISS has none
    confirm: ToastConfirm | None = None  # asked in the toast first; ``None``: acts at once


@dataclass(frozen=True)
class Progress:
    done: int
    total: int


@dataclass(frozen=True)
class ToastModel:
    kind: ToastKind
    title: str
    body: str = ""
    duration_ms: int = SUCCESS_MS  # 0 = sticky
    actions: tuple[ToastAction, ...] = ()
    progress: Progress | None = None  # a batch's bar; None for a single file or a result

    @property
    def sticky(self) -> bool:
        return self.duration_ms == STICKY


# --------------------------------------------------------------------------- actions
def show_in_folder(path: Path) -> ToastAction:
    return ToastAction(ActionKind.SHOW_IN_FOLDER, translate("Toast", "Show in folder"), path)


def undo_action(
    job_id: str, count: int, name: str = "", *, several_originals: bool = False
) -> ToastAction:
    """Undo, which asks first (RD-60): ``name`` is the one new file (or folder of pages),
    for the question. ``several_originals``: one new file was made of many (a Combine)."""
    if count > 1:
        label = translate("Toast", "Undo all")
        confirm = ToastConfirm(
            translate("Toast", "Move %n new file(s) to the Recycle Bin?", None, count),
            translate("Toast", "The originals stay where they are."),
            translate("Toast", "Move to Recycle Bin"),
            translate("Toast", "Keep them"),
        )
    else:
        label = translate("Toast", "Undo")
        title = (
            translate("Toast", "Move %1 to the Recycle Bin?").replace("%1", name)
            if name
            else translate("Toast", "Move the new file to the Recycle Bin?")
        )
        confirm = ToastConfirm(
            title,
            translate("Toast", "The originals stay where they are.")
            if several_originals
            else translate("Toast", "The original stays where it is."),
            translate("Toast", "Move to Recycle Bin"),
            translate("Toast", "Keep it"),
        )
    return ToastAction(ActionKind.UNDO, label, job_id, confirm)


def details_action(text: str) -> ToastAction:
    return ToastAction(ActionKind.DETAILS, translate("Toast", "Details"), text)


def _output_actions(result: JobResult) -> tuple[ToastAction, ...]:
    """Show in folder for the first output, and Undo when the registry kept something (D5)."""
    outputs = result.outputs
    if not outputs:
        return ()
    undo = undo_action(
        result.job_id,
        len(outputs),
        outputs[0].path.name,
        several_originals=result.target.kind is TargetKind.COMBINE,
    )
    return (show_in_folder(outputs[0].path), undo)


def _details_text(result: JobResult) -> str:
    """What the body has no room for (RD-60): every failed file with its whole path, its
    reason, the error's code and the converter's own message, then what was made anyway and
    where the log is. The tray's alert for a critical result takes the same payload."""
    if result.target.kind is TargetKind.COMBINE:
        lines = [translate("Toast", "Combining into one PDF"), ""]
    else:
        lines = [translate("Toast", "Converting to %1").replace("%1", result.target.label), ""]
    for r in result.failed:
        lines.append(f"{_blamed(r)} — {reason_text(r.error)}")
        code = r.error.value if r.error is not None else ""
        note = " · ".join(part for part in (code, (r.detail or "").strip()) if part)
        if note:
            lines.append("    " + translate("Toast", "Error message: %1").replace("%1", note))
    if result.outputs:
        lines.append("")
        lines.append(translate("Toast", "%n new file(s) were made:", None, len(result.outputs)))
        lines.extend(str(o.path) for o in result.outputs)
    changed = [r for r in result.results if not r.source_intact]
    if changed:
        lines.append("")
        lines.append(
            translate(
                "Toast",
                "These originals changed while they were being read, so nothing was written:",
            )
        )
        lines.extend(str(_blamed(r)) for r in changed)
    lines.append("")
    lines.append(translate("Toast", "No original was changed."))
    lines.append(translate("Toast", "The log has more. Open it from Settings > About > Logs."))
    return "\n".join(lines)


# --------------------------------------------------------------------------- results
def toast_for(result: JobResult) -> ToastModel:
    outcome = result.outcome
    if outcome is JobOutcome.SOURCE_CHANGED:
        return _source_changed(result)
    if outcome is JobOutcome.FAILED:
        return _failed(result)
    if outcome is JobOutcome.PARTIAL:
        return _partial(result)
    if outcome is JobOutcome.NOTHING_TO_DO:
        return ToastModel(
            ToastKind.INFO,
            translate("Toast", "Nothing to convert"),
            translate("Toast", "%n file(s) already %1", None, result.skipped_count).replace(
                "%1", result.target.label
            ),
        )
    if outcome is JobOutcome.ALREADY_COMPACT:
        names = ", ".join(r.source.name for r in result.already_compact[:BODY_LINES])
        return ToastModel(
            ToastKind.INFO,
            translate("Toast", "Already small"),
            translate("Toast", "%1 couldn't be made smaller").replace("%1", names),
        )
    return _success(result)


def _success(result: JobResult) -> ToastModel:
    outputs = result.outputs
    compress = result.target.kind is TargetKind.COMPRESS
    if result.target.kind is TargetKind.COMBINE and len(outputs) == 1:
        out = outputs[0]
        title = translate("Toast", "Combined into one PDF")
        files = translate("Toast", "%n file(s)", None, result.file_count)
        body = f"{out.path.name} · {files} · {human_size(out.size)}"
    elif len(outputs) == 1 and outputs[0].is_folder and not result.skipped_count:
        out = outputs[0]  # a folder of pages (DC-8)
        title = translate("Toast", "%n page(s) saved as %1", None, len(out.members)).replace(
            "%1", result.target.label
        )
        body = translate("Toast", "In a new folder: %1").replace("%1", out.path.name)
    elif len(outputs) == 1 and not result.skipped_count and not result.already_compact:
        out = outputs[0]
        title = (
            translate("Toast", "Compressed")
            if compress
            else translate("Toast", "Converted to %1").replace("%1", result.target.label)
        )
        before = human_size(_file_size(out.source))
        body = f"{out.path.name} · {before} → {human_size(out.size)}"
    else:
        if compress:
            title = translate("Toast", "%n file(s) compressed", None, len(outputs))
            if result.already_compact:
                title += " · " + translate(
                    "Toast", "%n already small", None, len(result.already_compact)
                )
        else:
            title = translate("Toast", "%n file(s) converted to %1", None, len(outputs)).replace(
                "%1", result.target.label
            )
        body = ""
        if result.skipped_count:
            body = translate(
                "Toast", "%n skipped (already %1)", None, result.skipped_count
            ).replace("%1", result.target.label)
    if any(r.used_fallback for r in result.results):
        folder = next(r.output.path.parent for r in result.results if r.used_fallback and r.output)
        note = translate(
            "Toast", "Saved to %1, because the original's folder is read-only"
        ).replace("%1", _short_folder(folder))
        body = f"{body}\n{note}" if body else note
    return ToastModel(ToastKind.SUCCESS, title, body, actions=_output_actions(result))


def _partial(result: JobResult) -> ToastModel:
    total = result.ok_count + len(result.failed)
    title = (
        translate("Toast", "%1 of %2 converted")
        .replace("%1", str(result.ok_count))
        .replace("%2", str(total))
    )
    actions: tuple[ToastAction, ...] = (details_action(_details_text(result)),)
    if result.outputs:
        actions += (show_in_folder(result.outputs[0].path),)
    return ToastModel(ToastKind.WARNING, title, _failure_lines(result.failed), ERROR_MS, actions)


def _failed(result: JobResult) -> ToastModel:
    failed = result.failed
    if result.target.kind is TargetKind.COMBINE:
        # One task read every file: the title is about the job, the body names the file.
        title = translate("Toast", "Couldn't combine the files")
        body = _failure_lines(failed)
    elif len(failed) == 1:
        title = translate("Toast", "Couldn't convert %1").replace("%1", _blamed(failed[0]).name)
        body = reason_text(failed[0].error)
    else:
        title = translate("Toast", "Couldn't convert %n file(s)", None, len(failed))
        body = _failure_lines(failed)
    actions = (details_action(_details_text(result)),)
    return ToastModel(ToastKind.ERROR, title, body, ERROR_MS, actions)


def _source_changed(result: JobResult) -> ToastModel:
    changed = [r for r in result.results if not r.source_intact]
    names = ", ".join(_blamed(r).name for r in changed[:BODY_LINES])
    body = translate("Toast", "%1 changed while it was being converted.").replace("%1", names)
    body += "\n" + translate(
        "Toast",
        "Nothing was saved. If the file is still downloading or syncing, wait a moment and "
        "try again.",
    )
    actions = (details_action(_details_text(result)), show_in_folder(_blamed(changed[0])))
    return ToastModel(
        ToastKind.CRITICAL,
        translate("Toast", "The original changed during conversion"),
        body,
        STICKY,
        actions,
    )


def _blamed(result: TaskResult) -> Path:
    """The file a failure is about: the input a many-file task named, else its source."""
    return result.culprit or result.source


def _failure_lines(failed: tuple[TaskResult, ...]) -> str:
    lines = [f"{_blamed(r).name} — {reason_text(r.error)}" for r in failed[:BODY_LINES]]
    if len(failed) > BODY_LINES:
        lines.append(translate("Toast", "and %n more", None, len(failed) - BODY_LINES))
    return "\n".join(lines)


def reason_text(code: ErrorCode | None) -> str:
    texts = {
        ErrorCode.UNREADABLE: translate(
            "Toast", "The file couldn't be read. It may be damaged. Check that it opens."
        ),
        ErrorCode.UNSUPPORTED_ANIMATED: translate(
            "Toast", "Animated images aren't supported. Only still images can be converted."
        ),
        ErrorCode.ENGINE_MISSING: translate(
            "Toast", "HEIC support isn't installed. Install it in Settings > Conversion."
        ),
        ErrorCode.PASSWORD_PROTECTED: translate(
            "Toast", "The file is protected with a password. Remove the password, then try again."
        ),
        ErrorCode.TOO_MANY_PAGES: translate(
            "Toast", "The PDF has too many pages. Up to 2,000 pages can be saved as images."
        ),
        ErrorCode.ACTIVE_CONTENT: translate(
            "Toast",
            "The file has macros, controls or an embedded web page, which Morphwheel never "
            "opens. Save a copy without them, then try again.",
        ),
        ErrorCode.APP_IN_USE: translate(
            "Toast",
            "PowerPoint is open. Close it, then try again. Morphwheel won't use PowerPoint while "
            "you're working in it.",
        ),
        ErrorCode.APP_UNAVAILABLE: translate(
            "Toast", "Microsoft Office couldn't be started. Check that it opens, then try again."
        ),
        ErrorCode.NOT_SMALLER: translate(
            "Toast", "It's already as small as Compress can make it. No new file was made."
        ),
        ErrorCode.WRITE_FAILED: translate(
            "Toast",
            "The new file couldn't be saved. Check that the folder is still there and that "
            "you can save to it.",
        ),
        ErrorCode.NO_SPACE: translate(
            "Toast", "There isn't enough disk space. Free some, then try again."
        ),
        ErrorCode.TIMEOUT: translate(
            "Toast", "The conversion took too long and was stopped. Try a smaller file."
        ),
        ErrorCode.WORKER_CRASHED: translate(
            "Toast", "The converter stopped unexpectedly. Try again."
        ),
        ErrorCode.PLUGIN_ERROR: translate(
            "Toast", "The conversion failed. Click Details to see why."
        ),
        ErrorCode.SOURCE_CHANGED: translate(
            "Toast",
            "The original changed during the conversion, so nothing was written. Try again.",
        ),
    }
    return texts.get(code, translate("Toast", "Something went wrong. Try again."))  # type: ignore[arg-type]


# --------------------------------------------------------------------------- working and undo
def working_toast(count: int, target_label: str, done: int = 0, *, name: str = "") -> ToastModel:
    """A batch shows its bar and "5 / 12"; a single file (``name``) only its title."""
    if count > 1:
        title = translate("Toast", "Converting %n file(s) to %1…", None, count).replace(
            "%1", target_label
        )
        return ToastModel(
            ToastKind.WORKING, title, f"{done} / {count}", STICKY, progress=Progress(done, count)
        )
    title = (
        translate("Toast", "Converting %1 to %2…").replace("%1", name).replace("%2", target_label)
    )
    return ToastModel(ToastKind.WORKING, title, "", STICKY)


def combining_toast(count: int) -> ToastModel:
    """A Combine at work: one result for all the files, so no "3 / 12"."""
    title = translate("Toast", "Combining %n file(s) into one PDF…", None, count)
    return ToastModel(ToastKind.WORKING, title, "", STICKY)


def undo_toast(outcome: UndoOutcome) -> ToastModel:
    if outcome.complete:
        names = ", ".join(p.name for p in outcome.recycled[:BODY_LINES])
        return ToastModel(ToastKind.SUCCESS, translate("Toast", "Moved to Recycle Bin"), names)
    changed = [i.path.name for i in outcome.items if i.status is UndoStatus.CHANGED]
    missing = [i.path.name for i in outcome.items if i.status is UndoStatus.MISSING]
    refused = [i.path.name for i in outcome.items if i.status is UndoStatus.REFUSED]
    lines = []
    if changed:
        lines.append(
            translate(
                "Toast", "%1 was edited after it was made, so it wasn't moved to the Recycle Bin."
            ).replace("%1", ", ".join(changed[:BODY_LINES]))
        )
    if missing:
        lines.append(
            translate("Toast", "%1 is no longer there.").replace(
                "%1", ", ".join(missing[:BODY_LINES])
            )
        )
    if refused:
        lines.append(
            translate("Toast", "%1 is on a drive without a Recycle Bin, so it was kept.").replace(
                "%1", ", ".join(refused[:BODY_LINES])
            )
        )
    if outcome.recycled:
        lines.append(
            translate("Toast", "%n file(s) moved to Recycle Bin", None, len(outcome.recycled))
        )
    still_there = [
        i.path
        for i in outcome.items
        if i.status in (UndoStatus.CHANGED, UndoStatus.REFUSED) and i.path.name
    ]
    actions = (show_in_folder(still_there[0]),) if still_there else ()
    title = (
        translate("Toast", "Partly undone")
        if outcome.recycled
        else translate("Toast", "Not undone")
    )
    return ToastModel(ToastKind.WARNING, title, "\n".join(lines), ERROR_MS, actions)


# --------------------------------------------------------------------------- the HEIC engine (A6)
def heic_offer_toast(size: int) -> ToastModel:
    body = translate(
        "Toast", "Install it to convert iPhone photos (HEIC). The download is %1."
    ).replace("%1", human_size(size))
    action = ToastAction(ActionKind.INSTALL_HEIC, translate("Toast", "Install"))
    return ToastModel(  # an offer, not a result: the hint's ◎, never the success ✓
        ToastKind.HINT,
        translate("Toast", "HEIC support isn't installed."),
        body,
        ERROR_MS,
        (action,),
    )


def paused_toast() -> ToastModel:
    """Said at a start that finds the pause on (RD-57; audit F3): Pause survives a restart, and
    a wheel that never appears says nothing by itself."""
    return ToastModel(  # a note from the app, not a result: the mark, never the check (RD-60)
        ToastKind.HINT,
        translate("Toast", "Morphwheel is paused"),
        translate("Toast", "The wheel won't open until you resume it."),
        ERROR_MS,
        (ToastAction(ActionKind.RESUME, translate("Toast", "Resume")),),
    )


def update_available_toast(version: str, page_url: str) -> ToastModel:
    """A newer release (RD-43): an offer, so the hint's look; the tray keeps it after it goes."""
    actions = (
        ToastAction(ActionKind.UPDATE, translate("Toast", "Update")),
        ToastAction(ActionKind.RELEASE_NOTES, translate("Toast", "What's new"), page_url),
        ToastAction(ActionKind.SKIP_VERSION, translate("Toast", "Skip this version"), version),
    )
    return ToastModel(
        ToastKind.HINT,
        translate("Toast", "Morphwheel %1 is available").replace("%1", version),
        translate("Toast", "Click Update to install it. Morphwheel restarts on its own."),
        ERROR_MS,
        actions,
    )


def update_working_toast(version: str) -> ToastModel:
    return ToastModel(
        ToastKind.WORKING,
        translate("Toast", "Downloading Morphwheel %1…").replace("%1", version),
        "",
        STICKY,
    )


def update_ready_toast(version: str) -> ToastModel:
    """Verified: Morphwheel closes in a moment (once nothing is running) and starts again."""
    return ToastModel(
        ToastKind.HINT,
        translate("Toast", "Installing Morphwheel %1").replace("%1", version),
        translate("Toast", "Morphwheel closes in a moment and starts again by itself."),
        STICKY,
    )


def update_failed_toast(kind: str) -> ToastModel:
    """A check the user asked for, or a download, that didn't succeed (``UpdateError.kind``)."""
    bodies = {
        "network": translate(
            "Toast", "Couldn't reach GitHub. Check your connection and try again."
        ),
        "release": translate(
            "Toast", "The latest release isn't ready to install yet. Try again in an hour."
        ),
        "integrity": translate(
            "Toast",
            "The download didn't match the signed release, so nothing was installed. "
            "Try again later.",
        ),
        "write": translate(
            "Toast",
            "The download couldn't be saved, so nothing was installed. Free some disk space, "
            "then try again.",
        ),
    }
    return ToastModel(
        ToastKind.ERROR,
        translate("Toast", "Couldn't update Morphwheel"),
        bodies.get(kind, bodies["network"]),
        ERROR_MS,
    )


def up_to_date_toast(version: str) -> ToastModel:
    """The answer to a check the user asked for (a result: the plain check mark)."""
    return ToastModel(
        ToastKind.INFO,
        translate("Toast", "Morphwheel is up to date"),
        translate("Toast", "Version %1 is the latest.").replace("%1", version),
    )


def heic_working_toast() -> ToastModel:
    return ToastModel(ToastKind.WORKING, translate("Toast", "Installing HEIC support…"), "", STICKY)


def heic_installed_toast() -> ToastModel:
    return ToastModel(
        ToastKind.SUCCESS,
        translate("Toast", "HEIC support installed"),
        translate("Toast", "Drag a HEIC photo to try it."),
    )


def heic_removed_toast(leftover: bool) -> ToastModel:
    body = (
        translate(
            "Toast", "Some files were in use. They'll be removed the next time Morphwheel starts."
        )
        if leftover
        else ""
    )
    return ToastModel(ToastKind.INFO, translate("Toast", "HEIC support removed"), body)


def heic_failed_toast(failure: EngineFailure, details: str) -> ToastModel:
    texts = {
        EngineFailure.DOWNLOAD: translate(
            "Toast", "The download failed. Check the connection and try again."
        ),
        EngineFailure.MISMATCH: translate(
            "Toast",
            "The download didn't match the expected file, so nothing was installed. "
            "Try again later.",
        ),
        EngineFailure.ARCHIVE: translate(
            "Toast",
            "The downloaded file couldn't be unpacked, so nothing was installed. Try again.",
        ),
        EngineFailure.WRITE: translate(
            "Toast", "The download couldn't be saved. Free some disk space, then try again."
        ),
    }
    actions = (details_action(details),)
    return ToastModel(
        ToastKind.ERROR,
        translate("Toast", "Couldn't install HEIC support"),
        texts[failure],
        ERROR_MS,
        actions,
    )


# --------------------------------------------------------------------------- helpers
def human_size(size: int) -> str:
    """``840 KB``, ``3.1 MB``: one decimal above KB, none below (phase-3 §5 mockups)."""
    if size < 1024:
        return f"{size} B"
    if size < 1024**2:
        return f"{size / 1024:.0f} KB"
    if size < 1024**3:
        return f"{size / 1024**2:.1f} MB"
    return f"{size / 1024**3:.1f} GB"


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _short_folder(folder: Path) -> str:
    """``Downloads\\Morphwheel`` rather than the whole path."""
    return "\\".join(folder.parts[-2:])
