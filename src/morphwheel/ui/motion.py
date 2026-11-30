"""Spring motion (RD-48, S8 file 16): the physics behind the iOS-like feel.

A ``Spring`` is a damped harmonic oscillator solved in closed form, so its value at any time is
exact and time comes in as an argument (``t_ns``): tests step it like the wheel's ``Track``.

Rules:

- **Interruptible.** ``retarget`` starts a new spring from the current value *and velocity*: a
  hover that moves on mid-bulge turns smoothly instead of restarting from rest.
- **It ends.** Every spring has a settle time: past it, the value is exactly the target, so a
  frame timer that asks ``done`` stops (no tail of sub-pixel frames keeps the GUI thread busy
  during a drag).
- **Presets in SwiftUI's terms:** a ``response`` (the period, in seconds) and a damping ratio
  (1: no overshoot; below 1: a small one). They live here, named for what they move.
- **Animations off (C7, RD-48's setting) is the caller's:** with motion disabled, callers use a
  0 ms ``Track`` or jump, as before. This module only says how a spring moves.
- ``easing`` turns a preset into a ``QEasingCurve`` and a duration for the Qt animations
  (toasts, the settings window), which run on Qt's own clock.
"""

from __future__ import annotations

import functools
import math
from dataclasses import dataclass

from PySide6.QtCore import QEasingCurve

NS = 1_000_000_000
SETTLE_EPS = 4e-3  # of the distance travelled: 0.016 px of a 4 px bulge, far below a pixel
MIN_EPS = 1e-3  # an absolute floor: 0.004 px of a bulge, 0.14 px of the scale at size L
MAX_SETTLE_S = 2.0
_SCAN_STEP_S = 0.004
MAX_CUSTOM_CURVES = 10  # PySide6's limit on QEasingCurve.setCustomType functions


@dataclass(frozen=True)
class Preset:
    """A spring's character: ``response`` seconds per oscillation, ``damping`` ratio."""

    response: float
    damping: float

    @property
    def stiffness(self) -> float:
        return (2 * math.pi / self.response) ** 2

    @property
    def friction(self) -> float:
        return 4 * math.pi * self.damping / self.response


# What moves, and how (tuned against captures; dismissals are not springs, RD-48).
APPEAR = Preset(0.34, 0.74)  # the wheel's scale: a small pop past 1, then settles
HOVER = Preset(0.24, 0.66)  # a slot standing proud: quick, with a hint of overshoot
ARC = Preset(0.30, 0.84)  # the More arc unfolding
TOAST = Preset(0.42, 0.80)  # a toast rising, the stack gliding
CONTROL = Preset(0.26, 0.82)  # a switch's knob, a picker's selection
PAGE = Preset(0.36, 1.0)  # a settings page arriving: no overshoot on text


@dataclass(frozen=True)
class Spring:
    """From ``from_v`` (moving at ``velocity_0`` units per second) toward ``to_v``, from
    ``start_ns``. ``end_ns`` is when it has settled."""

    start_ns: int
    from_v: float
    to_v: float
    preset: Preset
    velocity_0: float = 0.0

    @functools.cached_property
    def end_ns(self) -> int:
        return self.start_ns + round(_settle_s(self) * NS)

    def _x(self, dt: float) -> tuple[float, float]:
        """The displacement from the target and its velocity, ``dt`` seconds in."""
        return _solve(self.from_v - self.to_v, self.velocity_0, self.preset, dt)

    def value(self, t_ns: int) -> float:
        if t_ns >= self.end_ns:
            return self.to_v
        if t_ns <= self.start_ns:
            return self.from_v
        return self.to_v + self._x((t_ns - self.start_ns) / NS)[0]

    def velocity(self, t_ns: int) -> float:
        if t_ns >= self.end_ns:
            return 0.0
        if t_ns <= self.start_ns:
            return self.velocity_0
        return self._x((t_ns - self.start_ns) / NS)[1]

    def done(self, t_ns: int) -> bool:
        return t_ns >= self.end_ns

    def retarget(self, t_ns: int, to_v: float, preset: Preset | None = None) -> Spring:
        """A spring toward ``to_v`` from where this one is now, keeping its speed."""
        return Spring(t_ns, self.value(t_ns), to_v, preset or self.preset, self.velocity(t_ns))


def _solve(x0: float, v0: float, p: Preset, t: float) -> tuple[float, float]:
    """Displacement and velocity of a unit mass: x'' + c x' + k x = 0, x(0)=x0, x'(0)=v0."""
    w0 = math.sqrt(p.stiffness)
    zeta = p.friction / (2 * w0)
    if zeta < 1.0 - 1e-9:
        wd = w0 * math.sqrt(1 - zeta * zeta)
        a, b = x0, (v0 + zeta * w0 * x0) / wd
        decay = math.exp(-zeta * w0 * t)
        cos, sin = math.cos(wd * t), math.sin(wd * t)
        x = decay * (a * cos + b * sin)
        v = decay * ((b * wd - zeta * w0 * a) * cos - (a * wd + zeta * w0 * b) * sin)
        return x, v
    if zeta <= 1.0 + 1e-9:  # critical
        decay = math.exp(-w0 * t)
        b = v0 + w0 * x0
        return decay * (x0 + b * t), decay * (b - w0 * (x0 + b * t))
    root = w0 * math.sqrt(zeta * zeta - 1)
    r1, r2 = -zeta * w0 + root, -zeta * w0 - root
    a = (v0 - r2 * x0) / (r1 - r2)
    b = x0 - a
    e1, e2 = math.exp(r1 * t), math.exp(r2 * t)
    return a * e1 + b * e2, a * r1 * e1 + b * r2 * e2


def _settle_s(s: Spring) -> float:
    """When the spring stays within ``SETTLE_EPS`` of its target, slow enough to stop."""
    x0, v0, p = s.from_v - s.to_v, s.velocity_0, s.preset
    span = max(abs(x0), abs(v0) / math.sqrt(p.stiffness), 1e-9)
    eps = max(SETTLE_EPS * span, MIN_EPS)  # a tiny retarget doesn't tick for half a second
    w0 = math.sqrt(p.stiffness)
    zeta = p.friction / (2 * w0)
    if zeta < 1.0 - 1e-9:  # the envelope bounds every later swing
        wd = w0 * math.sqrt(1 - zeta * zeta)
        amp = math.hypot(x0, (v0 + zeta * w0 * x0) / wd) * (1 + w0 / wd)
        if amp <= eps:
            return 0.0
        return min(MAX_SETTLE_S, math.log(amp / eps) / (zeta * w0))
    last = 0.0
    t = 0.0
    while t <= MAX_SETTLE_S:  # no oscillation: scan for the last time it was still moving
        x, v = _solve(x0, v0, p, t)
        if abs(x) > eps or abs(v) > eps * w0:
            last = t
        t += _SCAN_STEP_S
    return min(MAX_SETTLE_S, last + _SCAN_STEP_S)


def settle_ms(preset: Preset) -> int:
    """How long a move from rest takes to settle, in milliseconds."""
    return math.ceil(_settle_s(Spring(0, 0.0, 1.0, preset)) * 1000)


def easing(preset: Preset) -> tuple[QEasingCurve, int]:
    """A ``QEasingCurve`` for a move from rest under ``preset``, and its duration in ms. The
    curve may pass 1 (the overshoot) and ends at exactly 1."""
    return QEasingCurve(_curve_for(preset)), settle_ms(preset)


@functools.cache
def _curve_for(preset: Preset) -> QEasingCurve:
    """One curve per preset, kept for the life of the process: Qt holds only a raw pointer to a
    custom easing function, so the function must never be collected while an animation uses
    it (a collected one crashed ``QVariantAnimation.start``, 2026-11-29)."""
    if len(_KEPT) >= MAX_CUSTOM_CURVES:  # PySide evaluates an 11th custom curve as linear
        raise RuntimeError(f"more than {MAX_CUSTOM_CURVES} spring curves: reuse a preset")
    spring = Spring(0, 0.0, 1.0, preset)
    total = spring.end_ns

    def curve(progress: float) -> float:
        return 1.0 if progress >= 1.0 else spring.value(round(progress * total))

    _KEPT.append(curve)
    eased = QEasingCurve()
    eased.setCustomType(curve)
    return eased


_KEPT: list[object] = []  # the custom easing functions, never released
