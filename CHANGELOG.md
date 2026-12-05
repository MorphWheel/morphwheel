# Changelog

All notable changes to Morphwheel are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the version numbers follow
[PEP 440](https://peps.python.org/pep-0440/) (`0.1.0`, `0.2.0rc1`).

The release workflow turns a version's section into the GitHub Release notes, so a version's
section exists before its tag, headed `## [x.y.z] - Unreleased` until the release date is set.

## [0.4.0] - 2026-12-05

### Added

- Combine into one PDF. Drag two or more images or PDFs onto the Combine slice. A window lists
  them in name order, each with a small picture of its first page. Drag the rows, or use Move up
  and Move down, then choose Combine. Nothing is made until you do. This also merges PDFs.
- A PDF's pages as images. Drop a PDF on JPG or PNG, and its pages are saved in a new folder next
  to it.
- Word, Excel and PowerPoint to PDF. Drop a `.docx`, `.xlsx` or `.pptx` on PDF, and your own
  Microsoft Office lays it out, hidden, then closes. Without Office, the slice is grayed out and
  says so. Office only ever opens a private copy, with its links to the internet cut and macros
  off. Files with macros, controls or embedded web pages are refused. See [PRIVACY.md](PRIVACY.md).
- A PDF section in Settings, for the resolution of pages saved as images (150 dpi unless you change
  it). Settings > Conversion > Formats shows which Office apps were found.

### Changed

- An image's wheel has Combine where ICO was. ICO is now the first item in the More menu.
- An image dropped on PDF keeps its picture data: a JPEG isn't compressed again, and a PNG stays
  lossless.
- The line under the wheel says what a drop will do, such as "Save the pages as JPG".
- The countdown ring on a notification empties smoothly, even with animations off.
- A conversion that needs more than 4 GB of memory stops with a message, instead of slowing the
  PC down. A PDF of more than 2,000 pages isn't split into images.
- Clearer wording throughout the app, and a rewritten privacy and security policy.

### Fixed

- Morphwheel could crash as it quit, after the Combine window had been used.
- When Windows asked Morphwheel to close (for example with `taskkill`) while Settings was open,
  only Settings closed. Morphwheel now quits, whichever of its windows is open.
- A notification could close by itself after Keep it, although the pointer was still on it.
- Word no longer remembers a reading position for each document Morphwheel converts.
- An Excel file's PDF is reported as soon as it is made, instead of after Excel has closed.

## [0.3.0] - 2026-12-01

### Added

- "How to use" in the tray menu and on Settings' About page: the gesture in three pictures, and
  what to check when the wheel doesn't appear.
- "Undo last conversion" and "Show last result" in the tray menu, so the last result can be
  reached after its notification has gone, and from the keyboard.
- A note at startup when Morphwheel is still paused, with a Resume button.
- Undo asks first, inside the notification: "Move holiday.jpg to the Recycle Bin?" with
  "Move to Recycle Bin" and "Keep it". Unanswered for ten seconds, nothing happens.
- A ring around a notification's close button shows how long until it closes by itself.
  It stops while the pointer is over the notification.

### Changed

- Notifications have a new look: sharper icons, the logo on notes from the app, and a coral
  main button. They sink and fade as they leave, and the ones above glide into place.
- Error notifications say more: each one ends with what to try next, and Details lists every
  file's full path, the converter's own message and where the log is.
- A new logo: a split disc on a coral tile, the same sharp drawing at every size. The tray icon
  is drawn from the same shape.
- Clearer wording throughout: one word for each thing, and every error says what to do next.
- Settings says where new files are saved, how they are named and what Compress does. About
  has an "Update now" button while an update waits, and the log folder.
- In dialogs, Enter presses the button you tabbed to.
- The tray menu's pause item reads "Pause Morphwheel" or "Resume Morphwheel". "Open log
  folder" moved to Settings, About.
- The installer has three pages and no licence or folder page, and carries the new logo.
- The first-run note says the whole gesture and where the tray icon is. Its second button opens
  "How to use".

- The wheel has a new look. Slots stand out from the disc, and the slot under the pointer is
  readable with any Windows accent colour.
- A line under the wheel now says what a drop will do or why it can't: the file's name,
  "Convert to JPG", "Already PNG", or the reason. The centre shows the format and the file count.
- The file's own format is outlined, not greyed out.
- The empty "More" slot is hidden until a plugin adds formats.
- Text grows with the Large wheel.

### Removed

- The choice of trigger key: the wheel now always opens with Shift. With Ctrl held, Esc is a
  Windows shortcut (the Start menu, or Task Manager with Shift too), so it could not cancel a
  drag cleanly. A saved Ctrl or Ctrl+Shift setting becomes Shift.

## [0.2.0] - 2026-11-30

Updates in one click, and a new look: Windows 11 styling, spring motion, glass and a new icon.

### Added

- **One-click updates.** Once a day Morphwheel asks GitHub whether a newer version is out; a
  notification offers *Update*, *What's new* and *Skip this version*. *Update* downloads the
  installer, checks it (see *Security*), installs it silently and starts Morphwheel again. It
  waits while a drag or a conversion is running. Turn the daily check off in Settings → General
  → Updates; Settings → About → *Check for updates* asks now.
- **Theme and Animations** in Settings → General → Appearance: *Follow Windows*, *Light* or *Dark*;
  and *Follow Windows*, *On* or *Off* (*On* shows the animations over Remote Desktop, where Windows
  turns them off).
- **Spring motion:** the wheel pops open, each slot springs out under the pointer and back, the
  *More* arc unfolds; notifications rise and glide into place, a batch's progress bar slides;
  switches, the size picker and Settings pages move too. Closing stays as quick as before. With
  animations off, everything is instant.
- **Glass** on Windows 11: Mica behind Settings and Acrylic behind notifications, where
  *Transparency effects* are on. Solid elsewhere, and in High Contrast.
- **A new icon:** the wheel with one slot lifted out, as the slot under your pointer stands out.

### Changed

- **A Windows 11 look throughout.** Settings has page headings, cards, toggle switches and a wheel
  size picker with a live preview; dialogs are Windows 11 dialogs; notifications have a badge for
  their kind and a highlighted first action; the wheel's slots have rounded corners and a softer
  shadow.
- The wheel's centre shows a single file's name, with its format and the count underneath
  (`lake` over `PNG · 1 file`), so more of the name fits.
- A batch's progress bar shows with animations off too.
- The HEIC download offer no longer shows a success check.

### Fixed

- Morphwheel now quits cleanly when Windows asks it to close (Task Manager's *End task*, an
  installer, signing out). Before, it stayed in the tray without a working wheel.
- The tray icon and the wheel follow a taskbar colour or accent colour change at once.
- The Plugins page no longer spreads apart when there are no plugins.
- Notifications no longer leave a tall gap under their title.
- A 16-bit greyscale image (a scan, a TIFF or PNG) converted to a pure white picture, and a
  floating-point TIFF to a black one. They are now scaled to 8 bits; a 16-bit PNG stays 16-bit.
- Quitting, signing out or updating in the middle of a conversion ends it at once and removes its
  temporary file. Before, the file could stay beside the original.
- After a monitor was unplugged or a laptop undocked, later notifications could fail to appear.
- An unexpected error inside the app is now written to the log. Before, it left no trace.

### Security

- **An update is installed only if it verifies:** the release's checksum list must carry a valid
  signature from the maintainer's key, which is built into the app, and the installer's SHA-256
  must match its line in that list. It is checked again just before it runs.
- The update check and the download use HTTPS to GitHub's own hosts only, and every redirect is
  checked. They send nothing about you or your files, only the app's version in the user agent.

### Known limitations

- Version 0.1.0 has no updater: update from it once by hand (the installer keeps your settings).
- The release is still unsigned until the code-signing application is approved.
- Over Remote Desktop, Windows may draw the glass as a plain colour.

## [0.1.0] - 2026-11-23

The first release: image conversion from File Explorer, with no app window in the flow.

### Added

- **The wheel.** Start dragging a file in File Explorer or on the Desktop, press Shift, and a
  wheel of eight slots appears around the cursor: JPG, PNG, WebP, AVIF, Compress, PDF, ICO and
  More. Drop the file on a slot and a new file is created beside the original. The wheel stays
  open after Shift is released, a drop in the hub cancels, and moving out past the halo returns
  to a normal drag.
- **Inputs:** JPG, PNG, WebP, AVIF, BMP, TIFF and static GIF, with the EXIF orientation applied.
  HEIC and HEIF as an opt-in download (see *Engines*). Several files can be dropped at once.
- **Compress:** a smaller copy, resized to a 2048 px longest side and re-encoded, kept only
  when it is actually smaller.
- **Toasts** in the bottom-right corner: progress, the result, *Show in folder* and *Undo*. Undo
  sends the file Morphwheel created to the Recycle Bin, and only if it is unchanged since.
- **Tray icon** with *Pause Morphwheel*, *Settings…*, *Open log folder*, *About Morphwheel* and *Quit*.
- **Settings:** the trigger key, the wheel size, quality per format, the Compress preset, *Start
  with Windows*, and the plugin list with its order. The UI language follows Windows, or the
  `language` key in `settings.toml` (no picker yet).
- **Engines:** HEIC support as an opt-in download of the pinned `pillow-heif` wheel from PyPI,
  after a consent dialog, verified by SHA-256, kept in your profile and removable from Settings.
- **Plugins** in Python: a folder with a `plugin.toml` and a converter module under
  `%APPDATA%\Morphwheel\plugins\`, shown in the *More* arc, disabled until you enable them. A
  sample plugin and an author's guide (`docs/plugins.md`) are in the repository.
- **A per-user installer** (Inno Setup): no administrator rights, into
  `%LOCALAPPDATA%\Programs\Morphwheel`, with an optional *Start with Windows* task; the uninstaller
  asks before deleting your settings, plugins and logs.
- **Themes:** light and dark follow Windows, with the system accent color; High Contrast is honored;
  animations follow the Windows *Animation effects* switch (`--motion on` or `off` forces them).
- **Translatable UI**, English first; Hebrew is the first language planned after this release.

### Security

- Every drop is accepted as a **copy**, never a move, so Explorer never deletes the source.
- Outputs are **new files**, created exclusively; nothing is overwritten or modified. Each
  source is fingerprinted before conversion and checked after it.
- Conversions run in **separate worker processes** with a time limit; a crashed or hung worker is
  replaced. Plugin code never runs in the app's own process.
- Morphwheel **refuses to run elevated**, and the installer refuses to install as administrator.
- A drag from a window of **lower integrity** (a sandboxed process) does not open the wheel.

### Known limitations

- One wheel for everything: the slots are fixed, and a slot that does not apply to the dragged
  files is disabled rather than hidden.
- Virtual files (a zip's contents, Outlook attachments) and browser downloads are not drag sources.
- Animated images and multi-page TIFFs are refused rather than flattened.
- Windows 11 is the supported platform; Windows 10 22H2 is best-effort.
- The release is unsigned until the code-signing application is approved; verify the installer
  with `SHA256SUMS.txt` from the release page.

[0.3.0]: https://github.com/MorphWheel/morphwheel/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/MorphWheel/morphwheel/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/MorphWheel/morphwheel/releases/tag/v0.1.0
