"""``plugins.api``: stdlib-only (R3), runtime-checkable protocols, the error hierarchy."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from morphwheel.plugins import api
from morphwheel.plugins.api import (
    API_VERSION,
    ConversionContext,
    ConversionError,
    Converter,
    EngineMissingError,
    PasswordProtectedError,
    UnreadableInputError,
    UnsupportedAnimatedError,
)


def test_api_imports_only_the_standard_library() -> None:
    """R3, read from the source: every top-level import names a stdlib module."""
    tree = ast.parse(Path(api.__file__).read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    assert roots, "the module has imports"
    assert roots <= sys.stdlib_module_names, roots - sys.stdlib_module_names


def test_version_and_protocols() -> None:
    assert API_VERSION == (0, 2)

    class Good:
        def convert(self, ctx: ConversionContext) -> None:
            ctx.progress(1.0)

    class Bad:
        pass

    assert isinstance(Good(), Converter)
    assert not isinstance(Bad(), Converter)


def test_error_hierarchy() -> None:
    for cls in (
        UnreadableInputError,
        UnsupportedAnimatedError,
        EngineMissingError,
        PasswordProtectedError,
    ):
        assert issubclass(cls, ConversionError)
    assert issubclass(ConversionError, Exception)
    assert str(UnreadableInputError("damaged")) == "damaged"


def test_an_error_can_name_the_input_that_caused_it() -> None:
    """0.2: for a target that reads several files. Optional, so 0.1 plugins raise as before."""
    assert ConversionError("x").input_path is None
    assert UnreadableInputError().input_path is None
    culprit = Path("C:/x/b.pdf")
    error = PasswordProtectedError("locked", input_path=culprit)
    assert error.input_path == culprit
    assert str(error) == "locked"
    assert error.args == ("locked",)


def test_a_0_1_context_is_still_a_context_shape_for_converters() -> None:
    """A converter written for 0.1 only reads these; 0.2 added members, removed none."""
    members = {n for n in vars(ConversionContext) if not n.startswith("_")}
    assert {"input_path", "output_path", "target_id", "options", "progress"} <= members
    assert {"input_paths", "next_output"} <= members


def test_each_api_error_reaches_its_own_code() -> None:
    """The worker turns an API error into the code the toast reads. A new error that fell through
    to ``PLUGIN_ERROR`` would show "the converter reported an error" instead of what to do."""
    from morphwheel.core.errors import ErrorCode
    from morphwheel.engine.worker_main import _error_code

    expected = {
        api.UnreadableInputError: ErrorCode.UNREADABLE,
        api.UnsupportedAnimatedError: ErrorCode.UNSUPPORTED_ANIMATED,
        api.EngineMissingError: ErrorCode.ENGINE_MISSING,
        api.PasswordProtectedError: ErrorCode.PASSWORD_PROTECTED,
        api.TooManyPagesError: ErrorCode.TOO_MANY_PAGES,
        api.ActiveContentError: ErrorCode.ACTIVE_CONTENT,
        api.ApplicationInUseError: ErrorCode.APP_IN_USE,
        api.ApplicationUnavailableError: ErrorCode.APP_UNAVAILABLE,
        api.ConversionError: ErrorCode.PLUGIN_ERROR,
    }
    subclasses = {c for c in vars(api).values() if isinstance(c, type) and issubclass(c, Exception)}
    assert subclasses == set(expected), "every public error is mapped here"
    for cls, code in expected.items():
        assert _error_code(cls("why")) == (code, "why")
