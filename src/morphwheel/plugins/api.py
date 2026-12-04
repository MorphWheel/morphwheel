"""The public plugin SDK (phase-4 §4.5). Plugin authors import **only** this module.

It uses the standard library alone (rule R3, enforced by import-linter), so a plugin needs nothing
from Morphwheel's internals, and this module can't change behind an author's back. Morphwheel's
own builtin converter (``morphwheel.builtin.pillow_images``) is written against the same API, so
the API is exercised from sprint S3 on.

Contract for a converter:

- ``convert(ctx)`` reads ``ctx.input_path`` and writes **only** to ``ctx.output_path``, a temp file
  Morphwheel chose. Morphwheel renames it to its final name afterwards; the converter never picks
  names, never writes elsewhere, and never touches the input (the source is fingerprinted before
  and after, and a change is reported as a critical error).
- Raise :class:`ConversionError` (or a subclass) for an expected failure. The toast shows a fixed
  sentence per error; the message goes to the log, so keep it free of paths. Any other exception
  is reported as a plugin error with its traceback in the log.
- ``ctx.progress(fraction)`` is optional and cheap; call it for long conversions. A conversion
  that reports progress is given more time before it is stopped.
- Converters run in worker processes without Qt. They must be importable without side effects.

Since 0.2, for targets that declare it in ``plugin.toml``:

- **Several inputs** (``kind = "combine"``): ``ctx.input_paths`` holds every file, in the order
  they go into the one output; ``ctx.input_path`` is the first. When one input is the reason for
  a failure, pass it as ``ConversionError(..., input_path=that_file)`` so the toast can name it.
- **Several outputs** (``fanout = true``): call ``ctx.next_output()`` once per output file, in
  order, and write each returned temp file. One output becomes a file; several become a folder
  of numbered files. A file that is asked for and left empty fails the conversion.

Versioning: ``API_VERSION`` is ``(major, minor)``. A manifest's ``api`` must match the major.
While the major is 0, its minor may be the current one or an older one: a 0.1 plugin runs
unchanged under 0.2. What 0.2 added is refused in a manifest that declares 0.1.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, runtime_checkable

API_VERSION: tuple[int, int] = (0, 2)


@runtime_checkable
class ConversionContext(Protocol):
    """What a converter is given for one task."""

    @property
    def input_path(self) -> Path:
        """The source file (the first one, when there are several). Read-only by contract."""
        ...

    @property
    def input_paths(self) -> tuple[Path, ...]:
        """Every source file, in order (0.2). One element unless the target is a combine."""
        ...

    @property
    def output_path(self) -> Path:
        """The temp file to write. It exists and is empty when ``convert`` starts.

        For a ``fanout`` target this is the file the latest ``next_output()`` returned (the
        first one, if it was never called).
        """
        ...

    def next_output(self) -> Path:
        """A new, empty temp file for the next output of a ``fanout`` target (0.2).

        Raises ``RuntimeError`` for any other target: those have exactly one output.
        """
        ...

    @property
    def target_id(self) -> str:
        """The target's id as declared in ``plugin.toml`` (for example ``"jpeg"``)."""
        ...

    @property
    def options(self) -> Mapping[str, object]:
        """Quality and compress presets, read-only. Keys are documented per target."""
        ...

    def progress(self, fraction: float) -> None:
        """Report progress in ``[0.0, 1.0]``. May be called often; it never raises."""
        ...


@runtime_checkable
class Converter(Protocol):
    def convert(self, ctx: ConversionContext) -> None: ...


@runtime_checkable
class Previewer(Protocol):
    """A converter that can also show a file before anything is made of it.

    Morphwheel asks its own PDF tools for the pictures in the Combine window. It doesn't
    ask a third-party plugin yet, so implementing this has no effect there.
    """

    def preview(self, path: Path, max_side: int) -> tuple[bytes, int]:
        """``(PNG bytes, page count)`` for the file's first page, at most ``max_side``
        pixels a side. Writes nothing. Raises :class:`ConversionError` when it can't."""
        ...


class ConversionError(Exception):
    """An expected failure. The toast says so in a fixed sentence; the message goes to the log.

    ``input_path`` (0.2, optional) names the one input that caused it, for a target that reads
    several. It is ignored unless it is one of ``ctx.input_paths``.
    """

    def __init__(self, *args: object, input_path: Path | None = None) -> None:
        super().__init__(*args)
        self.input_path = input_path


class UnreadableInputError(ConversionError):
    """The input can't be decoded: damaged, truncated, or not what its extension says."""


class UnsupportedAnimatedError(ConversionError):
    """The input is an animated image. Animated inputs are out of scope (phase-2 §3.3)."""


class EngineMissingError(ConversionError):
    """The format needs an engine that isn't installed, such as HEIC support (decision A6)."""


class PasswordProtectedError(ConversionError):
    """The input opens only with a password (0.2). Morphwheel never asks for one."""


class TooManyPagesError(ConversionError):
    """The input has more pages than the converter takes in one conversion (0.2)."""


class ActiveContentError(ConversionError):
    """The input carries macros or controls (0.2). Morphwheel never lets them run, so a file with
    them is refused rather than converted with them switched off behind the user's back."""


class ApplicationInUseError(ConversionError):
    """The application the target drives is open for the user, and sharing it would put their
    work at risk (0.2). Raised by Morphwheel's own Office converter for PowerPoint, which the
    toast names."""


class ApplicationUnavailableError(ConversionError):
    """The application the target drives couldn't be started, or refused a safety setting (0.2).
    The toast names Microsoft Office, the only application a bundled target drives."""
