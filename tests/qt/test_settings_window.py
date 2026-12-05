"""``ui.settings_window``: the controls mirror the store, each gesture writes once, a refresh
never fights an edit, the bars, Esc, RTL (phase-3 §6.2, RD-15)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPalette, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget
from pytestqt.qtbot import QtBot

import morphwheel.settings.store as store_module
import morphwheel.ui.settings_window as settings_window
from conftest import render_widget
from morphwheel.plugins.discovery import BrokenKind, BrokenPlugin, Discovery
from morphwheel.plugins.manifest import builtin_manifest, parse_manifest
from morphwheel.plugins.registry import Registry, build_registry
from morphwheel.settings.model import Compress, PluginPrefs, Quality, Settings
from morphwheel.settings.store import SettingsStore, load_settings, save_settings
from morphwheel.ui.settings_window import (
    _BROKEN_HEADLINES,
    COMMIT_DELAY_MS,
    PAGES,
    SECONDARY_ALPHA,
    SettingsWindow,
    _Card,
    _SettingRow,
)
from morphwheel.ui.theme import Glass

pytestmark = pytest.mark.usefixtures("qapp")

URL = "https://example.invalid/morphwheel"
CHANGED = Settings(
    wheel_size="L",
    theme="dark",
    animations="on",
    start_with_windows=True,
    quality=Quality(jpeg=55, webp=65, avif=75),
    compress=Compress(longest_side=1600, quality=60),
)


@pytest.fixture
def store(tmp_path: Path) -> SettingsStore:
    path = tmp_path / "settings.toml"
    save_settings(path, CHANGED)
    store = SettingsStore(path)
    store.load()
    return store


@pytest.fixture
def window(store: SettingsStore, qtbot: QtBot) -> Iterator[SettingsWindow]:
    window = SettingsWindow(store, version="0.1.0", repository_url=URL)
    qtbot.addWidget(window)
    window.open_and_raise()
    yield window
    window.hide()


@pytest.fixture
def saves(monkeypatch: pytest.MonkeyPatch) -> list[Settings]:
    """Every value the store wrote (the real write still happens)."""
    written: list[Settings] = []
    real = store_module.save_settings

    def spy(path: Path, settings: Settings) -> None:
        written.append(settings)
        real(path, settings)

    monkeypatch.setattr(store_module, "save_settings", spy)
    return written


def test_the_controls_show_the_store(window: SettingsWindow) -> None:
    assert window.isVisible()
    assert window.page == "general"
    assert not hasattr(window, "trigger_key")  # RD-55: Shift is the only key, so no row
    assert window.wheel_size.checkedId() == 2  # L
    assert window.theme.currentText() == "Dark"  # RD-48
    assert window.animations.currentText() == "On"
    assert window.start_with_windows.isChecked()
    assert window.jpeg_quality.value == 55
    assert window.jpeg_quality.value_label.text() == "55"
    assert window.webp_quality.value == 65
    assert window.avif_quality.value == 75
    assert window.longest_side.value() == 1600
    assert window.longest_side.text() == "1600 px"
    assert window.compress_quality.value == 60
    assert not window.info_bar.isVisible()
    assert URL in window.links.text()
    window.select_page("about")
    assert window.page == "about"


def test_appearance_offers_follow_windows_first(window: SettingsWindow) -> None:
    """RD-48: the default is the first item of each, in the model's order."""
    themes = [window.theme.itemText(i) for i in range(window.theme.count())]
    animations = [window.animations.itemText(i) for i in range(window.animations.count())]
    assert themes == ["Follow Windows", "Light", "Dark"]
    assert animations == ["Follow Windows", "On", "Off"]


def test_each_control_writes_its_field_once(
    window: SettingsWindow, store: SettingsStore, saves: list[Settings]
) -> None:
    window.wheel_size.button(0).click()  # Small
    assert store.settings.wheel_size == "S"
    window.start_with_windows.click()
    assert not store.settings.start_with_windows
    window.longest_side.setValue(2000)
    window.longest_side.editingFinished.emit()
    assert store.settings.compress == Compress(longest_side=2000, quality=60)
    window.theme.activated.emit(1)  # Light
    assert store.settings.theme == "light"
    window.animations.activated.emit(0)  # Follow Windows
    assert store.settings.animations == "system"
    assert len(saves) == 5
    on_disk = load_settings(store.path).settings
    assert on_disk == store.settings
    assert on_disk.quality == CHANGED.quality  # untouched fields survive


def test_a_slider_gesture_is_one_save(
    window: SettingsWindow, store: SettingsStore, saves: list[Settings], qtbot: QtBot
) -> None:
    row = window.jpeg_quality
    row.slider.setSliderDown(True)  # a drag: many steps…
    for value in (56, 60, 70, 80):
        row.slider.setValue(value)
    assert row.value_label.text() == "80"
    assert saves == []
    row.slider.setSliderDown(False)
    row.slider.sliderReleased.emit()  # …one save on release
    assert store.settings.quality.jpeg == 80
    assert len(saves) == 1

    for value in (81, 82, 83):  # key auto-repeat or the wheel: steps without a release…
        row.slider.setValue(value)
    assert len(saves) == 1
    assert row.pending
    qtbot.waitUntil(lambda: not row.pending, timeout=COMMIT_DELAY_MS * 10)  # …one save, later
    assert len(saves) == 2
    assert store.settings.quality.jpeg == 83

    window.webp_quality.slider.setValue(66)
    window.hide()  # a pending commit is flushed by the hide
    assert len(saves) == 3
    assert store.settings.quality.webp == 66
    assert load_settings(store.path).settings.quality == Quality(83, 66, 75)


def test_a_change_from_elsewhere_refreshes_without_writing(
    window: SettingsWindow, store: SettingsStore, saves: list[Settings]
) -> None:
    window.hide()
    store.update(quality=Quality(1, 2, 3))  # while hidden: nothing to keep in step…
    assert window.jpeg_quality.value == 55
    window.open_and_raise()
    assert window.jpeg_quality.value == 1  # …the show catches up
    store.update(
        wheel_size="M",
        theme="system",
        animations="off",
        quality=Quality(10, 20, 30),
    )
    assert len(saves) == 2  # the two updates; the refreshes wrote nothing
    assert window.theme.currentIndex() == 0
    assert window.animations.currentText() == "Off"
    assert window.wheel_size.checkedId() == 1
    assert window.jpeg_quality.value == 10
    assert window.jpeg_quality.value_label.text() == "10"  # the label follows a refresh too
    assert window.avif_quality.value == 30
    assert len(saves) == 2


def test_a_refresh_never_fights_an_edit(window: SettingsWindow, store: SettingsStore) -> None:
    window.longest_side.setFocus()
    window.longest_side.selectAll()
    QTest.keyClicks(window.longest_side, "30")  # typing "3000"…
    assert window.longest_side.hasFocus()
    row = window.jpeg_quality
    row.slider.setSliderDown(True)
    row.slider.setValue(42)
    store.update(theme="light")  # …while another owner writes
    assert window.longest_side.cleanText() == "30"  # untouched
    assert row.value == 42  # a held slider keeps the user's value
    assert window.theme.currentText() == "Light"  # the rest refreshed
    row.slider.setSliderDown(False)
    row.slider.sliderReleased.emit()
    assert store.settings.quality.jpeg == 42


def test_the_bars_say_what_happened(
    qtbot: QtBot, tmp_path: Path, refused_saves: Callable[[], AbstractContextManager[None]]
) -> None:
    broken = tmp_path / "broken.toml"
    broken.write_text('trigger_key = "alt"\n', encoding="utf-8")
    problems = SettingsStore(broken)
    problems.load()
    window = SettingsWindow(problems, version="0.1.0", repository_url=URL)
    qtbot.addWidget(window)
    window.open_and_raise()
    assert window.info_bar.isVisible()
    assert window.info_bar.text().startswith("These settings couldn't be read and were reset:")
    assert "trigger_key:" in window.info_bar.text()

    with refused_saves():
        problems.update(wheel_size="S")
    assert window.info_bar.text().startswith("⚠ Couldn't save your settings (")
    assert "The process cannot access the file" in window.info_bar.text()
    assert window.wheel_size.checkedId() == 0  # the change stays in force (RD-15)
    problems.update(wheel_size="L")  # the next save works: the error is gone…
    # …the problems remain
    assert window.info_bar.text().startswith("These settings couldn't be read")
    window.hide()


def test_the_heic_row_asks_and_shows_the_state(window: SettingsWindow) -> None:
    asked: list[str] = []
    window.heic_install_requested.connect(lambda: asked.append("install"))
    window.heic_remove_requested.connect(lambda: asked.append("remove"))
    assert window.heic_state == "missing"
    assert window.heic_status.text() == "Not installed"
    assert window.heic_button.text() == "Install…"
    assert not window.heic_button.isDefault()  # Enter in the spin box must not click it
    window.heic_button.click()
    assert asked == ["install"]
    window.set_heic_state("installing")
    assert window.heic_status.text() == "Installing…"
    assert not window.heic_button.isEnabled()
    window.set_heic_state("installed")
    assert window.heic_status.text() == "Installed"
    assert window.heic_button.text() == "Remove"
    assert window.heic_button.isEnabled()
    window.heic_button.click()
    assert asked == ["install", "remove"]


def test_the_office_row_says_what_was_found(window: SettingsWindow) -> None:
    """S19: read only; the app found the applications at start-up."""
    from morphwheel.core.catalog import Engine

    assert window.office_status.text() == "Not found"
    window.set_office(frozenset(Engine))
    assert window.office_status.text() == "Found"
    window.set_office(frozenset({Engine.POWERPOINT, Engine.WORD}))
    assert window.office_status.text() == "Found: Word, PowerPoint"
    window.set_office(frozenset())
    assert window.office_status.text() == "Not found"


def test_esc_hides_and_the_one_window_comes_back(window: SettingsWindow) -> None:
    window.select_page("conversion")
    window.longest_side.setFocus()  # the key goes to the control first
    QTest.keyClick(window.longest_side, Qt.Key.Key_Escape)
    assert not window.isVisible()
    window.open_and_raise()
    window.select_page("general")
    window.theme.setFocus()
    QTest.keyClick(window.theme, Qt.Key.Key_Escape)
    assert not window.isVisible()
    window.open_and_raise()
    assert window.isVisible()
    window.close()
    assert not window.isVisible()
    window.open_and_raise()
    assert window.isVisible()


@pytest.mark.usefixtures("rtl")
def test_rtl_mirrors_the_sidebar(store: SettingsStore, qtbot: QtBot) -> None:
    window = SettingsWindow(store, version="0.1.0", repository_url=URL)
    qtbot.addWidget(window)
    window.open_and_raise()
    assert window.sidebar.geometry().left() > window.pages.geometry().left()
    image = render_widget(window)
    assert isinstance(image, QImage)
    assert image.width() >= 640
    window.hide()


# ----------------------------------------------------------------------------- the Plugins page
def _plugin(pid: str, name: str, *targets: tuple[str, str, list[str]]) -> object:
    rows = "".join(
        f'\n[[targets]]\nid = "{tid}"\nlabel = "{label}"\noutput = "{tid}"\naccepts = {accepts!r}\n'
        for tid, label, accepts in targets
    )
    head = f'[plugin]\nid = "{pid}"\nname = "{name}"\nversion = "1.2"\napi = "0.1"\n'
    head += f'entry = "{pid}:C"\n'
    return parse_manifest(head + rows, directory=Path("C:/plugins") / pid, is_builtin=False)


HEIC_PRO = _plugin("heic_pro", "HEIC Pro", ("tiff", "TIFF", ["heic", "jpeg", "png", "webp"]))
SAMPLE = _plugin("sample", "Sample plugin", ("bmp", "BMP", ["png"]), ("gif", "GIF", ["png"]))
BROKEN = BrokenPlugin(
    Path("C:/plugins/old"), BrokenKind.INVALID, "plugin.api: 0.0 is not compatible"
)


def registry(prefs: PluginPrefs | None = None, *, broken: bool = False) -> Registry:
    prefs = prefs if prefs is not None else PluginPrefs()
    discovery = Discovery(
        (builtin_manifest(), HEIC_PRO, SAMPLE),  # type: ignore[arg-type]
        (BROKEN,) if broken else (),
        Path("C:/plugins"),
    )
    return build_registry(discovery, prefs)


def test_the_plugins_page_shows_the_registry_the_app_pushes(window: SettingsWindow) -> None:
    assert "plugins" in PAGES
    window.select_page("plugins")
    assert window.plugin_rows() == ()
    assert window.plugins_empty.isVisibleTo(window)
    assert not window.plugin_list.isVisibleTo(window)
    assert not window.broken_list.isVisibleTo(window)

    window.set_plugins(registry(PluginPrefs(enabled=("sample",), order=("sample", "heic_pro"))))
    assert window.plugin_rows() == (("sample", True), ("heic_pro", False))
    assert not window.plugins_empty.isVisibleTo(window)
    texts = [window.plugin_list.item(i).text() for i in range(2)]
    assert texts[0] == "Sample plugin 1.2  ·  PNG → BMP, GIF"
    assert texts[1] == "HEIC Pro 1.2  ·  JPG, PNG, WebP, … → TIFF"  # the inputs are capped
    assert window.arc_note.text() == "The wheel's More menu shows up to 6 formats."

    window.set_plugins(
        registry(broken=True), "the plugins folder is a link; it must be a real folder"
    )
    assert window.plugin_rows() == (("heic_pro", False), ("sample", False))  # a new order: rebuilt
    assert window.broken_list.isVisibleTo(window)
    assert window.broken_list.item(0).text() == (
        "⚠ old: plugin.toml has an error\nplugin.api: 0.0 is not compatible"
    )
    assert (
        window.broken_list.item(0).flags() & Qt.ItemFlag.ItemIsSelectable
    )  # the reason is reachable
    assert window.folder_error.isVisibleTo(window)
    assert "it must be a real folder" in window.folder_error.text()


def test_the_arc_note_counts_the_overflow(window: SettingsWindow) -> None:
    many = _plugin(
        "many",
        "Many",
        *[(f, f.upper(), ["png"]) for f in ("bmp", "gif", "ico", "pdf", "tiff", "webp", "avif")],
    )
    discovery = Discovery((builtin_manifest(), many), (), Path("C:/plugins"))  # type: ignore[arg-type]
    window.set_plugins(build_registry(discovery, PluginPrefs(enabled=("many",))))
    # Seven of the plugin's and ICO (bundled, in the menu since DC-6) compete for six places.
    assert window.arc_note.text() == "Left out of the wheel's More menu: 2 formats"
    discovery = Discovery((builtin_manifest(), many, SAMPLE), (), Path("C:/plugins"))  # type: ignore[arg-type]
    window.set_plugins(build_registry(discovery, PluginPrefs(enabled=("many", "sample"))))
    assert window.arc_note.text() == "Left out of the wheel's More menu: 4 formats"


def test_checking_a_row_asks_and_unchecking_writes(
    window: SettingsWindow, store: SettingsStore, saves: list[Settings]
) -> None:
    asked: list[str] = []
    window.plugin_enable_requested.connect(asked.append)
    window.select_page("plugins")
    window.set_plugins(registry(PluginPrefs(enabled=("sample",))))
    heic, sample = window.plugin_list.item(0), window.plugin_list.item(1)
    assert (heic.data(Qt.ItemDataRole.UserRole), sample.data(Qt.ItemDataRole.UserRole)) == (
        "heic_pro",
        "sample",
    )
    # Checking never writes: the row reverts, the app's prompt decides (§6.5).
    window.plugin_list.setCurrentItem(heic)
    QTest.keyClick(window.plugin_list, Qt.Key.Key_Space)
    assert asked == ["heic_pro"]
    assert heic.checkState() == Qt.CheckState.Unchecked
    assert saves == []
    # A push with the same ids keeps the items and only moves the checks.
    window.set_plugins(registry(PluginPrefs(enabled=("sample", "heic_pro"))))
    assert window.plugin_list.item(0) is heic
    assert heic.checkState() == Qt.CheckState.Checked
    # Unchecking writes ``enabled`` without the id, from the store's value, and nothing else.
    store.update(plugins=PluginPrefs(enabled=("sample", "heic_pro"), order=("heic_pro",)))
    saves.clear()
    sample.setCheckState(Qt.CheckState.Unchecked)
    assert [s.plugins for s in saves] == [PluginPrefs(enabled=("heic_pro",), order=("heic_pro",))]
    assert asked == ["heic_pro"]
    # A refresh that repeats the state writes nothing.
    window.set_plugins(registry(PluginPrefs(enabled=("heic_pro",), order=("heic_pro",))))
    assert len(saves) == 1


def test_move_buttons_and_a_model_move_write_the_order_whole(
    window: SettingsWindow, store: SettingsStore, saves: list[Settings], qtbot: QtBot
) -> None:
    window.select_page("plugins")
    store.update(plugins=PluginPrefs(enabled=("heic_pro",)))  # the writes derive from the store
    saves.clear()
    window.set_plugins(registry(PluginPrefs(enabled=("heic_pro",))))
    assert [pid for pid, _ in window.plugin_rows()] == ["heic_pro", "sample"]
    assert not window.move_up.isEnabled()  # no current row yet
    assert not window.move_down.isEnabled()
    window.plugin_list.setCurrentRow(0)
    assert not window.move_up.isEnabled()
    assert window.move_down.isEnabled()
    window.move_down.click()
    assert [pid for pid, _ in window.plugin_rows()] == ["sample", "heic_pro"]
    assert window.plugin_list.currentRow() == 1  # the moved row stays current
    assert not window.move_down.isEnabled()
    qtbot.waitUntil(lambda: len(saves) == 1, timeout=2000)  # the write is deferred past the drop
    assert saves[0].plugins == PluginPrefs(enabled=("heic_pro",), order=("sample", "heic_pro"))
    assert window.plugin_list.item(1).checkState() == Qt.CheckState.Checked  # the check moved too
    window.move_up.click()
    qtbot.waitUntil(lambda: len(saves) == 2, timeout=2000)
    assert saves[1].plugins.order == ("heic_pro", "sample")
    window.move_up.click()  # already first: nothing
    qtbot.wait(50)
    assert len(saves) == 2


def test_the_folder_and_rescan_buttons_ask_the_app(window: SettingsWindow) -> None:
    asked: list[str] = []
    window.plugins_folder_requested.connect(lambda: asked.append("folder"))
    window.rescan_requested.connect(lambda: asked.append("rescan"))
    window.open_plugins_folder.click()
    window.rescan.click()
    assert asked == ["folder", "rescan"]
    assert not window.open_plugins_folder.isDefault()
    assert not window.rescan.isDefault()


def test_every_broken_kind_has_a_headline() -> None:
    assert set(_BROKEN_HEADLINES) == set(BrokenKind)


def test_the_plugins_page_stays_together_without_plugins(window: SettingsWindow) -> None:
    """With no plugins the list is hidden; its spare height must not spread the rows apart
    (seen 2026-11-29: the empty note, the buttons and the warning spaced down the whole page)."""
    window.resize(720, 640)
    window.select_page("plugins")
    none = Discovery((builtin_manifest(),), (), Path("C:/plugins"))  # type: ignore[arg-type]
    window.set_plugins(build_registry(none, PluginPrefs()))
    QTest.qWait(0)
    assert window.plugin_rows() == ()
    for ordering in (window.move_up, window.move_down, window.arc_note, window.order_hint):
        assert not ordering.isVisibleTo(window)  # nothing to order
    empty = window.plugins_empty.geometry()
    buttons = window.open_plugins_folder.geometry()
    # measured from the note's top: a note stretched to fill the page has its text centred in it
    gap = buttons.top() - empty.top() - window.plugins_empty.sizeHint().height()
    assert gap < 40, gap
    viewport = window.pages.currentWidget()
    bottom = window.open_plugins_folder.mapTo(
        viewport, window.open_plugins_folder.rect().bottomLeft()
    )
    assert viewport.height() - bottom.y() > 200  # the spare height sits below the rows

    window.set_plugins(registry(PluginPrefs(enabled=("sample",), order=("sample", "heic_pro"))))
    QTest.qWait(0)
    assert window.move_up.isVisibleTo(window)
    assert window.order_hint.isVisibleTo(window)
    assert window.plugin_list.height() > 200  # the control: with rows, the list takes the room


# ----------------------------------------------------------------------------- the look (RD-44)
def _ink(widget: QWidget) -> set[str]:
    """The opaque colours a widget painted (its corners are the background)."""
    image = render_widget(widget)
    assert isinstance(image, QImage)
    return {
        image.pixelColor(x, y).name()
        for x in range(0, image.width(), 2)
        for y in range(0, image.height(), 2)
        if image.pixelColor(x, y).alpha() == 255
    }


def test_every_page_has_its_heading_and_the_sidebar_its_icons(window: SettingsWindow) -> None:
    for row, name in enumerate(PAGES):
        window.select_page(name)
        page = window.pages.currentWidget()
        headings = [label.text() for label in page.findChildren(QLabel)]
        assert window.sidebar.item(row).text() in headings
        assert not window.sidebar.item(row).icon().isNull()


def test_the_sidebar_icons_follow_a_palette_change(window: SettingsWindow) -> None:
    def colours() -> set[str]:
        image = window.sidebar.item(0).icon().pixmap(QSize(20, 20), 2.0).toImage()
        return {
            image.pixelColor(x, y).name()
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y).alpha() == 255  # a stroke's core, not its antialiased edge
        }

    palette = QPalette(window.palette())
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#C42B1C"))
    window.setPalette(palette)
    assert colours() == {"#c42b1c"}
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#0F7B0F"))
    window.setPalette(palette)
    assert colours() == {"#0f7b0f"}


def test_a_description_is_quieter_than_a_name_and_follows_the_scheme(
    window: SettingsWindow,
) -> None:
    """The application palette changes under an open window (what a Light/Dark switch does on
    Windows; the offscreen test platform has no scheme palettes, so it is set directly)."""
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    before = QPalette(app.palette())
    rows = window.findChildren(_SettingRow)
    described = [r for r in rows if r.description.text()]
    assert described
    try:
        for ink in ("#000000", "#FFFFFF", "#123456"):
            palette = QPalette(before)
            palette.setColor(QPalette.ColorRole.WindowText, QColor(ink))
            app.setPalette(palette)
            QTest.qWait(0)
            for row in described:
                quiet = row.description.palette().color(QPalette.ColorRole.WindowText)
                assert quiet.name() == QColor(ink).name(), row.title.text()  # the new colour…
                assert quiet.alphaF() == pytest.approx(SECONDARY_ALPHA, abs=0.01)  # …quieter
    finally:
        app.setPalette(before)


def test_under_high_contrast_cards_outline_and_text_is_full_strength(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_window, "_high_contrast", lambda: True)
    row = _SettingRow("Name", "What it does.", QWidget())
    assert row.description.palette().color(QPalette.ColorRole.WindowText).alphaF() == 1.0
    card = _Card()
    qtbot.addWidget(card)
    palette = QPalette(card.palette())
    palette.setColor(QPalette.ColorRole.Window, QColor("#000000"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#202020"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#FFFF00"))
    card.setPalette(palette)
    card.resize(200, 80)
    ink = _ink(card)
    assert "#ffff00" in ink  # the outline in the system text colour
    assert "#202020" not in ink  # the system window colour, not the Base tint
    monkeypatch.setattr(settings_window, "_high_contrast", lambda: False)
    assert "#202020" in _ink(card)  # the control: without High Contrast the card is Base


def test_tab_walks_the_general_page_in_reading_order(window: SettingsWindow) -> None:
    window.select_page("general")
    window.size_picker.setFocus()
    order = [window.size_picker]  # one stop for the three sizes (RD-48)
    widget = window.focusWidget()
    assert widget is not None
    QTest.keyClick(widget, Qt.Key.Key_Tab)
    order.append(window.focusWidget())
    assert order[1] is window.start_with_windows


def test_the_about_page_shows_the_icon_the_version_and_the_settings_file(
    window: SettingsWindow, store: SettingsStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.select_page("about")
    asked: list[str] = []
    window.help_requested.connect(lambda: asked.append("help"))
    window.help_button.click()  # RD-57: the app shows the window
    assert asked == ["help"]
    assert window.version_label.text() == "Version 0.1.0"
    page = window.pages.currentWidget()
    assert any(
        label.pixmap() is not None and not label.pixmap().isNull()
        for label in page.findChildren(QLabel)
    )
    opened: list[str] = []
    monkeypatch.setattr(
        settings_window.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())
    )
    window.settings_folder_button.click()
    assert [Path(p) for p in opened] == [store.path.parent]


def test_a_page_enters_with_motion_and_paints_plainly_after(
    store: SettingsStore, qtbot: QtBot
) -> None:
    """RD-48: the new page fades in rising; at the end no effect is left on it (native painting),
    and without motion nothing animates."""
    moving = SettingsWindow(store, version="0.1.0", repository_url=URL, motion_enabled=lambda: True)
    qtbot.addWidget(moving)
    moving.show()
    qtbot.waitExposed(moving)
    moving.select_page("about")
    page = moving.pages.currentWidget()
    assert moving.entering
    assert page.graphicsEffect() is not None
    moving.select_page("conversion")  # mid-entrance: the old one is finished first
    assert page.graphicsEffect() is None
    qtbot.waitUntil(lambda: not moving.entering, timeout=2000)
    assert moving.pages.currentWidget().graphicsEffect() is None
    assert moving.pages.currentWidget().pos().y() == 0
    still = SettingsWindow(store, version="0.1.0", repository_url=URL)
    qtbot.addWidget(still)
    still.show()
    still.select_page("about")
    assert not still.entering


# --------------------------------------------------------------------------- glass (RD-52)
@pytest.mark.parametrize("granted", [True, False])
def test_settings_is_mica_with_cards_over_it_or_solid_when_refused(
    store: SettingsStore, qtbot: QtBot, granted: bool
) -> None:
    asked: list[str] = []

    def apply(hwnd: int, kind: str, dark: bool) -> bool:
        asked.append(kind)
        return granted

    window = SettingsWindow(
        store, version="0.1.0", repository_url=URL, glass=Glass(lambda: True, apply)
    )
    qtbot.addWidget(window)
    assert asked == ["mica"]
    assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert window.glass_on is granted
    window.resize(800, 560)
    window.show()

    def own_paint(widget: QWidget) -> QImage:
        """What the widget itself paints (no children, no window background): on screen a
        translucent window shows the Mica wherever no widget paints."""
        image = QImage(widget.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        widget.render(image, QPoint(0, 0), QRegion(), QWidget.RenderFlag(0))
        return image

    corner = own_paint(window).pixelColor(window.width() - 3, window.height() - 3)
    area = window.pages.currentWidget()
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)  # its strip shows
    area_paint = own_paint(area).pixelColor(area.width() - 3, area.height() - 3)  # its edge
    if granted:
        assert corner.alpha() == 0  # the window paints no background: the Mica shows
        assert area_paint.alpha() == 0  # nor do the pages' scroll areas
        assert not window.sidebar.viewport().autoFillBackground()
        assert not area.viewport().autoFillBackground()
        assert window.property("morphwheel_glass") is True  # the cards take the Mica fill
    else:
        assert corner.alpha() == 255  # painted solid, as without glass
        assert area.viewport().autoFillBackground() or area_paint.alpha() == 255


def test_without_glass_nothing_changes(store: SettingsStore, qtbot: QtBot) -> None:
    window = SettingsWindow(store, version="0.1.0", repository_url=URL)
    qtbot.addWidget(window)
    assert not window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert not window.glass_on


def test_high_contrast_coming_on_drops_the_glass(
    store: SettingsStore, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review: the window is reused all session; High Contrast turned on while it is open must
    not leave it see-through (RD-52: never glass under High Contrast)."""
    cleared: list[int] = []
    glass = Glass(lambda: True, lambda h, k, d: True, lambda h, d: True, cleared.append)
    window = SettingsWindow(store, version="0.1.0", repository_url=URL, glass=glass)
    qtbot.addWidget(window)
    assert window.glass_on
    monkeypatch.setattr(settings_window, "_high_contrast", lambda: True)
    QApplication.sendEvent(window, QEvent(QEvent.Type.PaletteChange))
    assert cleared
    assert not window.glass_on
    assert window.property("morphwheel_glass") is False
    assert window.sidebar.viewport().autoFillBackground()


def test_the_new_controls_are_named_for_screen_readers(window: SettingsWindow) -> None:
    assert window.start_with_windows.accessibleName() == "Start with Windows"
    assert window.check_for_updates.accessibleName() == "Updates"
    assert window.size_picker.accessibleName() == "Wheel size"
    assert window.size_picker.accessibleDescription() == "Large"  # the fixture's L
    window.wheel_size.button(0).click()
    assert window.size_picker.accessibleDescription() == "Small"


def test_the_conversion_page_says_where_files_go_and_names_its_sliders(
    window: SettingsWindow,
) -> None:
    """RD-59 (audit T6): the output rule and Compress, said; the sliders named for a reader."""
    assert "next to the original" in window.output_note.text()
    assert "a number is added" in window.output_note.text()
    assert "(compressed)" in window.compress_note.text()
    assert window.jpeg_quality.slider.accessibleName() == "JPG quality"
    assert window.webp_quality.slider.accessibleName() == "WebP quality"
    assert window.avif_quality.slider.accessibleName() == "AVIF quality"
    assert window.compress_quality.slider.accessibleName() == "Compress quality"
    assert window.minimumHeight() <= 464  # a 1366 by 768 screen at 150 %, less the taskbar
    assert window.minimumWidth() <= 910


def test_about_offers_the_update_and_the_logs(window: SettingsWindow) -> None:
    """RD-59 (audit T6, T7): Update now only while one waits; the log folder lives here."""
    window.select_page("about")
    asked: list[str] = []
    window.update_requested.connect(lambda: asked.append("update"))
    window.log_folder_requested.connect(lambda: asked.append("logs"))
    assert window.update_button.isHidden()
    assert window.check_updates_button.text() == "Check for updates"
    window.set_update_available(True)
    assert not window.update_button.isHidden()
    window.update_button.click()
    window.log_folder_button.click()
    assert asked == ["update", "logs"]
    window.set_update_available(False)
    assert window.update_button.isHidden()


def test_the_page_resolution_is_a_setting_within_its_range(
    window: SettingsWindow, store: SettingsStore, saves: list[Settings]
) -> None:
    """RD-70: the resolution of a PDF's pages as images, 50 to 600 dpi, 150 unless changed."""
    from morphwheel.settings.model import PAGE_DPI_RANGE, Pdf

    assert window.page_dpi.value() == 150
    assert window.page_dpi.text() == "150 dpi"
    assert (window.page_dpi.minimum(), window.page_dpi.maximum()) == PAGE_DPI_RANGE == (50, 600)
    assert window.page_dpi.accessibleName() == "Page resolution"
    assert not window.page_dpi.toolTip()
    window.page_dpi.setValue(300)
    assert store.settings.pdf == Pdf(150)  # typing is not a save
    window.page_dpi.editingFinished.emit()
    assert store.settings.pdf == Pdf(300)
    assert len(saves) == 1
    assert load_settings(store.path).settings.pdf == Pdf(300)
    assert store.settings.converter_options()["page_dpi"] == 300
    window.page_dpi.setValue(5000)  # the control holds the range
    assert window.page_dpi.value() == 600
    store.update(pdf=Pdf(72))  # a change from elsewhere shows
    assert window.page_dpi.value() == 72
