"""The first-run bubble (phase-3 §6.3): what it says. A sticky toast, shown by the toast manager.

Rules (RD-20):

- **A toast, not a window of its own.** The spec anchors the bubble to the work-area corner above
  the tray, not to the icon (a new icon usually sits in the overflow area), and that corner is
  where the toast stack lives. As a toast it never takes focus, waits while the wheel is up (C1),
  stacks with the result toasts, mirrors under RTL and follows High Contrast. No tail: it would
  point at nothing.
- **The key in the text is the key in the settings.** The bubble is worded once, when it is
  scheduled; opening the settings acknowledges it, so the key can't change under a live bubble.
- **Acknowledged by:** Got it, How to use (which also opens that window), ✕, opening the
  settings from the tray, or the first drop ("after the first conversion the regular toast
  appears; no celebration"). Quitting is not an acknowledgement: the bubble returns at the next
  start. The app records it as ``onboarding_done``; this module holds no state.
- **The whole gesture, and where the app lives (RD-57; audit F1, F4):** the first line says
  drag, press, drop on a format; the second says the icon is by the clock and may be under the
  ^ arrow, because a new icon lands in Windows 11's overflow. The update check keeps its line
  (RD-43). The second button opens the "How to use" window, which shows the gesture drawn.
"""

from __future__ import annotations

from morphwheel.i18n import translate
from morphwheel.settings.model import TriggerKey
from morphwheel.ui.text import trigger_key_label
from morphwheel.ui.toasts.model import STICKY, ActionKind, ToastAction, ToastKind, ToastModel

ONBOARDING_KEY = "onboarding"
ONBOARDING_DELAY_MS = 800  # after the start: the tray icon is there first


def onboarding_toast(trigger_key: TriggerKey) -> ToastModel:
    body = translate(
        "Onboarding",
        "Start dragging an image, a PDF or an Office file in File Explorer, press %1, "
        "and drop it on a slice.",
    ).replace("%1", trigger_key_label(trigger_key))
    body += "\n" + translate(
        "Onboarding", "Its icon is next to the clock, maybe under the ^ arrow."
    )
    # RD-43 (S8-2): the daily update check is said here, on the first run, and in Settings.
    body += "\n" + translate(
        "Onboarding", "It checks GitHub for updates once a day; you can turn that off in Settings."
    )
    actions = (
        ToastAction(ActionKind.DISMISS, translate("Onboarding", "Got it")),
        ToastAction(ActionKind.HELP, translate("Onboarding", "How to use")),
    )
    return ToastModel(
        ToastKind.HINT, translate("Onboarding", "Morphwheel is running"), body, STICKY, actions
    )
