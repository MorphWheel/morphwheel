# Product audit, 2026-11-30 (before v0.2.0)

**Question:** is Morphwheel a fully working, production-stable, pro-grade product, with a UI in the
league of the best desktop apps?

**Answer:** not yet. The engine is safe and solid. The Settings window and the toasts are close to
pro grade. The wheel itself, the first-run experience, the logo at small sizes and the website's
hero are not. And very little has been checked by hand on a real machine.

## How it was done

- Every screen was rendered from the real code in Light, Dark and High Contrast and reviewed by
  eye: the wheel (idle, hover, blocked, mixed, three sizes), 20 toasts, four Settings pages, four
  dialogs, the app icon at 16–256 px, the tray icon in its four states, the website at desktop and
  phone size.
- Contrast was measured in code for five accent colours in both schemes.
- Two separate reviews read the code: one for stability and release readiness, one for the user
  journey, wording and accessibility.
- **Not covered:** motion and glass (a render can't show them; rows C51 and C52), anything on a
  physical console, Windows 10, real text scaling at 150–200 %.

## Scorecard

| Area | State | One line |
|---|---|---|
| File safety | Strong | No path found that loses or damages a source file. |
| Engine and updater design | Strong | Crash, timeout, full disk, read-only folders and the signature chain are handled and tested. |
| Settings window | Good | Reads as a Windows 11 app. Needs wording and a few missing lines. |
| Toasts | Good | Clear and consistent. Not reachable by keyboard; some jargon. |
| The wheel | Weak | Dead slices, cut-off text, a failing contrast, little character. |
| First run and discoverability | Weak | One toast teaches two thirds of the gesture. No help afterwards. |
| Logo and icons | Weak at small sizes | Fine at 64 px and up; muddy at 16–24 px, where it is seen most. |
| Website | Mixed | Good content below the fold; the hero hides the product. |
| Verification by hand | Missing | No checklist row has a recorded result on the current build. |
| Release process | Gaps | Unsigned binaries; the release workflow runs no tests; the updater has never done a real update. |

## 1. The wheel (the product's centre)

- **W1. Reasons don't fit in the centre.** The hub is 60 px wide at Medium. A blocked drag shows
  "No…rted / Not …rmat"; hovering Compress shows "→ C…ess"; a 13-letter file name shows
  "holi…hoto". Rendered and confirmed. The website and README promise "the wheel says why".
- **W2. Two of eight slices are dead for every default user.** "More" only holds plugin formats,
  so with no plugins it is an empty, greyed slice. The file's own format is greyed too. A PNG drag
  offers six live slices out of eight, and the two dead ones look the same for different reasons.
- **W3. The hovered slice's label fails contrast.** White on the accent: 2.6:1 with this PC's
  Light accent, 3.0–3.4:1 with blue, red or green in Dark. The minimum is 4.5:1. The toasts
  already solve this with `readable_fill`; the wheel doesn't use it.
- **W4. Slices barely separate in Light.** Slice border against slice: 1.1:1. The wheel reads as a
  white disc with faint lines.
- **W5. Icons are inconsistent.** PDF and Compress have a glyph; JPG, PNG, WebP, AVIF and ICO are
  text only.
- **W6. One bad file blocks the whole selection** and the wheel doesn't name it. Forty photos and
  one `.txt` give "Not supported".
- **W7. Text sizes are fixed** (14 px and 11 px) and don't grow with the Large wheel or with
  Windows' text size.
- **W8. No visual identity.** It is a neutral grey or white pie. Nothing ties it to the logo, the
  site or the accent gradient.

## 2. First run and finding your way

- **F1.** The first-run toast says "Drag an image in File Explorer, then press Shift." It doesn't
  say to drop on a format, and half its text is about update checks.
- **F2.** After it is dismissed there is no "How to use" anywhere: not in the tray menu, not in
  Settings.
- **F3. "Nothing happens" is silent** in three cases: the app is paused (and Pause survives a
  restart), the drag comes from an unsupported source, or the key was pressed before the drag.
- **F4.** The tray icon lands in Windows 11's hidden overflow and nothing says so.
- **F5. There is no way to convert without a drag,** and toasts can't be reached by keyboard or a
  screen reader. Undo lives only in a 6-second toast.

## 3. Toasts, dialogs, Settings, tray

- **T1.** Jargon: "from PyPI", "GPLv2", "MIT", "GitHub", "engine", "More arc", "targets",
  "Rescan", "plugin.toml". Two terms for one thing in several places (source/original,
  toast/notification, engine/support).
- **T2.** The HEIC consent dialog highlights Cancel right after the user clicked Install. In
  dialogs, Enter presses the default button even when focus is on another one.
- **T3.** Error toasts give no next step, and Details repeats the same sentence.
- **T4.** The "source changed" alert says "This should never happen" in red. The usual cause is
  harmless (a file still syncing).
- **T5.** The info badge is a target-like ring, the error badge is an ✕ next to the close ✕, and
  the close button is about 14 px.
- **T6.** Settings: nothing says where new files go or how they are named; Compress is never
  explained; "Check for updates" is both the row title and its button; an available update has no
  button in Settings; the sliders have no accessible name; the window's minimum size doesn't fit a
  1366×768 screen at 150 %.
- **T7.** Tray menu: "Open log folder" is a developer item; a ticked "Pause Morphwheel" is
  ambiguous.
- **T8.** Installer: five pages, including a licence page and a folder page, for a per-user tray
  app.

A full old → new list for about 90 strings exists from the wording review and will be applied in
the fix pass.

## 4. Logo and icons

- At 64 px and above the mark is clean: a dark disc, eight light slots, one lifted in the accent
  gradient.
- At 16, 20 and 24 px (taskbar, tray, title bar, Start list) it turns into a blurred ring with a
  blue smudge. The dark disc disappears on a dark taskbar.
- The shape is generic. It can be read as a film reel, a fan or a loading spinner. It doesn't say
  "file" or "convert".
- The tray icon is a different drawing (four arcs), so the brand has two marks.
- **Recommendation:** redesign it. One simple shape that survives 16 px, used everywhere: the app
  icon, the tray, the site, and echoed in the wheel itself.

## 5. Website

- **S1. The hero hides the product.** On a 1440×900 screen the wheel is below the fold. The
  visitor reads a paragraph before seeing the gesture.
- **S2.** The demo is small inside an 800 px frame of empty space, and thumbnail-sized on a phone.
- **S3.** Download leads to a GitHub release page with several files, not to the installer.
- **S4.** Claims that don't match: "the wheel says why" (W1), "GIF" without "still".
- The sections below the hero (six facts, formats, FAQ) are clear and can mostly stay.
- **Order:** the site is rebuilt last, from screenshots of the polished product.

## 6. Stability and release readiness

**Solid:** every drop is a copy; sources are never written; exclusive create, temp, then rename;
Undo only touches the app's own unchanged output; worker crash and timeout recover; settings are
written atomically and a corrupt file is set aside; the update chain is signed and replay-safe;
the installer is per-user and refuses to bundle the HEIC engine. All 1453 tests pass.

**Real defects found:**

- **R1.** A 16-bit greyscale TIFF or PNG converts to a pure white image with a success toast. A
  32-bit float TIFF comes out black. Confirmed by running the converter.
- **R2.** No crash hooks: an error in a Qt slot or a thread leaves no log line in the installed
  build.
- **R3.** After a monitor is unplugged, later toasts can fail silently (a cached screen).
- **R4.** Quitting during a conversion drops the batch without asking and can leave a temp file
  beside the source.
- **R5.** The release workflow builds and publishes without running the tests.
- **R6.** A release published without its `.sig` file silently turns off auto-update for that
  release, and nothing checks for it.
- **R7.** The README still says nothing is released.

**Never verified by hand:** real conversions on the installed build, HEIC on the installed build,
install/upgrade/uninstall, a real self-update, motion and glass on a physical console, more than
one monitor, Windows 10.

**Known and accepted for now:** the binaries are unsigned (SignPath pending), so SmartScreen
warns. `winget upgrade` will fail while the app runs.

**Format gaps a user will notice:** no animated GIF/WebP (not even the first frame), several
files to PDF make one PDF each, no resize outside Compress, no option to strip location data, a
running batch can't be cancelled.

## Proposed order of work

1. **Correctness** (R1–R7): small, testable, no design decisions.
2. **The wheel, redesigned** (W1–W8): the reason shown outside the hub, no dead slices, a readable
   hover, an icon for every format, text that scales, and a look that carries the brand.
3. **First run and help** (F1–F4): a real first-run card with the gesture drawn, "How to use" in
   the tray, a visible paused state.
4. **The new logo,** then every icon from it.
5. **Wording pass** over every string, plus the dialog, Settings, tray and installer fixes.
6. **Keyboard and screen-reader path** (F5): at least "Undo last conversion" and "Show last
   result" in the tray; a non-drag way to convert is a larger decision.
7. **By-hand verification** on the installed build, then the release.
8. **The website,** hero first, from the finished product.
