"""The settings window (phase-3 §6.2): a normal window bound to the ``SettingsStore``.

Rules:

- **Windows-settings style: no OK, no Cancel.** Every control shows the store's current value and
  writes a change at once through ``SettingsStore.update``; the store saves (RD-15) and tells
  every owner, this window included, through ``changed``.
- **One write per gesture, never one per step.** A slider commits through a short debounce timer
  that a release flushes, so key auto-repeat, the mouse wheel and a drag each cost one save. A
  spin box commits when editing finishes. Hiding the window flushes what is pending.
- **A refresh never fights an edit.** ``changed`` from elsewhere (the tray's Pause, a plugin
  toggle) refreshes every control except the one being edited: a slider that is held or still
  pending, a spin box that has the focus.
- **The Plugins page (S6, RD-27) shows the registry the app pushes** (``set_plugins``), as the
  HEIC row shows the engine state: the page never reads the plugins folder. A row's check box
  is the switch: unchecking writes ``plugins.enabled`` at once; checking never writes, it asks
  (``plugin_enable_requested``) and the app's trust prompt decides (§6.5). A drag, or Move up
  and Move down, writes ``plugins.order`` whole. Both writes derive from the store's value and
  the rows' ids, never from the check boxes. The push diffs the rows: the same ids keep their
  items (so a drop's own write never rebuilds the list under Qt's drop handler), a new id
  sequence rebuilds. Broken folders sit in a second, non-draggable list with a translated
  headline over the raw reason (RD-25).
- **A failed save is said once and cleared by the next success.** ``save_failed`` is kept until
  the ``changed`` that follows it draws the bar; a later successful save (the whole value is
  written each time) draws the load problems instead, or nothing.
- **The controls' user-only signals** (``activated``, ``buttonClicked``, ``clicked``,
  ``editingFinished``) drive the commits, so a refresh with ``setChecked``/``setCurrentIndex``
  never writes. A slider row refreshes under a ``QSignalBlocker`` and sets its label itself.
- **Bound methods only** as slots (see ``toasts/manager.py``): no lambda captures ``self``.
- A plain top-level ``QWidget`` (``Qt.WindowType.Window``), not a ``QDialog``: no default button
  that Enter in a spin box would click, no ``done`` loop. Esc and the close button hide it; the
  app lives in the tray. One window, reused: ``open_and_raise`` brings it back.
- This package imports no Win32 (P2): the app opens the window and passes the version and the
  repository link in. Every string goes through ``translate("Settings", …)``; the layout mirrors
  under RTL (D3a); no stylesheet, so High Contrast and the native style are Qt's.
- **The look is Windows 11's Settings (RD-44, S8-1):** a heading per page, rounded cards of rows
  (a setting's name and a one-line description, its control on the trailing side), section
  headings, Fluent icons in the sidebar (``ui/symbols.py``) and the app icon on About. The cards
  and the quieter description text are painted from the palette and follow a Light/Dark switch;
  under High Contrast the cards take the system colours with a 2 px outline and the text is full
  strength. Each page scrolls when the window is shorter than it.
- **Glass (RD-52):** where Windows draws it (``Glass.available``), the window is Mica: it
  paints no background of its own (the sidebar and the pages are see-through) and its cards take
  Windows 11's card fill over the Mica (``GLASS_CARD``). If Windows refuses, it paints the
  window colour itself, exactly as without glass. A Light/Dark switch re-tells Windows the
  scheme. Never under High Contrast.
- **Appearance (RD-48):** *Theme* and *Animations* (each *Follow Windows* first, the default)
  write like any other control; the app applies them, so this window turns Light or Dark
  with the rest at once.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Literal

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QModelIndex,
    QRectF,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QGuiApplication,
    QHideEvent,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from morphwheel.core.catalog import MORE_ARC_MAX, Engine
from morphwheel.core.formats import FormatId
from morphwheel.i18n import QT_TRANSLATE_NOOP, translate
from morphwheel.plugins.discovery import BrokenKind, BrokenPlugin
from morphwheel.plugins.registry import PluginEntry, Registry
from morphwheel.settings.model import (
    ANIMATIONS,
    LONGEST_SIDE_RANGE,
    PAGE_DPI_RANGE,
    QUALITY_RANGE,
    THEMES,
    WHEEL_SIZES,
    AnimationsChoice,
    Settings,
    ThemeChoice,
    WheelSize,
)
from morphwheel.settings.store import SettingsStore
from morphwheel.ui.controls import Segmented, SizePreview, Toggle
from morphwheel.ui.dialogs import bring_to_front
from morphwheel.ui.icon import render_app_icon
from morphwheel.ui.motion import PAGE, easing
from morphwheel.ui.symbols import SYMBOL_PX, Symbol, symbol_icon
from morphwheel.ui.theme import NO_GLASS, Glass, Scheme, luminance, readable_fill

log = logging.getLogger("morphwheel.ui.settings")

COMMIT_DELAY_MS = 300  # a slider's debounce: key repeat and the wheel become one save
PAGES = ("general", "conversion", "plugins", "about")
PLUGIN_ID_ROLE = Qt.ItemDataRole.UserRole
MAX_INPUTS_SHOWN = 3  # a row says "JPG, PNG, WebP… → TIFF", not the whole list
BROKEN_LIST_HEIGHT = 120  # a few two-line rows; the rest scroll
MIN_WIDTH = 760
MIN_HEIGHT = 440  # fits a 1366 by 768 screen at 150 % (the pages scroll)
# The look (RD-44): Windows 11's Settings, from the palette (no stylesheet).
SIDEBAR_WIDTH = 200
PAGE_MARGIN = 24
CARD_PADDING = 14
RADIUS = 6.0
OUTLINE_ALPHA = 0.09  # a card's outline and its rules: the text colour, faint
SECONDARY_ALPHA = 0.62  # a description: Windows 11's secondary text (#9E000000 on light)
HEADING_SCALE = 1.8
CONTROL_MIN_WIDTH = 180
WIDE_TITLE_WIDTH = 140  # a slider row's name column, so the sliders line up
ABOUT_ICON_PX = 56
PAGE_RISE_PX = 16  # a page's entrance (RD-48)
GLASS_CARD = {True: QColor(255, 255, 255, 13), False: QColor(255, 255, 255, 179)}  # dark/light
GLASS_PROPERTY = "morphwheel_glass"  # on the window: its cards read it
PAGE_SYMBOLS = (Symbol.GENERAL, Symbol.CONVERSION, Symbol.PLUGINS, Symbol.ABOUT)  # as ``PAGES``


class _SliderRow(QWidget):
    """A horizontal slider with its value beside it. ``committed`` fires once per gesture."""

    committed = Signal(int)

    def __init__(self, field: str, low: int, high: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.field = field  # the dataclass field this row writes (``Quality`` or ``Compress``)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(low, high)
        self.value_label = QLabel(str(low))
        self.value_label.setMinimumWidth(self.value_label.fontMetrics().horizontalAdvance("000"))
        self.value_label.setAlignment(
            Qt.AlignmentFlag.AlignTrailing | Qt.AlignmentFlag.AlignVCenter
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.slider, 1)
        row.addWidget(self.value_label, 0)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(COMMIT_DELAY_MS)
        self._timer.timeout.connect(self._commit)
        self.slider.valueChanged.connect(self._on_value)
        self.slider.sliderReleased.connect(self._on_released)

    @property
    def value(self) -> int:
        return self.slider.value()

    @property
    def pending(self) -> bool:
        """A commit is on its way (the debounce runs or the handle is held)."""
        return self._timer.isActive() or self.slider.isSliderDown()

    def set_value(self, value: int) -> None:
        """A refresh from the store; skipped while the user is on this slider."""
        if self.pending:
            return
        with QSignalBlocker(self.slider):  # no valueChanged: no debounce, no label
            self.slider.setValue(value)
        self.value_label.setText(str(value))

    def flush(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self._commit()

    def _on_value(self, value: int) -> None:
        self.value_label.setText(str(value))
        self._timer.start()  # restarted on every step: one save per gesture

    def _on_released(self) -> None:
        self._timer.stop()
        self._commit()

    def _commit(self) -> None:
        self.committed.emit(self.slider.value())


HeicState = Literal["missing", "installing", "installed"]


# --------------------------------------------------------------------------- the look (RD-44)
def _high_contrast() -> bool:
    """Windows' High Contrast, as Qt reports it. Both wrappers are held for the call: PySide
    frees the accessibility hints with a dropped style-hints wrapper."""
    style_hints = QGuiApplication.styleHints()
    accessibility = style_hints.accessibility()
    return accessibility.contrastPreference() == Qt.ContrastPreference.HighContrast


class _Card(QFrame):
    """A rounded group of rows, as in Windows 11's Settings. Painted from the palette, never a
    stylesheet: the card is the palette's ``Base`` on the window's ``Window`` with a faint
    outline; under High Contrast it is the system's window colour with a solid 2 px outline."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(CARD_PADDING, CARD_PADDING, CARD_PADDING, CARD_PADDING)
        self._column.setSpacing(CARD_PADDING)
        self._rows = 0

    def add_row(self, row: QWidget) -> None:
        """A setting, with a separating rule above every row but the first."""
        if self._rows:
            self._column.addWidget(_Rule())
        self._column.addWidget(row)
        self._rows += 1

    def add_widget(self, widget: QWidget, stretch: int = 0) -> None:
        self._column.addWidget(widget, stretch)

    def add_layout(self, layout: QLayout) -> None:
        self._column.addLayout(layout)

    def paintEvent(self, event: QPaintEvent) -> None:
        palette = self.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if _high_contrast():
            fill = palette.color(QPalette.ColorRole.Window)
            pen = QPen(palette.color(QPalette.ColorRole.WindowText), 2)
        else:
            fill = palette.color(QPalette.ColorRole.Base)
            if self.window().property(GLASS_PROPERTY):  # Windows 11's card fill over Mica
                window = self.window().palette().color(QPalette.ColorRole.Window)
                fill = GLASS_CARD[luminance(window) < 0.5]
            line = QColor(palette.color(QPalette.ColorRole.WindowText))
            line.setAlphaF(OUTLINE_ALPHA)
            pen = QPen(line, 1)
        half = pen.widthF() / 2
        p.setPen(pen)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half), RADIUS, RADIUS)
        p.end()


class _Rule(QFrame):
    """The thin line between a card's rows."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(1)

    def paintEvent(self, event: QPaintEvent) -> None:
        line = QColor(self.palette().color(QPalette.ColorRole.WindowText))
        line.setAlphaF(1.0 if _high_contrast() else OUTLINE_ALPHA)
        p = QPainter(self)
        p.fillRect(self.rect(), line)
        p.end()


class _SettingRow(QWidget):
    """A setting's name and a one-line description on the leading side, its control on the
    trailing side (``wide``: the control takes the rest of the row, for a slider)."""

    def __init__(
        self,
        title: str,
        description: str,
        control: QWidget,
        *,
        wide: bool = False,
        plain_description: bool = False,
    ) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(24)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.title = QLabel(title)
        names.addWidget(self.title)
        self.description = _secondary(description)
        if plain_description:  # a path: plain text, selectable, read left to right
            self.description.setTextFormat(Qt.TextFormat.PlainText)
            self.description.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            self.description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.description.setVisible(bool(description))
        names.addWidget(self.description)
        if not control.accessibleName():  # a switch or a picker is named by its row
            control.setAccessibleName(title)
        if wide:
            row.addLayout(names, 0)
            row.addWidget(control, 1)
            self.title.setMinimumWidth(WIDE_TITLE_WIDTH)
        else:
            row.addLayout(names, 1)
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)


class _Quiet(QLabel):
    """Text a step quieter than a setting's name (Windows 11's secondary text, about 62 % of the
    text colour: readable, unlike the palette's 50 % placeholder). No stylesheet: the colour is
    taken from the application's palette again by ``tint``, which the window calls on its own
    palette change (a label with a palette of its own is sent none), so it follows Light and Dark;
    under High Contrast it is the full text colour."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setWordWrap(True)
        self._tinting = False
        self.tint()

    def tint(self) -> None:
        if self._tinting:  # setPalette raises a PaletteChange of its own
            return
        self._tinting = True
        try:
            color = QColor(QGuiApplication.palette().color(QPalette.ColorRole.WindowText))
            if not _high_contrast():
                color.setAlphaF(SECONDARY_ALPHA)
            palette = QPalette(self.palette())
            palette.setColor(QPalette.ColorRole.WindowText, color)
            self.setPalette(palette)
        finally:
            self._tinting = False


def _secondary(text: str) -> QLabel:
    return _Quiet(text)


def _section(text: str) -> QLabel:
    """A heading over a group of cards."""
    label = QLabel(text)
    font = label.font()
    font.setWeight(QFont.Weight.DemiBold)
    label.setFont(font)
    label.setContentsMargins(2, 8, 0, 0)
    return label


def _page_column(page: QWidget) -> QVBoxLayout:
    column = QVBoxLayout(page)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(8)
    return column


def _titled(title: str, content: QWidget) -> QWidget:
    """A page: its heading over its content."""
    page = QWidget()
    column = QVBoxLayout(page)
    column.setContentsMargins(PAGE_MARGIN, PAGE_MARGIN // 2, PAGE_MARGIN, PAGE_MARGIN)
    column.setSpacing(12)
    heading = QLabel(title)
    font = heading.font()
    font.setPointSizeF(font.pointSizeF() * HEADING_SCALE)
    font.setWeight(QFont.Weight.DemiBold)
    heading.setFont(font)
    column.addWidget(heading)
    column.addWidget(content, 1)
    return page


class _PageArea(QScrollArea):
    """A page's scroll area. A scroll area fills itself with the window colour as it handles its
    paint event (``event``, not ``paintEvent``; whatever ``autoFillBackground`` says: measured
    2026-11-29), so over Mica its own paint is skipped; the viewport and the page paint as ever."""

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint and self.window().property(GLASS_PROPERTY):
            return True
        return super().event(event)


def _scrolled(page: QWidget) -> QScrollArea:
    """A page scrolls when the window is shorter than it; the window's colour shows through."""
    area = _PageArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(page)
    area.viewport().setBackgroundRole(QPalette.ColorRole.Window)
    page.setBackgroundRole(QPalette.ColorRole.Window)
    return area


class SettingsWindow(QWidget):
    heic_install_requested = Signal()  # the app asks for consent, then downloads (A6)
    heic_remove_requested = Signal()
    plugin_enable_requested = Signal(str)  # the plugin id; the app shows the trust prompt (§6.5)
    plugins_folder_requested = Signal()
    rescan_requested = Signal()
    check_updates_requested = Signal()  # About's button (RD-43): the app checks now
    update_requested = Signal()  # About's "Update now", shown while a newer version waits
    log_folder_requested = Signal()  # About's "Open folder" for the logs (RD-59)
    help_requested = Signal()  # About's "How to use" (RD-57): the app shows the window

    def __init__(
        self,
        store: SettingsStore,
        *,
        version: str,
        repository_url: str,
        motion_enabled: Callable[[], bool] = lambda: False,
        glass: Glass = NO_GLASS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self._glass = glass
        # Translucent before the native window exists, so Mica can show; painted solid by
        # ``paintEvent`` unless Windows takes the glass (RD-52).
        self._translucent = glass.available() and not _high_contrast()
        if self._translucent:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.glass_on = False
        self._store = store
        self._motion_enabled = motion_enabled  # the app's switch (RD-48), read at each change
        self._entrance: QVariantAnimation | None = None
        self._pending_error: str | None = None
        self._heic_state: HeicState = "missing"
        self.setWindowTitle(translate("Settings", "Morphwheel Settings"))
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)

        self.sidebar = QListWidget()
        self.sidebar.setFixedWidth(SIDEBAR_WIDTH)
        self.sidebar.setIconSize(QSize(SYMBOL_PX, SYMBOL_PX))
        self.sidebar.setSpacing(2)
        self.sidebar.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar.viewport().setBackgroundRole(QPalette.ColorRole.Window)  # on the window
        self.pages = QStackedWidget()
        pages = (  # one table: the sidebar, the stack and ``PAGES`` stay in step
            ("general", translate("Settings", "General"), self._build_general()),
            ("conversion", translate("Settings", "Conversion"), self._build_conversion()),
            ("plugins", translate("Settings", "Plugins"), self._build_plugins()),
            ("about", translate("Settings", "About"), self._build_about(version, repository_url)),
        )
        assert tuple(name for name, _, _ in pages) == PAGES
        for _, label, content in pages:
            self.sidebar.addItem(label)
            self.pages.addWidget(_scrolled(_titled(label, content)))
        self._paint_symbols()
        self.sidebar.currentRowChanged.connect(self._show_page)
        self.sidebar.setCurrentRow(0)

        self.info_bar = QLabel()
        self.info_bar.setWordWrap(True)
        self.info_bar.setTextFormat(Qt.TextFormat.PlainText)  # file paths are never markup
        self.info_bar.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info_bar.setContentsMargins(PAGE_MARGIN, PAGE_MARGIN // 2, PAGE_MARGIN, 0)
        self.info_bar.hide()

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addWidget(self.info_bar)
        right.addWidget(self.pages, 1)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 8, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.sidebar)
        outer.addLayout(right, 1)

        store.changed.connect(self._on_changed)
        store.save_failed.connect(self._on_save_failed)
        self._load(store.settings)
        self._draw_bar()
        if self._translucent:
            self._take_glass()

    # ----------------------------------------------------------------- glass (RD-52)
    def _dark(self) -> bool:
        return luminance(self.palette().color(QPalette.ColorRole.Window)) < 0.5

    def _take_glass(self) -> None:
        self.glass_on = self._glass.apply(int(self.winId()), "mica", self._dark())
        self.setProperty(GLASS_PROPERTY, self.glass_on)
        if not self.glass_on:
            return
        for widget in self._see_through():
            widget.setAutoFillBackground(False)  # the Mica shows through

    def _see_through(self) -> list[QWidget]:
        """The viewports that fill by default (the sidebar's and the pages'), which glass
        clears. The pages and their scroll areas don't fill on their own."""
        out: list[QWidget | None] = [self.sidebar.viewport()]
        for i in range(self.pages.count()):
            area = self.pages.widget(i)
            if isinstance(area, QScrollArea):
                out.append(area.viewport())
        return [w for w in out if w is not None]

    def _drop_glass(self) -> None:
        """High Contrast came on while the window was open: no Mica, the system colours, solid
        (the window stays translucent, so ``paintEvent`` paints the Window colour itself)."""
        self._glass.clear(int(self.winId()))
        self.glass_on = False
        self.setProperty(GLASS_PROPERTY, False)
        for widget in self._see_through():
            widget.setAutoFillBackground(True)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Only a translucent window paints here: solid when Windows didn't take the glass."""
        if self._translucent and not self.glass_on:
            p = QPainter(self)
            p.fillRect(self.rect(), self.palette().color(QPalette.ColorRole.Window))
            p.end()

    # ----------------------------------------------------------------- pages
    def _build_general(self) -> QWidget:
        page = QWidget()
        column = _page_column(page)
        card = _Card()
        sizes = QWidget()
        sizes_row = QHBoxLayout(sizes)
        sizes_row.setContentsMargins(0, 0, 0, 0)
        sizes_row.setSpacing(16)
        labels = {
            "S": translate("Settings", "Small"),
            "M": translate("Settings", "Medium"),
            "L": translate("Settings", "Large"),
        }
        self.size_preview = SizePreview()  # RD-48: the wheel itself, at the size chosen
        self.size_picker = Segmented([labels[s] for s in WHEEL_SIZES], self._motion_enabled)
        self.wheel_size = self.size_picker.group
        self.size_picker.setAccessibleName(translate("Settings", "Wheel size"))
        sizes_row.addWidget(self.size_preview, 0, Qt.AlignmentFlag.AlignVCenter)
        sizes_row.addWidget(self.size_picker, 0, Qt.AlignmentFlag.AlignVCenter)
        self.wheel_size.buttonClicked.connect(self._on_wheel_size)  # one emission, user only
        card.add_row(
            _SettingRow(
                translate("Settings", "Wheel size"),
                translate("Settings", "How big the wheel opens around the pointer."),
                sizes,
            )
        )

        on, off = translate("Settings", "On"), translate("Settings", "Off")
        self.start_with_windows = Toggle(on, off, self._motion_enabled)
        self.start_with_windows.clicked.connect(self._on_start_with_windows)
        card.add_row(
            _SettingRow(
                translate("Settings", "Start with Windows"),
                translate("Settings", "Morphwheel waits in the tray, ready for a drag."),
                self.start_with_windows,
            )
        )
        self.check_for_updates = Toggle(on, off, self._motion_enabled)
        self.check_for_updates.clicked.connect(self._on_check_for_updates)
        card.add_row(
            _SettingRow(
                translate("Settings", "Updates"),
                translate(
                    "Settings",
                    "Once a day, Morphwheel asks GitHub whether a newer version is out. It "
                    "sends nothing about you or your files.",
                ),
                self.check_for_updates,
            )
        )
        column.addWidget(card)

        tip = _secondary(
            translate(
                "Settings",
                "Tip: press Shift after you start dragging. Pressing Shift before "
                "clicking selects a range of files in File Explorer.",
            )
        )
        column.addWidget(tip)

        column.addWidget(_section(translate("Settings", "Appearance")))
        appearance = _Card()
        follow = translate("Settings", "Follow Windows")
        theme_labels: dict[ThemeChoice, str] = {
            "system": follow,
            "light": translate("Settings", "Light"),
            "dark": translate("Settings", "Dark"),
        }
        self.theme = QComboBox()
        self.theme.addItems([theme_labels[t] for t in THEMES])  # before connect
        self.theme.activated.connect(self._on_theme)  # user picks only
        self.theme.setMinimumWidth(CONTROL_MIN_WIDTH)
        appearance.add_row(
            _SettingRow(
                translate("Settings", "Theme"),
                translate("Settings", "For the wheel, notifications and this window."),
                self.theme,
            )
        )
        animation_labels: dict[AnimationsChoice, str] = {
            "system": follow,
            "on": translate("Settings", "On"),
            "off": translate("Settings", "Off"),
        }
        self.animations = QComboBox()
        self.animations.addItems([animation_labels[a] for a in ANIMATIONS])
        self.animations.activated.connect(self._on_animations)
        self.animations.setMinimumWidth(CONTROL_MIN_WIDTH)
        appearance.add_row(
            _SettingRow(
                translate("Settings", "Animations"),
                translate(
                    "Settings",
                    "Follow Windows uses your Windows setting, which is off over Remote Desktop. "
                    "On always shows them.",
                ),
                self.animations,
            )
        )
        column.addWidget(appearance)
        column.addStretch(1)
        return page

    def _build_conversion(self) -> QWidget:
        page = QWidget()
        column = _page_column(page)
        low, high = QUALITY_RANGE
        self.output_note = _secondary(
            translate(
                "Settings",
                "New files are saved next to the original, with the same name and the new "
                "format's ending. Nothing is replaced: if the name is taken, a number is added.",
            )
        )
        column.addWidget(self.output_note)
        column.addWidget(_section(translate("Settings", "Quality")))
        quality = _Card()
        rows = {}
        for field, label in (
            ("jpeg", translate("Settings", "JPG quality")),
            ("webp", translate("Settings", "WebP quality")),
            ("avif", translate("Settings", "AVIF quality")),
        ):
            rows[field] = _SliderRow(field, low, high)
            rows[field].slider.setAccessibleName(label)
            rows[field].committed.connect(self._on_quality)
            quality.add_row(_SettingRow(label, "", rows[field], wide=True))
        self.jpeg_quality, self.webp_quality, self.avif_quality = rows.values()
        column.addWidget(quality)
        column.addWidget(
            _secondary(translate("Settings", "Higher keeps more detail and makes larger files."))
        )

        column.addWidget(_section(translate("Settings", "Compress")))
        self.compress_note = _secondary(
            translate(
                "Settings",
                "Compress makes a smaller copy in the same format, named "
                '"name (compressed)". The original stays as it is.',
            )
        )
        column.addWidget(self.compress_note)
        preset = _Card()
        self.longest_side = QSpinBox()
        self.longest_side.setRange(*LONGEST_SIDE_RANGE)
        self.longest_side.setSuffix(translate("Settings", " px"))
        self.longest_side.setMinimumWidth(CONTROL_MIN_WIDTH)
        self.longest_side.editingFinished.connect(self._on_longest_side)
        preset.add_row(
            _SettingRow(
                translate("Settings", "Longest side"),
                translate("Settings", "Larger images are scaled down to fit."),
                self.longest_side,
            )
        )
        self.compress_quality = _SliderRow("quality", low, high)
        self.compress_quality.slider.setAccessibleName(translate("Settings", "Compress quality"))
        self.compress_quality.committed.connect(self._on_compress)
        preset.add_row(
            _SettingRow(translate("Settings", "Quality"), "", self.compress_quality, wide=True)
        )
        column.addWidget(preset)

        column.addWidget(_section(translate("Settings", "PDF")))
        pdf = _Card()
        self.page_dpi = QSpinBox()
        self.page_dpi.setRange(*PAGE_DPI_RANGE)
        self.page_dpi.setSingleStep(50)
        self.page_dpi.setSuffix(translate("Settings", " dpi"))
        self.page_dpi.setMinimumWidth(CONTROL_MIN_WIDTH)
        self.page_dpi.setAccessibleName(translate("Settings", "Page resolution"))
        self.page_dpi.editingFinished.connect(self._on_page_dpi)
        pdf.add_row(
            _SettingRow(
                translate("Settings", "Page resolution"),
                translate(
                    "Settings",
                    "For a PDF's pages saved as JPG or PNG. Higher is sharper and larger.",
                ),
                self.page_dpi,
            )
        )
        column.addWidget(pdf)

        column.addWidget(_section(translate("Settings", "Formats")))
        formats = _Card()
        heic = QWidget()  # A6: the opt-in engine; the app does the download and tells the state
        heic_row = QHBoxLayout(heic)
        heic_row.setContentsMargins(0, 0, 0, 0)
        self.heic_status = _secondary("")
        self.heic_button = QPushButton()
        self.heic_button.setAutoDefault(False)
        self.heic_button.clicked.connect(self._on_heic_button)
        heic_row.addWidget(self.heic_status, 0)
        heic_row.addSpacing(12)
        heic_row.addWidget(self.heic_button, 0)
        formats.add_row(
            _SettingRow(
                translate("Settings", "HEIC support"),
                translate(
                    "Settings", "Convert iPhone photos (HEIC and HEIF). A separate download."
                ),
                heic,
            )
        )
        self.office_status = _secondary("")
        formats.add_row(
            _SettingRow(
                translate("Settings", "Word, Excel and PowerPoint"),
                translate(
                    "Settings", "Saved as PDF by your own Microsoft Office, if it's installed."
                ),
                self.office_status,
            )
        )
        column.addWidget(formats)
        column.addStretch(1)
        self.set_heic_state("missing")
        self.set_office(frozenset())
        return page

    def _build_plugins(self) -> QWidget:
        page = QWidget()
        column = _page_column(page)
        card = _Card()
        self.plugin_list = QListWidget()  # one row per third-party plugin, in arc order
        self.plugin_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.plugin_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.plugin_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.plugin_list.itemChanged.connect(self._on_plugin_item_changed)
        self.plugin_list.currentRowChanged.connect(self._update_move_buttons)
        self.plugin_list.model().rowsMoved.connect(self._on_plugin_rows_moved)
        card.add_widget(self.plugin_list, 1)
        self.plugins_empty = QLabel(
            translate(
                "Settings",
                "No plugins installed. Copy a plugin folder into the plugins folder, then click "
                "Refresh list.",
            )
        )
        self.plugins_empty.setWordWrap(True)
        card.add_widget(self.plugins_empty)
        order_row = QHBoxLayout()
        self.move_up = QPushButton(translate("Settings", "Move up"))
        self.move_up.setAutoDefault(False)
        self.move_up.setShortcut(QKeySequence("Alt+Up"))
        self.move_up.clicked.connect(self._on_move_up)
        self.move_down = QPushButton(translate("Settings", "Move down"))
        self.move_down.setAutoDefault(False)
        self.move_down.setShortcut(QKeySequence("Alt+Down"))
        self.move_down.clicked.connect(self._on_move_down)
        self.arc_note = _secondary("")
        order_row.addWidget(self.move_up, 0)
        order_row.addWidget(self.move_down, 0)
        order_row.addWidget(self.arc_note, 1)
        card.add_layout(order_row)
        self.order_hint = _secondary(
            translate(
                "Settings",
                "Plugins appear in the wheel's More menu in this order. Drag a row, or use Move "
                "up and Move down. Select a plugin's check box to turn it on.",
            )
        )
        card.add_widget(self.order_hint)
        self.broken_label = QLabel(translate("Settings", "Folders that aren't usable plugins:"))
        self.broken_list = QListWidget()  # selectable, so a reason can be read and copied
        self.broken_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.broken_list.setWordWrap(True)
        self.broken_list.setMaximumHeight(BROKEN_LIST_HEIGHT)  # the plugin rows keep the room
        card.add_widget(self.broken_label)
        card.add_widget(self.broken_list)
        self.folder_error = QLabel()  # the plugins folder itself can't be used
        self.folder_error.setWordWrap(True)
        self.folder_error.setTextFormat(Qt.TextFormat.PlainText)
        card.add_widget(self.folder_error)
        buttons = QHBoxLayout()
        self.open_plugins_folder = QPushButton(translate("Settings", "Open plugins folder"))
        self.open_plugins_folder.setAutoDefault(False)
        self.open_plugins_folder.clicked.connect(self.plugins_folder_requested)
        self.rescan = QPushButton(translate("Settings", "Refresh list"))
        self.rescan.setAutoDefault(False)
        self.rescan.clicked.connect(self.rescan_requested)
        buttons.addWidget(self.open_plugins_folder, 0)
        buttons.addWidget(self.rescan, 0)
        buttons.addStretch(1)
        card.add_layout(buttons)
        column.addWidget(card, 1)
        warning = _secondary(
            translate(
                "Settings",
                "Plugins are Python code and run with your permissions. Only turn on plugins you "
                "trust.",
            )
        )
        column.addWidget(warning)
        # With rows, the card (and the list inside it) takes the page's spare height. Without
        # (the list hidden), the card shrinks to its rows and this stretch-0 spacer takes the
        # height instead, so nothing spreads apart (seen 2026-11-29). ``_show_plugin_rows`` sets
        # the card's stretch.
        column.addStretch(0)
        self._plugins_card = card
        self._plugins_column = column
        self._show_plugin_rows((), (), None)
        return page

    def _build_about(self, version: str, repository_url: str) -> QWidget:
        page = QWidget()
        column = _page_column(page)
        card = _Card()
        head = QHBoxLayout()
        head.setSpacing(16)
        logo = QLabel()
        icon = render_app_icon(ABOUT_ICON_PX * 3)  # drawn from code: sharp up to 300 %
        icon.setDevicePixelRatio(3.0)
        logo.setPixmap(icon)
        logo.setFixedSize(ABOUT_ICON_PX, ABOUT_ICON_PX)
        head.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(2)
        title = QLabel("Morphwheel")
        font = title.font()
        font.setPointSizeF(font.pointSizeF() * 1.4)
        font.setWeight(QFont.Weight.DemiBold)
        title.setFont(font)
        names.addWidget(title)
        self.version_label = _secondary(translate("Settings", "Version %1").replace("%1", version))
        names.addWidget(self.version_label)
        names.addStretch(1)
        head.addLayout(names, 1)
        card.add_layout(head)
        blurb = QLabel(
            translate(
                "Settings",
                "Drag a file in File Explorer, press Shift, and drop it on a slice. "
                "Free and open source (MIT license).",
            )
        )
        blurb.setWordWrap(True)
        card.add_widget(blurb)
        self._links_html = (
            translate(
                "Settings", '<a href="%1">Project page</a> · <a href="%2">Report a problem</a>'
            )
            .replace("%1", repository_url)
            .replace("%2", repository_url.rstrip("/") + "/issues")
        )
        self.links = QLabel()
        self.links.setTextFormat(Qt.TextFormat.RichText)  # our own text, never a file name
        self._style_links()
        self.links.setOpenExternalLinks(True)
        card.add_widget(self.links)
        column.addWidget(card)

        guide = _Card()
        self.help_button = QPushButton(translate("Settings", "How to use"))
        self.help_button.setAutoDefault(False)
        self.help_button.clicked.connect(self.help_requested)
        guide.add_row(
            _SettingRow(
                translate("Settings", "How to use"),
                translate("Settings", "The gesture in three steps, and what to check."),
                self.help_button,
            )
        )
        column.addWidget(guide)

        column.addWidget(_section(translate("Settings", "Updates")))
        updates = _Card()
        self.check_updates_button = QPushButton(translate("Settings", "Check for updates"))
        self.check_updates_button.setAutoDefault(False)
        self.check_updates_button.clicked.connect(self.check_updates_requested)
        self.update_button = QPushButton(translate("Settings", "Update now"))
        self.update_button.setAutoDefault(False)
        self.update_button.clicked.connect(self.update_requested)
        self.update_button.setVisible(False)
        update_buttons = QWidget()
        update_row = QHBoxLayout(update_buttons)
        update_row.setContentsMargins(0, 0, 0, 0)
        update_row.addWidget(self.update_button, 0)
        update_row.addWidget(self.check_updates_button, 0)
        self._update_row = _SettingRow(
            translate("Settings", "Latest version"),
            translate("Settings", "See whether a newer version is out."),
            update_buttons,
        )
        updates.add_row(self._update_row)
        column.addWidget(updates)

        column.addWidget(_section(translate("Settings", "Your settings")))
        files = _Card()
        self.settings_folder_button = QPushButton(translate("Settings", "Open folder"))
        self.settings_folder_button.setAutoDefault(False)
        self.settings_folder_button.clicked.connect(self._open_settings_folder)
        files.add_row(
            _SettingRow(
                translate("Settings", "Settings file"),
                str(self._store.path),
                self.settings_folder_button,
                plain_description=True,
            )
        )
        self.log_folder_button = QPushButton(translate("Settings", "Open folder"))
        self.log_folder_button.setAutoDefault(False)
        self.log_folder_button.clicked.connect(self.log_folder_requested)
        files.add_row(
            _SettingRow(
                translate("Settings", "Logs"),
                translate("Settings", "Attach the newest one when you report a problem."),
                self.log_folder_button,
            )
        )
        column.addWidget(files)
        column.addStretch(1)
        return page

    def set_update_available(self, available: bool) -> None:
        """About's "Update now", while a newer version waits (the app says; audit T6)."""
        self.update_button.setVisible(available)

    def _open_settings_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._store.path.parent)))

    def set_update_status(self, text: str, *, busy: bool = False) -> None:
        """About's line under *Check for updates*: what the last check found (the app says)."""
        self._update_row.description.setText(text)
        self._update_row.description.setVisible(bool(text))
        self.check_updates_button.setEnabled(not busy)

    def _paint_symbols(self) -> None:
        """The sidebar's icons in the window's text colour, again after a palette change."""
        color = self.palette().color(QPalette.ColorRole.WindowText)
        for row, symbol in enumerate(PAGE_SYMBOLS):
            item = self.sidebar.item(row)
            if item is not None:
                item.setIcon(symbol_icon(symbol, color))
        self.check_updates_button.setIcon(symbol_icon(Symbol.UPDATE, color))

    def changeEvent(self, event: QEvent) -> None:
        if event.type() == QEvent.Type.PaletteChange:  # Light and Dark, High Contrast
            self._paint_symbols()  # the icons follow the text…
            for quiet in self.findChildren(_Quiet):
                quiet.tint()  # …and so do the descriptions, which hold a palette of their own
            if hasattr(self, "links"):
                self._style_links()
            if getattr(self, "glass_on", False):
                if _high_contrast():
                    self._drop_glass()  # never glass under High Contrast (RD-52)
                else:
                    self._glass.set_dark(int(self.winId()), self._dark())  # the Mica's scheme
        super().changeEvent(event)

    def _style_links(self) -> None:
        """Windows 11's hyperlinks: the accent, no underline, readable on the card (RD-48); the
        system's link colour, underlined, under High Contrast."""
        palette = QGuiApplication.palette()
        if _high_contrast():
            style = f"color: {palette.color(QPalette.ColorRole.Link).name()};"
        else:
            card = palette.color(QPalette.ColorRole.Base)
            accent = readable_fill(palette.color(QPalette.ColorRole.Accent), card, Scheme.LIGHT)
            style = f"color: {accent.name()}; text-decoration: none;"
        self.links.setText(self._links_html.replace("<a ", f'<a style="{style}" '))

    # ----------------------------------------------------------------- navigation
    @property
    def page(self) -> str:
        return PAGES[self.pages.currentIndex()]

    def select_page(self, name: str) -> None:
        self.sidebar.setCurrentRow(PAGES.index(name))

    def _show_page(self, index: int) -> None:
        """Switch pages; with motion, the new one fades in rising 16 px (Windows 11's page
        entrance, ``motion.PAGE``). The effect is removed at the end, so the page paints as
        it always does; a switch mid-entrance finishes the old one first."""
        self._end_entrance()
        self.pages.setCurrentIndex(index)
        page = self.pages.currentWidget()
        if page is None or not self._motion_enabled() or not self.isVisible():
            return
        effect = QGraphicsOpacityEffect(page)
        effect.setOpacity(0.0)
        page.setGraphicsEffect(effect)
        curve, ms = easing(PAGE)
        entrance = QVariantAnimation(self)
        entrance.setStartValue(0.0)
        entrance.setEndValue(1.0)
        entrance.setEasingCurve(curve)
        entrance.setDuration(ms)
        entrance.valueChanged.connect(self._on_entrance)
        entrance.finished.connect(self._end_entrance)
        self._entrance = entrance
        self._on_entrance(0.0)
        entrance.start()

    @property
    def entering(self) -> bool:
        return self._entrance is not None

    def _on_entrance(self, value: object) -> None:
        page = self.pages.currentWidget()
        if page is None or not isinstance(value, (int, float)):
            return
        effect = page.graphicsEffect()
        if isinstance(effect, QGraphicsOpacityEffect):
            effect.setOpacity(min(1.0, max(0.0, float(value))))
        page.move(0, round(PAGE_RISE_PX * (1.0 - float(value))))

    def _end_entrance(self) -> None:
        entrance, self._entrance = self._entrance, None
        if entrance is not None:
            entrance.stop()
            entrance.deleteLater()
        for i in range(self.pages.count()):
            page = self.pages.widget(i)
            if page is None:
                continue
            if page.graphicsEffect() is not None:
                page.setGraphicsEffect(None)  # type: ignore[arg-type]  # painted as before
            if page.pos().y() != 0:
                page.move(0, 0)

    def open_and_raise(self) -> None:
        """Show, or bring the one window back: it may be hidden, minimized or behind others."""
        bring_to_front(self)

    # ----------------------------------------------------------------- the HEIC engine (A6)
    def set_heic_state(self, state: HeicState) -> None:
        """What the row says and offers: the app knows whether the engine is there."""
        self._heic_state = state
        texts = {
            "missing": (translate("Settings", "Not installed"), translate("Settings", "Install…")),
            "installing": (translate("Settings", "Installing…"), translate("Settings", "Install…")),
            "installed": (translate("Settings", "Installed"), translate("Settings", "Remove")),
        }
        status, button = texts[state]
        self.heic_status.setText(status)
        self.heic_button.setText(button)
        self.heic_button.setEnabled(state != "installing")

    @property
    def heic_state(self) -> HeicState:
        return self._heic_state

    # ----------------------------------------------------------------- Microsoft Office (S19)
    def set_office(self, found: frozenset[Engine]) -> None:
        """Which Office applications the app found at start-up (read only: nothing to change)."""
        names = {
            Engine.WORD: translate("Settings", "Word"),
            Engine.EXCEL: translate("Settings", "Excel"),
            Engine.POWERPOINT: translate("Settings", "PowerPoint"),
        }
        listed = [names[e] for e in (Engine.WORD, Engine.EXCEL, Engine.POWERPOINT) if e in found]
        if not listed:
            text = translate("Settings", "Not found")
        elif len(listed) == len(names):
            text = translate("Settings", "Found")
        else:
            text = translate("Settings", "Found: %1").replace("%1", ", ".join(listed))
        self.office_status.setText(text)

    # ----------------------------------------------------------------- the plugins (S6)
    def set_plugins(self, registry: Registry, folder_error: str | None = None) -> None:
        """What the rows show: the app pushes the registry at build and after every rebuild."""
        self._show_plugin_rows(registry.third_party, registry.broken, folder_error)
        overflow = registry.more_overflow
        if overflow:
            note = translate(
                "Settings",
                "Left out of the wheel's More menu: %n format(s)",
                None,
                overflow,
            )
        else:
            note = translate("Settings", "The wheel's More menu shows up to %1 formats.").replace(
                "%1", str(MORE_ARC_MAX)
            )
        self.arc_note.setText(note)

    def plugin_rows(self) -> tuple[tuple[str, bool], ...]:
        """``(id, checked)`` per row, top to bottom (for the app's tests and the page itself)."""
        return tuple(
            (
                str(self.plugin_list.item(i).data(PLUGIN_ID_ROLE)),
                self.plugin_list.item(i).checkState() == Qt.CheckState.Checked,
            )
            for i in range(self.plugin_list.count())
        )

    def _show_plugin_rows(
        self,
        entries: tuple[PluginEntry, ...],
        broken: tuple[BrokenPlugin, ...],
        folder_error: str | None,
    ) -> None:
        ids = [e.id for e in entries]
        shown = [plugin_id for plugin_id, _ in self.plugin_rows()]
        with QSignalBlocker(self.plugin_list):  # a refresh never writes
            if ids != shown:  # a new sequence: rebuild, keeping the current row by id
                current = self.plugin_list.currentItem()
                current_id = current.data(PLUGIN_ID_ROLE) if current is not None else None
                self.plugin_list.clear()
                for entry in entries:
                    item = QListWidgetItem()
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setData(PLUGIN_ID_ROLE, entry.id)
                    self.plugin_list.addItem(item)
                    if entry.id == current_id:
                        self.plugin_list.setCurrentItem(item)
            for row, entry in enumerate(entries):  # the same items: texts and checks only
                item = self.plugin_list.item(row)
                item.setText(_plugin_row_text(entry))
                item.setCheckState(
                    Qt.CheckState.Checked if entry.enabled else Qt.CheckState.Unchecked
                )
        self.plugin_list.setVisible(bool(entries))
        self.plugins_empty.setVisible(not entries)
        for ordering in (self.move_up, self.move_down, self.arc_note, self.order_hint):
            ordering.setVisible(bool(entries))  # nothing to order without a row
        self._plugins_column.setStretchFactor(self._plugins_card, 1 if entries else 0)
        grow = QSizePolicy.Policy.Expanding if entries else QSizePolicy.Policy.Maximum
        self._plugins_card.setSizePolicy(QSizePolicy.Policy.Preferred, grow)  # empty: no taller
        self.broken_list.clear()
        for b in broken:
            self.broken_list.addItem(
                f"⚠ {b.directory.name}: {_broken_headline(b.kind)}\n{b.reason}"
            )
        self.broken_label.setVisible(bool(broken))
        self.broken_list.setVisible(bool(broken))
        if folder_error:
            text = translate("Settings", "The plugins folder can't be used: %1")
            self.folder_error.setText("⚠ " + text.replace("%1", folder_error))
        self.folder_error.setVisible(bool(folder_error))
        self._update_move_buttons()

    def _on_plugin_item_changed(self, item: QListWidgetItem) -> None:
        plugin_id = item.data(PLUGIN_ID_ROLE)
        if not isinstance(plugin_id, str):
            return  # a row still being built by a drop
        prefs = self._store.settings.plugins  # the truth the rows were drawn from
        checked = item.checkState() == Qt.CheckState.Checked
        if checked == (plugin_id in prefs.enabled):
            return  # a text or data change, or a drop's copy: not a switch
        if checked:
            with QSignalBlocker(self.plugin_list):
                item.setCheckState(Qt.CheckState.Unchecked)  # the trust prompt decides (§6.5)
            self.plugin_enable_requested.emit(plugin_id)
            return
        enabled = tuple(i for i in prefs.enabled if i != plugin_id)
        self._store.update(plugins=replace(prefs, enabled=enabled))

    def _on_plugin_rows_moved(self) -> None:
        # After the drop has fully landed (Qt's handler is still on the stack here).
        QTimer.singleShot(0, self._commit_plugin_order)

    def _commit_plugin_order(self) -> None:
        order = tuple(plugin_id for plugin_id, _ in self.plugin_rows())
        prefs = self._store.settings.plugins
        if order != prefs.order:
            self._store.update(plugins=replace(prefs, order=order))

    def _on_move_up(self) -> None:
        self._move_current_row(-1)

    def _on_move_down(self) -> None:
        self._move_current_row(+1)

    def _move_current_row(self, delta: int) -> None:
        row = self.plugin_list.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < self.plugin_list.count():
            return
        # moveRow's destination counts rows before the move: one past the target going down.
        destination = target if delta < 0 else target + 1
        self.plugin_list.model().moveRow(QModelIndex(), row, QModelIndex(), destination)
        self.plugin_list.setCurrentRow(target)  # Space and the arrows keep working
        self._update_move_buttons()  # the current index moved with the item: no signal

    def _update_move_buttons(self) -> None:
        row = self.plugin_list.currentRow()
        self.move_up.setEnabled(row > 0)
        self.move_down.setEnabled(0 <= row < self.plugin_list.count() - 1)

    def _on_heic_button(self) -> None:
        if self._heic_state == "installed":
            self.heic_remove_requested.emit()
        elif self._heic_state == "missing":
            self.heic_install_requested.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        self._load(self._store.settings)  # whatever changed while hidden
        self._draw_bar()
        super().showEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        for row in self._slider_rows():
            row.flush()  # a slider still debouncing: save now
        super().hideEvent(event)

    # ----------------------------------------------------------------- the store → the controls
    def _slider_rows(self) -> tuple[_SliderRow, ...]:
        return (self.jpeg_quality, self.webp_quality, self.avif_quality, self.compress_quality)

    def _load(self, settings: Settings) -> None:
        """Every control except the one being edited; see the module docstring."""
        button = self.wheel_size.button(WHEEL_SIZES.index(settings.wheel_size))
        if button is not None:
            button.setChecked(True)
        self.size_preview.set_wheel_size(settings.wheel_size)
        self.theme.setCurrentIndex(THEMES.index(settings.theme))
        self.animations.setCurrentIndex(ANIMATIONS.index(settings.animations))
        self.start_with_windows.setChecked(settings.start_with_windows)
        self.check_for_updates.setChecked(settings.updates.check)
        self.jpeg_quality.set_value(settings.quality.jpeg)
        self.webp_quality.set_value(settings.quality.webp)
        self.avif_quality.set_value(settings.quality.avif)
        if not self.longest_side.hasFocus():  # typing in progress: theirs wins
            self.longest_side.setValue(settings.compress.longest_side)
        self.compress_quality.set_value(settings.compress.quality)
        if not self.page_dpi.hasFocus():
            self.page_dpi.setValue(settings.pdf.page_dpi)

    def _on_changed(self, settings: Settings) -> None:
        if not self.isVisible():  # nothing to keep in step; showEvent catches up
            return
        self._load(settings)
        self._draw_bar()
        self._pending_error = None

    def _on_save_failed(self, reason: str) -> None:
        self._pending_error = reason  # drawn by the ``changed`` that follows it

    def _draw_bar(self) -> None:
        if self._pending_error is not None:
            text = "⚠ " + translate(
                "Settings",
                "Couldn't save your settings (%1). Your change applies until you quit Morphwheel.",
            ).replace("%1", self._pending_error)
        elif self._store.problems:
            text = (
                translate("Settings", "These settings couldn't be read and were reset:")
                + "\n"
                + "\n".join(self._store.problems)
            )
        else:
            text = ""
        self.info_bar.setText(text)
        self.info_bar.setVisible(bool(text))

    # ----------------------------------------------------------------- the controls → the store
    def _on_wheel_size(self, button: QAbstractButton) -> None:
        size: WheelSize = WHEEL_SIZES[self.wheel_size.id(button)]
        self._store.update(wheel_size=size)

    def _on_theme(self, index: int) -> None:
        self._store.update(theme=THEMES[index])

    def _on_animations(self, index: int) -> None:
        self._store.update(animations=ANIMATIONS[index])

    def _on_start_with_windows(self, checked: bool) -> None:
        self._store.update(start_with_windows=checked)

    def _on_check_for_updates(self, checked: bool) -> None:
        self._store.update(updates=replace(self._store.settings.updates, check=checked))

    def _on_quality(self, value: int) -> None:
        row = self.sender()
        if isinstance(row, _SliderRow):
            self._store.update(quality=replace(self._store.settings.quality, **{row.field: value}))

    def _on_compress(self, value: int) -> None:
        row = self.sender()
        if isinstance(row, _SliderRow):
            compress = replace(self._store.settings.compress, **{row.field: value})
            self._store.update(compress=compress)

    def _on_page_dpi(self) -> None:
        self._store.update(pdf=replace(self._store.settings.pdf, page_dpi=self.page_dpi.value()))

    def _on_longest_side(self) -> None:
        compress = replace(self._store.settings.compress, longest_side=self.longest_side.value())
        self._store.update(compress=compress)


# --------------------------------------------------------------------------- plugin rows
def _plugin_row_text(entry: PluginEntry) -> str:
    """``Name 1.2  ·  JPG, PNG → TIFF``: the labels the wheel uses, the inputs capped."""
    targets = entry.manifest.targets
    accepted = {f for t in targets for f in t.accepts}
    inputs = [f.label for f in FormatId if f in accepted]
    if len(inputs) > MAX_INPUTS_SHOWN:
        inputs = [*inputs[:MAX_INPUTS_SHOWN], "…"]
    outputs = ", ".join(t.label for t in targets)
    plugin = entry.manifest.plugin
    return f"{plugin.name} {plugin.version}  ·  {', '.join(inputs)} → {outputs}"


_BROKEN_HEADLINES: dict[BrokenKind, str] = {  # one per kind: a test holds it complete
    BrokenKind.LINK: QT_TRANSLATE_NOOP(
        "Settings", "This is a shortcut. Copy the plugin folder itself here."
    ),
    BrokenKind.NO_MANIFEST: QT_TRANSLATE_NOOP("Settings", "No plugin.toml"),
    BrokenKind.MISPLACED: QT_TRANSLATE_NOOP(
        "Settings", "plugin.toml must be inside a plugin folder"
    ),
    BrokenKind.INVALID: QT_TRANSLATE_NOOP("Settings", "plugin.toml has an error"),
    BrokenKind.NAME_MISMATCH: QT_TRANSLATE_NOOP(
        "Settings", "The folder name doesn't match the plugin id"
    ),
    BrokenKind.ID_TAKEN: QT_TRANSLATE_NOOP("Settings", "Another plugin has this id"),
    BrokenKind.MODULE_CLASH: QT_TRANSLATE_NOOP(
        "Settings", "The plugin's module name is used by another plugin"
    ),
    BrokenKind.ERROR: QT_TRANSLATE_NOOP("Settings", "Can't read this plugin"),
}


def _broken_headline(kind: BrokenKind) -> str:
    """The translated line over a broken folder's raw reason (RD-25)."""
    return QCoreApplication.translate("Settings", _BROKEN_HEADLINES[kind])
