"""``ui.motion`` (RD-48, S8 file 16): springs that end, overshoot as designed, and keep their
speed when retargeted. Time is stepped, never waited for."""

from __future__ import annotations

import math

import pytest

from morphwheel.ui.motion import (
    APPEAR,
    ARC,
    CONTROL,
    HOVER,
    MIN_EPS,
    PAGE,
    SETTLE_EPS,
    TOAST,
    Preset,
    Spring,
    easing,
    settle_ms,
)

MS = 1_000_000
PRESETS = {"appear": APPEAR, "hover": HOVER, "arc": ARC, "toast": TOAST, "control": CONTROL}


def samples(s: Spring, step_ms: int = 2) -> list[float]:
    return [
        s.value(s.start_ns + i * step_ms * MS)
        for i in range((s.end_ns - s.start_ns) // (step_ms * MS) + 2)
    ]


@pytest.mark.parametrize("name", [*PRESETS, "page"])
def test_a_spring_starts_where_it_is_and_ends_exactly_on_target(name: str) -> None:
    preset = PRESETS.get(name, PAGE)
    s = Spring(1_000 * MS, 0.94, 1.0, preset)
    assert s.value(0) == 0.94
    assert s.value(s.start_ns) == 0.94
    assert s.value(s.end_ns) == 1.0
    assert s.done(s.end_ns)
    assert not s.done(s.end_ns - 1)
    # just before the end it is already within the settle band
    band = max(SETTLE_EPS * 0.06, MIN_EPS)  # 0.06 moved, or the absolute floor
    assert abs(s.value(s.end_ns - MS) - 1.0) <= 2 * band
    assert 80 < (s.end_ns - s.start_ns) / MS < 1_000  # quick, but not a jump
    assert all(math.isfinite(v) for v in samples(s))


@pytest.mark.parametrize(
    ("preset", "low", "high"),
    [(HOVER, 1.01, 1.15), (APPEAR, 1.005, 1.08), (ARC, 1.0, 1.05), (PAGE, 0.0, 1.0)],
)
def test_overshoot_is_small_and_only_where_designed(
    preset: Preset, low: float, high: float
) -> None:
    peak = max(samples(Spring(0, 0.0, 1.0, preset)))
    assert peak <= high + 1e-9
    if preset is PAGE:
        assert peak <= 1.0 + 1e-6  # critically damped: text never swings past its place
    else:
        assert peak >= low


def test_retargeting_keeps_the_value_and_the_speed() -> None:
    first = Spring(0, 0.0, 1.0, HOVER)
    t = 60 * MS  # mid-rise: moving fast
    assert first.velocity(t) > 1.0
    second = first.retarget(t, 0.0)  # the pointer moved on
    assert second.value(t) == pytest.approx(first.value(t))
    assert second.velocity(t) == pytest.approx(first.velocity(t))  # no jolt
    after = second.value(t + 8 * MS)
    assert after > first.value(t)  # still carried up a little by its speed, then turns back
    assert second.value(second.end_ns) == 0.0


def test_velocity_is_the_derivative_of_the_value() -> None:
    for preset in (*PRESETS.values(), PAGE, Preset(0.3, 1.6)):  # over-damped too
        s = Spring(0, 0.0, 1.0, preset, velocity_0=2.0)
        for t in (5 * MS, 40 * MS, 120 * MS):
            numeric = (s.value(t + 10_000) - s.value(t - 10_000)) / 20e-6
            assert s.velocity(t) == pytest.approx(numeric, rel=1e-3, abs=1e-3)


def test_a_spring_already_at_rest_on_target_is_done_at_once() -> None:
    s = Spring(5 * MS, 1.0, 1.0, HOVER)
    assert s.done(5 * MS)
    assert s.value(6 * MS) == 1.0


def test_the_easing_curve_matches_the_spring() -> None:
    curve, ms = easing(TOAST)
    assert ms == settle_ms(TOAST)
    assert curve.valueForProgress(0.0) == pytest.approx(0.0)
    assert curve.valueForProgress(1.0) == 1.0
    spring = Spring(0, 0.0, 1.0, TOAST)
    half = spring.value(spring.end_ns // 2)
    assert curve.valueForProgress(0.5) == pytest.approx(half, abs=1e-3)


def test_more_custom_curves_than_pyside_supports_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review: PySide evaluates an 11th custom easing function as linear, silently."""
    from morphwheel.ui import motion

    monkeypatch.setattr(motion, "_KEPT", [object()] * motion.MAX_CUSTOM_CURVES)
    with pytest.raises(RuntimeError, match="reuse a preset"):
        motion._curve_for(Preset(0.5, 0.5))  # a preset the cache hasn't seen
