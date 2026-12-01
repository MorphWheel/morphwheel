"""Render the website's wheel frames and share image from the app's own painters (S14).

The wheel on the site is the real renderer's output, so it stays true when the wheel changes:
``wheel-idle-*.webp`` (the wheel as it opens over ``lake.png``) and ``wheel-jpg-*.webp`` (JPG
hovered), light and dark, 760 px (size M at a 2.0 pixel ratio), ``toast-*.webp`` (the success
toast, the app's own widget) and ``og.png`` (1200 by 630).
The hover colour is the brand's coral: on a PC it follows Windows' accent colour.

Run it with Qt's Windows platform (the offscreen platform has no fonts):

    .venv\\Scripts\\python.exe tools\\make_site_images.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "site" / "assets"
ACCENT = "#FF5533"
RATIO = 2.0
MS = 1_000_000
OG_SIZE = (1200, 630)
OG_BACK = "#141211"
OG_MUTED = "#A39C98"


def main() -> int:
    sys.path.insert(0, str(ROOT / "tests" / "unit"))
    from builtin_targets import BUILTINS, planned_session
    from PySide6.QtCore import QRectF, QSize, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    from PySide6.QtWidgets import QApplication

    from morphwheel.core.catalog import Catalog, SlotPos
    from morphwheel.core.geometry import WheelGeometry, polar
    from morphwheel.ui.icon import render_app_icon
    from morphwheel.ui.theme import Scheme, Theme
    from morphwheel.ui.wheel.glyphs import GlyphSet
    from morphwheel.ui.wheel.renderer import (
        Content,
        Frame,
        HubText,
        WheelRenderer,
        blank_layer,
        item_glyphs,
        item_labels,
        slot_glyphs,
        slot_labels,
    )

    app = QApplication.instance() or QApplication(["make_site_images"])
    renderer = WheelRenderer(GlyphSet())
    g = WheelGeometry.for_size("M")
    size = QSize(g.window_size, g.window_size)
    mid = (g.slot_inner_r + g.slot_outer_r) / 2

    def frame(scheme: Scheme, hovered: bool) -> QImage:
        theme = Theme.build(scheme, accent=QColor(ACCENT))
        session = planned_session(Catalog.of(BUILTINS), ("lake.png",), g)
        if hovered:
            view = session.on_pointer(polar(0, mid), 20 * MS)
            hub, caption = HubText("JPG", "1 file"), "Convert to JPG"
            motion = Frame(bulge={SlotPos.N: 1.0})
        else:
            view = session.on_pointer(polar(250, g.halo_r - 30), 10 * MS)
            hub, caption, motion = HubText("PNG", "1 file"), "lake.png", Frame()
        plan = view.plan
        content = Content(
            view,
            hub,
            slot_labels(plan, "More"),
            item_labels(plan),
            slot_glyphs(plan),
            item_glyphs(plan),
            caption,
        )
        image = blank_layer(size, RATIO)
        painter = QPainter(image)
        renderer.paint_content(painter, size, RATIO, theme, g, content, motion)
        painter.end()
        image.setDevicePixelRatio(1.0)
        return image

    frames = {
        "wheel-idle-light.webp": frame(Scheme.LIGHT, False),
        "wheel-idle-dark.webp": frame(Scheme.DARK, False),
        "wheel-jpg-light.webp": frame(Scheme.LIGHT, True),
        "wheel-jpg-dark.webp": frame(Scheme.DARK, True),
    }
    for name, image in frames.items():
        if not image.save(str(OUT / name), "WEBP", 92):
            print("couldn't write", name)
            return 1
        print("wrote", name, image.width(), "x", image.height())

    # The success toast, the app's own widget, light and dark, on a transparent image.
    from morphwheel.ui.theme import Motion
    from morphwheel.ui.toasts.model import (
        SUCCESS_MS,
        ToastKind,
        ToastModel,
        show_in_folder,
        undo_action,
    )
    from morphwheel.ui.toasts.widget import ToastWidget

    model = ToastModel(
        ToastKind.SUCCESS,
        "Converted to JPG",
        "lake.jpg · 2.4 MB → 386 KB",
        SUCCESS_MS,
        (show_in_folder(Path("lake.jpg")), undo_action("demo", 1)),
    )
    for name, scheme in (("toast-light.webp", Scheme.LIGHT), ("toast-dark.webp", Scheme.DARK)):
        toast = ToastWidget(model, Theme.build(scheme, accent=QColor(ACCENT)), Motion(False))
        toast.adjustSize()
        image = QImage(toast.size() * RATIO, QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(RATIO)
        image.fill(Qt.GlobalColor.transparent)
        toast.render(image, renderFlags=ToastWidget.RenderFlag.DrawChildren)
        image.setDevicePixelRatio(1.0)
        image.save(str(OUT / name), "WEBP", 92)
        print("wrote", name, image.width(), "x", image.height())

    og = QImage(*OG_SIZE, QImage.Format.Format_RGB32)
    og.fill(QColor(OG_BACK))
    p = QPainter(og)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.drawPixmap(72, 64, render_app_icon(48))
    font = QFont("Segoe UI")
    font.setWeight(QFont.Weight.DemiBold)
    font.setPixelSize(30)
    p.setFont(font)
    p.setPen(QColor("#FFFFFF"))
    p.drawText(QRectF(134, 64, 400, 48), Qt.AlignmentFlag.AlignVCenter, "Morphwheel")
    font.setWeight(QFont.Weight.Bold)
    font.setPixelSize(92)
    p.setFont(font)
    for i, word in enumerate(("Drag.", "Shift.", "Drop.")):
        p.drawText(QRectF(70, 168 + i * 100, 520, 104), Qt.AlignmentFlag.AlignVCenter, word)
    font.setWeight(QFont.Weight.Normal)
    font.setPixelSize(28)
    p.setFont(font)
    p.setPen(QColor(OG_MUTED))
    p.drawText(
        QRectF(72, 500, 560, 40), Qt.AlignmentFlag.AlignVCenter, "Convert files in File Explorer."
    )
    p.drawText(
        QRectF(72, 540, 560, 40),
        Qt.AlignmentFlag.AlignVCenter,
        "Free and open source, for Windows.",
    )
    wheel = frames["wheel-jpg-dark.webp"].scaled(
        640, 640, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    p.drawImage(560, -5, wheel)
    p.end()
    og.save(str(OUT / "og.png"), "PNG")
    print("wrote og.png")
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
