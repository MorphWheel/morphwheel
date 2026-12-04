"""API 0.2: several inputs into one output (``join``), one input into several (``split``).

The input's own text says how to misbehave, so one plugin covers every guard:

- ``join`` writes every input's bytes, in order. An input starting with ``LOCKED`` raises
  ``PasswordProtectedError`` naming it; one starting with ``TAMPER`` gets a byte appended.
- ``split`` reads ``"<count> [word]"``: it writes ``count`` outputs. ``empty`` leaves the last
  one empty, ``sleep`` then never returns, ``slow`` pauses before each output and reports
  progress, ``quiet`` pauses the same and reports nothing, ``single`` uses ``output_path`` only,
  ``stray`` also leaves a scratch file beside its outputs.
"""

from __future__ import annotations

import time

from morphwheel.plugins.api import ConversionContext, PasswordProtectedError

PAUSE_S = 0.3


class Converter:
    def convert(self, ctx: ConversionContext) -> None:
        if ctx.target_id == "join":
            self._join(ctx)
        else:
            self._split(ctx)

    def _join(self, ctx: ConversionContext) -> None:
        parts = []
        for path in ctx.input_paths:
            data = path.read_bytes()
            if data.startswith(b"LOCKED"):
                raise PasswordProtectedError("needs a password", input_path=path)
            if data.startswith(b"TAMPER"):
                with path.open("ab") as f:
                    f.write(b"!")
            parts.append(data)
        ctx.output_path.write_bytes(b"|".join(parts))

    def _split(self, ctx: ConversionContext) -> None:
        words = ctx.input_path.read_text(encoding="ascii").split()
        count, mode = int(words[0]), (words[1] if len(words) > 1 else "")
        if mode == "single":
            ctx.output_path.write_bytes(b"page 1")
            ctx.output_path.write_bytes(b"page 1 again")  # the same file each time
            return
        for n in range(1, count + 1):
            if mode in ("slow", "quiet"):
                time.sleep(PAUSE_S)
            out = ctx.next_output()
            if not (mode == "empty" and n == count):
                out.write_bytes(b"page %d" % n)
            if mode != "quiet":
                ctx.progress(n / count)
            if mode == "stray":
                (out.parent / "scratch.bin").write_bytes(b"left behind")
        if mode == "sleep":
            time.sleep(600)
