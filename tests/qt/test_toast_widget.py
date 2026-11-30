"""``ui.toasts.widget``: no focus ever, the buttons, the look per scheme, RTL, and the motion."""

from __future__ import annotations

import gc
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from conftest import render_widget
from morphwheel.ui.theme import Glass, Motion, Scheme, Theme, contrast
from morphwheel.ui.toasts.model import (
    ActionKind,
    Progress,
    ToastAction,
    ToastKind,
    ToastModel,
    working_toast,
)
from morphwheel.ui.toasts.widget import BADGE_PX, RISE_PX, ToastWidget, kind_color

pytestmark = pytest.mark.usefixtures("qapp")

ACTIONS = (
    ToastAction(ActionKind.SHOW_IN_FOLDER, "Show in folder", Path("C:/x/a.jpg")),
    ToastAction(ActionKind.UNDO, "Undo", "job"),
)
SUCCESS = ToastModel(ToastKind.SUCCESS, "Converted to JPG", "a.jpg · 1 KB → 1 KB", 60_000, ACTIONS)


def make(
    model: ToastModel = SUCCESS, scheme: Scheme = Scheme.DARK, motion: bool = False
) -> ToastWidget:
    return ToastWidget(model, Theme.build(scheme), Motion(motion))


def render(toast: ToastWidget) -> QImage:
    image = render_widget(toast)
    assert isinstance(image, QImage)
    return image


def test_no_focus_ever(qtbot: QtBot) -> None:
    """M2 check 7: clickable buttons on a window that never takes focus or activation."""
    toast = make()
    qtbot.addWidget(toast)
    toast.appear()
    assert toast.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert toast.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert all(b.focusPolicy() == Qt.FocusPolicy.NoFocus for b in toast.buttons)
    assert toast.close_button.focusPolicy() == Qt.FocusPolicy.NoFocus
    with qtbot.waitSignal(toast.action_clicked, timeout=1000) as clicked:
        QTest.mouseClick(toast.buttons[1], Qt.MouseButton.LeftButton)
    assert clicked.args[0] is ACTIONS[1]
    assert QApplication.focusWidget() is None
    assert not toast.isVisible()  # acted, then dismissed (animations off: at once)


def test_an_action_fires_once_and_the_close_button_dismisses(qtbot: QtBot) -> None:
    toast = make(motion=True)
    qtbot.addWidget(toast)
    toast.appear()
    toast.settle()
    fired: list[object] = []
    toast.action_clicked.connect(fired.append)
    toast.buttons[1].click()
    toast.buttons[1].click()  # during the fade: ignored (a second Undo would say "Not undone")
    toast.buttons[0].click()
    assert fired == [ACTIONS[1]]
    assert toast.dismissing
    assert not all(b.isEnabled() for b in toast.buttons)
    toast.settle()
    assert not toast.isVisible()

    toast = make()
    qtbot.addWidget(toast)
    toast.appear()
    QTest.mouseClick(toast, Qt.MouseButton.LeftButton, pos=QPoint(toast.width() // 2, 8))
    assert toast.isVisible()  # a click on the body is not a dismiss (it would lose Undo)
    with qtbot.waitSignal(toast.dismissed, timeout=1000):
        toast.close_button.click()
    assert not toast.isVisible()


@pytest.mark.parametrize("scheme", [Scheme.DARK, Scheme.LIGHT, Scheme.HIGH_CONTRAST])
def test_the_look_per_scheme(qtbot: QtBot, scheme: Scheme) -> None:
    theme = Theme.build(scheme)
    toast = make(scheme=scheme)
    qtbot.addWidget(toast)
    toast.appear()
    image = render(toast)
    corner = image.pixelColor(0, 0)
    inside = image.pixelColor(toast.width() // 2, 4)
    badge = toast.badge.geometry().center()
    ring = image.pixelColor(toast.badge.geometry().left() + 3, badge.y())  # inside the circle
    if scheme is Scheme.HIGH_CONTRAST:
        assert corner.alpha() == 255  # opaque, square (phase-3 §7)
        assert theme.border_width == 2.0
        assert not toast.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    else:
        assert corner.alpha() == 0  # the rounded corner shows the desktop
        assert inside.name() == theme.palette.surface.name()
    # RD-48: no stripe; the kind tints the badge (an outline in High Contrast).
    assert (
        image.pixelColor(1, toast.height() // 2).name()
        == image.pixelColor(toast.width() // 2, toast.height() // 2).name()
        or scheme is Scheme.HIGH_CONTRAST
    )
    if scheme is not Scheme.HIGH_CONTRAST:
        surface = theme.palette.surface
        assert ring.name() != surface.name()  # tinted
        success = theme.palette.success
        assert (ring.green() - surface.green()) * (success.green() - surface.green()) > 0
    critical = make(ToastModel(ToastKind.CRITICAL, "changed", "x", 0), scheme=scheme)
    qtbot.addWidget(critical)
    critical.appear()
    image = render(critical)
    assert image.pixelColor(critical.width() // 2, 4).name() == theme.palette.critical_bg.name()
    assert critical.badge.glyph == "⚠"


def test_kind_colors_follow_the_kind() -> None:
    p = Theme.build(Scheme.LIGHT).palette
    assert kind_color(ToastKind.WORKING, p) == p.accent
    assert kind_color(ToastKind.WARNING, p) == p.caution
    assert kind_color(ToastKind.ERROR, p) == p.critical
    assert kind_color(ToastKind.INFO, p) == p.text_secondary


def test_the_first_action_is_the_primary_one(qtbot: QtBot) -> None:
    """RD-48: the first button is filled with the accent; High Contrast keeps the system look."""
    toast = make(scheme=Scheme.DARK)
    qtbot.addWidget(toast)
    names = [b.objectName() for b in toast.buttons]
    assert names[0] == "primary"
    assert all(n != "primary" for n in names[1:])
    assert toast.badge.width() == BADGE_PX
    for scheme in (Scheme.DARK, Scheme.LIGHT):  # a light accent under white text is darkened
        for base in ("#4CC2FF", "#0078D4", "#FFB900"):
            theme = Theme.build(scheme, accent=QColor(base))
            t = ToastWidget(SUCCESS, theme, Motion(False))
            qtbot.addWidget(t)
            assert contrast(t.primary_fill, theme.palette.text_on_accent) >= 4.5, (scheme, base)
    hc = make(scheme=Scheme.HIGH_CONTRAST)
    qtbot.addWidget(hc)
    assert all(b.objectName() != "primary" for b in hc.buttons)


def test_the_bar_shows_for_a_batch_with_or_without_motion(qtbot: QtBot) -> None:
    batch = make(working_toast(4, "WebP", done=1), motion=True)
    qtbot.addWidget(batch)
    batch.appear()
    batch.settle()
    assert batch.bar.isVisible()
    assert batch.bar.progress == (1, 4)
    batch.update_model(working_toast(4, "WebP", done=3))
    assert batch.bar.progress == (3, 4)
    assert batch.model.body == "3 / 4"
    quiet = make(working_toast(4, "WebP", done=1), motion=False)
    qtbot.addWidget(quiet)
    quiet.appear()
    assert quiet.bar.isVisible()  # RD-43 (S8-6): the bar steps; it doesn't animate
    assert quiet.bar.progress == (1, 4)
    assert quiet.model.body == "1 / 4"  # the text stays beside the bar
    single = make(working_toast(1, "WebP", name="a.png"), motion=True)
    qtbot.addWidget(single)
    single.appear()
    assert not single.bar.isVisible()
    assert single.model.progress is None
    assert single.buttons == []


@pytest.mark.usefixtures("rtl")
def test_rtl_mirrors_the_layout(qtbot: QtBot) -> None:
    toast = make(ToastModel(ToastKind.SUCCESS, "t", "b.jpg", 60_000, ACTIONS, Progress(1, 2)))
    qtbot.addWidget(toast)
    toast.appear()
    assert toast.close_button.geometry().left() < toast.width() // 2  # ✕ on the left
    # A Latin file name sits at the layout's leading edge too, not at its own script's
    assert toast._body.alignment() & Qt.AlignmentFlag.AlignRight
    assert toast._body.alignment() & Qt.AlignmentFlag.AlignAbsolute
    assert toast._body.contentsMargins().left() == 0
    assert toast._body.contentsMargins().right() > 0  # the indent under the title, mirrored
    assert toast.buttons[0].geometry().right() > toast.buttons[1].geometry().right()
    assert toast.badge.geometry().left() > toast.width() // 2  # the badge leads, on the right


def test_motion_off_appears_settled_and_dismisses_at_once(qtbot: QtBot) -> None:
    toast = make(motion=False)
    qtbot.addWidget(toast)
    toast.place(QPoint(100, 200))
    toast.appear()
    assert toast.isVisible()
    assert toast.pos() == QPoint(100, 200)
    assert toast.windowOpacity() == 1.0
    assert toast.settled
    with qtbot.waitSignal(toast.dismissed, timeout=1000):
        toast.dismiss()
    assert not toast.isVisible()


def test_motion_on_rises_fades_in_and_fades_out(qtbot: QtBot) -> None:
    toast = make(motion=True)
    qtbot.addWidget(toast)
    toast.place(QPoint(100, 200))
    toast.appear()
    assert toast.isVisible()
    assert toast.pos() == QPoint(100, 200 + RISE_PX)  # the first frame: 12 px lower, invisible
    assert toast.windowOpacity() == 0.0
    assert not toast.settled
    toast.settle()
    assert toast.pos() == QPoint(100, 200)
    assert toast.windowOpacity() == 1.0
    toast.dismiss()
    assert toast.isVisible()  # fading
    toast.settle()
    assert not toast.isVisible()  # hide() at the end of the fade
    assert toast.windowOpacity() == 0.0


def test_a_relayout_during_the_rise_wins(qtbot: QtBot) -> None:
    """The manager owns the position: a toast placed again mid-rise glides to the new spot
    (RD-48) and lands exactly there."""
    toast = make(motion=True)
    qtbot.addWidget(toast)
    toast.place(QPoint(100, 200))
    toast.appear()
    toast.place(QPoint(100, 120))  # another toast arrived below
    assert toast.target == QPoint(100, 120)
    assert toast.pos().x() == 100
    assert 120 <= toast.pos().y() <= 200 + RISE_PX  # on its way, not jumped
    assert not toast.settled
    toast.settle()
    assert toast.pos() == QPoint(100, 120)


def test_with_motion_off_a_move_is_instant(qtbot: QtBot) -> None:
    toast = make(motion=False)
    qtbot.addWidget(toast)
    toast.place(QPoint(100, 200))
    toast.appear()
    toast.place(QPoint(100, 120))
    assert toast.pos() == QPoint(100, 120)
    assert toast.settled


def test_the_bar_slides_to_each_count_with_motion_and_steps_without(qtbot: QtBot) -> None:
    from morphwheel.ui.toasts.model import working_toast

    for motion in (True, False):
        toast = make(working_toast(12, "WebP", 2), motion=motion)
        qtbot.addWidget(toast)
        toast.place(QPoint(0, 0))
        toast.appear()
        assert toast.bar.shown_fraction == pytest.approx(2 / 12)  # the first count: no slide
        toast.update_model(working_toast(12, "WebP", 6))
        assert toast.bar.progress == (6, 12)
        if motion:
            assert toast.bar.shown_fraction < 6 / 12  # sliding there
            toast.settle()
        assert toast.bar.shown_fraction == pytest.approx(6 / 12)


def test_the_fade_survives_garbage_collection(qtbot: QtBot) -> None:
    """A fade that is collected halfway would leave a ghost toast; the animations are owned."""
    toast = make(motion=True)
    qtbot.addWidget(toast)
    toast.appear()
    toast.settle()
    toast.dismiss()
    gc.collect()
    qtbot.waitUntil(lambda: not toast.isVisible(), timeout=3000)
    assert toast.windowOpacity() == 0.0


def test_drop_hides_at_once_without_a_signal(qtbot: QtBot) -> None:
    toast = make(motion=True)
    qtbot.addWidget(toast)
    toast.appear()
    signalled: list[object] = []
    toast.dismissed.connect(signalled.append)
    toast.drop()
    assert not toast.isVisible()
    assert toast.settled
    qtbot.wait(50)
    assert signalled == []
    assert not toast.counting_down


def test_every_label_is_plain_text(qtbot: QtBot) -> None:
    markup = "<b>bold</b>"
    toast = make(ToastModel(ToastKind.ERROR, markup, markup, 60_000))
    qtbot.addWidget(toast)
    toast.appear()
    assert toast._title.textFormat() == Qt.TextFormat.PlainText
    assert toast._body.textFormat() == Qt.TextFormat.PlainText
    assert toast._title.text() == markup
    assert QColor(toast.theme.palette.text).isValid()


def test_an_offer_is_not_drawn_as_a_success() -> None:
    """The HEIC offer used the INFO kind, whose glyph is the ✓ of "Already compact" (seen
    2026-11-29): an offer to install something read as "done"."""
    from morphwheel.ui.toasts.model import heic_offer_toast

    theme = Theme.build(Scheme.LIGHT, accent=QColor("#0078D4"))
    offer = ToastWidget(heic_offer_toast(9_400_000), theme, Motion(False))
    assert offer.badge.glyph == "◎"
    assert offer.model.duration_ms > 0  # the kind changes the look only: the offer still times out


# --------------------------------------------------------------------------- glass (RD-52)
def _glass(granted: bool, asked: list[tuple[str, bool]]) -> Glass:
    def apply(hwnd: int, kind: str, dark: bool) -> bool:
        asked.append((kind, dark))
        return granted

    return Glass(available=lambda: True, apply=apply)


@pytest.mark.parametrize("granted", [True, False])
def test_a_toast_is_acrylic_under_a_tint_or_solid_when_refused(qtbot: QtBot, granted: bool) -> None:
    asked: list[tuple[str, bool]] = []
    theme = Theme.build(Scheme.DARK)
    toast = ToastWidget(SUCCESS, theme, Motion(False), _glass(granted, asked))
    qtbot.addWidget(toast)
    assert asked == [("acrylic", True)]
    assert toast.glass is granted
    toast.appear()
    inside = render(toast).pixelColor(toast.width() // 2, 4)
    if granted:
        assert 120 < inside.alpha() < 200  # a tint: the blur shows through
    else:
        assert inside.alpha() == 255  # solid, as without glass


def test_high_contrast_never_asks_for_glass(qtbot: QtBot) -> None:
    asked: list[tuple[str, bool]] = []
    toast = ToastWidget(
        SUCCESS, Theme.build(Scheme.HIGH_CONTRAST), Motion(False), _glass(True, asked)
    )
    qtbot.addWidget(toast)
    assert asked == []
    assert not toast.glass


def test_a_toast_jumps_to_another_screen_and_keeps_gliding_to_the_same_spot(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: no diagonal sweep across monitors; a repeated placement doesn't restart."""
    from morphwheel.ui.toasts import widget as toast_widget

    toast = make(motion=True)
    qtbot.addWidget(toast)
    toast.place(QPoint(100, 200))
    toast.appear()
    toast.settle()
    toast.place(QPoint(100, 120))
    toast._glide.setCurrentTime(100)
    toast.place(QPoint(100, 120))  # the same spot again: still on its way, not from rest
    assert toast._glide.currentTime() == 100
    toast.settle()
    screens = iter([object(), object()])  # the start and the target on different screens
    monkeypatch.setattr(toast_widget.QGuiApplication, "screenAt", lambda point: next(screens))
    toast.place(QPoint(2100, 120))
    assert toast.pos() == QPoint(2100, 120)  # jumped
    assert toast.settled
