# Integration checklist (manual drag tests)

Real Explorer drags can't run in CI, because they need a live, interactive desktop. This checklist is run
by hand at the end of every sprint, and it grows as features land. Results go into the sprint report
(`docs/sprints/`).

## Before you start

- Use an **active, unlocked desktop session**. Over RDP, the session window must be open and in focus.
- Run the probe from a normal terminal, **not as administrator**:
  - From source: `.venv\Scripts\python.exe tools\drag_probe.py`
  - Frozen build (S3 and later): `packaging\output\dist\morphwheel\morphwheel.exe --debug`. Build it with the
    command in `packaging/pyinstaller/morphwheel.spec`. The frozen probe is no longer built; the probe runs from source.
- **Only drag throwaway copies.** Make a test folder, for example `C:\Temp\mw-test\`, with a few copied
  images. While Shift is held, Explorer's own default is *Move*. If a test fails before the overlay
  catches the drop, Explorer may move the file.
- Logs go to `%LOCALAPPDATA%\Morphwheel\logs\drag_probe-drag-*.log`. When you're done, say which
  tests you ran; the log holds the evidence.
- The probe needs to see Shift go down **after** the drag starts. Pressing Shift before the click
  range-selects files in Explorer.
- **Animations are off over RDP** (Windows' switch), so the fades and the appear animation never run there. Start
  the app with `--motion on` to force them for C28 and C29; the 60 fps check (C30) needs a local console.
- **S2 rows (C13 and up) use the app itself**, not the probe. Its log is
  `%LOCALAPPDATA%\Morphwheel\logs\morphwheel.log`; `--debug` adds the per-press lines the rows quote. The
  app has no tray yet: stop it with Ctrl+C in its terminal.

## Checklist

| ID | Test | Steps | Expected (what the log shows) | Since |
|---|---|---|---|---|
| C1 | Basic Shift-drag | Drag a file in the test folder, press Shift, drop on a slot (e.g. JPG) | `SHOW`, then `ENTER` within ~100 ms, `DROP slot:JPG → CopyAction`, `source intact` | S0 |
| C2 | Stationary cursor | As C1, but keep the mouse still for 2 s after pressing Shift | `ENTER` arrives without any `move` lines before it | S0 |
| C3 | Cancel on hub | As C1, but release over the center ("cancel") | `leave` / no `DROP` to a slot, file unchanged, overlay hides on release | S0 |
| C4 | Desktop as source *(spike test 4)* | Put a copy on the Desktop and Shift-drag it from there | `down … chain=Progman > SHELLDLL_DefView > …`, `source_ok=True`, overlay shows | S0 |
| C5 | Clipboard can't leak *(spike test 5)* | Select a file and press Ctrl+C. Then Shift-drag a **different** file and drop on a slot | `ENTER`/`DROP` list the **dragged** file, not the copied one | S0 |
| C6 | Title bar / tab drag *(spike test 6)* | Drag an Explorer window by its title bar or a tab while pressing Shift | `source_ok=False`, **no** `SHOW` | S0 |
| C7 | No Shift | Drag a file without Shift and drop it back in the same folder | No `SHOW` | S0 |
| C8 | Esc | Shift-drag until the overlay shows, then press Esc and release | `esc` logged, drag cancelled by Explorer, no `DROP`, file unchanged | S0 |
| C9 | Elevated window | Open PowerShell **as administrator**. Click into it and move or click the mouse. Then do C1 with that window open | Shows whether `down`/`up` lines still appear while the elevated window is in front (record the answer). The `FG` line, logged 300 ms after `SHOW`, names the foreground window and whether it is elevated. C1 still passes. | S0 |
| C10 | Multiple monitors *(if available)* | Do C1 on each monitor, including one with different scaling | `SHOW … screen=<that monitor>`, and the overlay is centered on the cursor | S0 |
| C11 | Local console timing | Do C1 and C2 **at the physical machine** (not over RDP) | Compare `ENTER` latency with the RDP numbers (9–51 ms in the spike) | S0 |
| C12 | Frozen build | Do C1 with `drag_probe.exe` | Same as C1 | S0 |
| C13 | Dev wheel: basic Shift-drag | Run the app from source: `.venv\Scripts\python.exe -m morphwheel --debug`. Drag a PNG copy, press Shift, drop on JPG | `morphwheel.log`: `press at … allowed=True`, `wheel shown`, `DragEnter: 1 url(s), plan ok`, `DropRequest: 1 file(s) -> jpeg`. The source file is unchanged (from S3 on, a JPG appears beside it: C23) | S2 |
| C14 | Dev wheel: timing (criterion 2) | C13, five times | From the log timestamps: `wheel shown` ≤ 50 ms after the Shift sample, `DragEnter` ≤ 100 ms after `wheel shown` (p95 of the five) | S2 |
| C15 | Hub repeats the target (C5) | C13, but hover JPG, then PNG, then the center before dropping | The hub reads `→ JPG`, then `Already this format` (PNG onto a PNG), then `Cancel` under the Fluent dismiss icon (RD-36); the hovered slot is highlighted | S2 |
| C16 | Leave the halo, reopen | C13, but move the pointer well outside the ring, then press Shift again | The wheel hides when the pointer leaves the ring (`hide: left_halo`), and a new press of Shift shows it again | S2 |
| C17 | Release over the hub | C13, but release over the center | The wheel hides at once (`hide: cancelled`), no `DropRequest`, file unchanged | S2 |
| C18 | Esc | C13, but press Esc before releasing | `Esc pressed`; Explorer cancels the drag, which reaches the wheel as a DragLeave with the button still down, so it hides with `hide: left_halo`; no `DropRequest` | S2 |
| C19 | Mixed drag | Drag a PNG and a JPG together onto JPG | Hub: `→ JPG` with `1 skipped`; `DropRequest: 2 file(s) -> jpeg` | S2 |
| C20 | Unsupported drag | Drag a `.txt` copy, press Shift | Every slot dimmed, hub `⊘ Not supported`, no slot accepts the drop, release does nothing | S2 |
| C21 | Elevated start, "Restart normally" | Start the app from an **administrator** terminal | The warning dialog appears. *Restart normally* starts a normal instance (`restarted without elevation` in the log, a new `Morphwheel … starting` line from the new process) and the elevated one quits. *Quit* exits with code 3. Record what happens if the restart fails (the "Couldn't start a normal instance" message) | S2 |
| C22 | Swapped mouse buttons | Settings → Bluetooth & devices → Mouse → switch the primary button. Do C13 with the (now primary) right button. Switch back | `raw input registered (swapped buttons: True)`, and C13 passes with the right button | S2 |
| C23 | A real conversion | C13 with a PNG copy dropped on JPG | `job <id>: 1 file(s) -> jpeg`, `… photo.png -> photo.jpg (<n> bytes, <ms> ms)`, `job <id> finished: success`. A `photo.jpg` sits beside the source, which is byte-for-byte unchanged (compare sizes and dates). A toast `✓ Converted to JPG` with `photo.jpg · <size> → <size>` appears bottom-right and fades after 6 s; hovering it pauses the fade | S3 |
| C24 | Mixed drag with a skip | Drag a PNG and a JPG together onto JPG | `job … 2 file(s) -> jpeg (1 skipped)`; one new JPG; the toast reads `✓ 1 file converted to JPG` with `1 skipped — already JPG` | S3 |
| C25 | Already compact | Drop a small, already-compressed JPG (quality ≤ 60) on Compress | `… failed with not_smaller`, `finished: already_compact`; no new file, no temp file left; toast `✓ Already compact` | S3 |
| C26 | Read-only folder | Copy a PNG into a folder you can't write to (for example `C:\Program Files\<any>`, or a folder with a deny ACE), drop it on JPG | `… -> photo.jpg (…, fallback folder)`; the JPG is in `Downloads\Morphwheel`; the toast says `Saved to Downloads\Morphwheel — the source folder is read-only` | S3 |
| C27 | HEIC with the opt-in engine | Without the engine, drag a `.heic`: every slot dimmed, hub `Needs HEIC support`. Run `morphwheel --install-heic`, restart the app, drag it again onto JPG | First: `missing engines: heic` at start-up and `plan not_supported`. After the install: `HEIC engine installed in …`, the restarted app logs `missing engines: none`, and the conversion runs like C23 | S3 |
| C28 | Drop during the appear animation (M2 #1) | Start the app with `--motion on`. Shift-drag a PNG copy and drop it on JPG **at once**, within the 167 ms appear animation (press Shift and release in one motion) | `wheel shown … motion on`, `DragEnter`, `DropRequest … -> jpeg`, `hide: dropped`; the JPG is created and the source is unchanged. The floor catches from the first frame: nothing falls through to Explorer | S4 |
| C29 | After the fade, nothing catches (M2 #9) | With `--motion on`: open the wheel, move out of the halo so it fades (`hide: left_halo`), move back to where the wheel was and release there, over the same Explorer folder | No `DragEnter` and no `DropRequest` after `hide: left_halo`; Explorer handles the release itself (a drop in the source folder does nothing). Esc instead of releasing is the safe variant | S4 |
| C30 | Motion and look | On a **local console** (not RDP), `--motion auto`: open the wheel, hover slots, open More (hover NW for 250 ms), drop; repeat in Light and in Dark, and once with S and L from `apply_size` (S5 settings; until then `--debug` only) | Appear: scale 0.94 → 1 with a fade-in; labels replace the skeleton at DragEnter; the hovered slot turns accent and stands 4 px proud, the hub repeats `→ JPG`; the arc grows outward; the dropped slot flashes, then the wheel shrinks and fades; a release over the hub fades at once. No stutter in Explorer's drag image (M2 #6). Over RDP (`motion off`) every change is instant and nothing moves | S4 |
| C31 | High Contrast and a scheme switch | Turn on a Windows High Contrast theme, open the wheel; turn it off, switch Light ↔ Dark in Settings, open the wheel again | High Contrast: opaque disc, 2 px borders, system colors, no shadow (`theme high_contrast`). After the switch the next wheel logs the new `theme` and uses the other token set | S4 |
| C32 | Toast buttons without focus (M2 #7) | Put the cursor in Explorer's search box, drop a PNG copy on JPG, wait for the toast, click **Show in folder**, then drop another copy and click **Undo**; with two monitors, drop on the second one | The toast appears bottom-right of the monitor of the drop, above the taskbar; the search box keeps the caret and Explorer stays the active window while the buttons work. Show in folder opens the output's folder with the file selected (`reveal photo.jpg: ok`); Undo sends the JPG to the Recycle Bin (`undo … recycled`) and the toast becomes `Moved to Recycle Bin`. ✕ closes a toast; a click on its text does not | S5 |
| C33 | The working toast | Drop 12 PNG copies on WebP; then drop one large PNG (≥ 20 MP) on AVIF | The batch shows `Converting 12 files to WebP…` with a bar and `n / 12` at once; the single file shows `Converting <name> to AVIF…` only if it runs longer than a second, and never for a quick file. ✕ on the batch toast hides it for good: later progress shows nothing, the result does. With `--motion on`: toasts rise 12 px while fading in and fade out; over RDP they appear and vanish at once, and the batch shows `n / 12` as text with no bar | S5 |
| C34 | The tray icon | Start the app; hover the tray icon; right-click it; choose Pause, drop a file, choose Pause again; drop 12 PNG copies on WebP and watch the icon; run the tampering plugin case (C24) and click the icon; choose Open log folder; switch Windows' mode (Settings → Personalization → Colors → "Choose your mode") and drop a file; choose Quit | The icon is a white wheel on a dark taskbar (near-black on a light one) with the tooltip `Morphwheel: drag a file, then press Shift` (the key follows the setting). Paused: a dimmed wheel with ‖, tooltip `Morphwheel is paused`, no wheel on a Shift-drag (`paused` in the log), and `paused = true` in `settings.toml`. Working: a bright arc walks around the ring at 8 fps (over RDP: a fixed dot), tooltip `Converting n / 12…`. After the tampering case: a red dot, tooltip `1 problem — click for details`; a left click opens the details and clears the dot. Open log folder opens `%LOCALAPPDATA%\Morphwheel\logs` in Explorer. After the mode switch the next icon repaint uses the other ink. Quit removes the icon at once (no ghost icon until the mouse passes over it) | S5 |
| C35 | The settings window | Tray → Settings… (no trigger-key row since RD-55; Shift is the only key): pick Small, open the wheel; drag the JPG quality slider while watching `settings.toml`; type 1600 in Longest side and press Tab; switch Windows to Hebrew display language later (S5 file 8) for the mirror check; press Esc; open it again from the tray while a wheel is up (Shift-drag, then click the tray with the other hand) | A normal window with focus and the native Windows 11 style; the tray tooltip says `Ctrl-drag` at once and the wheel opens on Ctrl; the wheel is smaller on its next show (U4, RD-16); the file changes once per slider gesture, not per pixel; the spin box commits on Tab; Esc hides the window and the tray brings the same one back; while a drag is in progress nothing opens (`settings window not opened: a drag is in progress`) | S5 |
| C36 | First run (M2 #8) | Delete `%APPDATA%\Morphwheel\settings.toml`, start the app and wait a second; with the bubble up, Shift-drag a PNG copy near the bottom-right corner and drop it on JPG; delete the file again, restart, click **How to use** on the bubble; delete, restart, click **Got it**; delete, restart, quit from the tray with the bubble up, start again | The bubble appears bottom-right above the taskbar, never taking focus, with the accent stripe: `Morphwheel is running` / `Start dragging an image in File Explorer, press Shift, and drop it on a format.`, a line saying where the icon is, the update line, and two buttons (RD-57). The wheel opens above it and the drop lands; the bubble fades and only the result toast remains. **How to use** opens the help window, in front (a click on a no-activate window must still bring it forward). After Got it, How to use or a drop the bubble never returns (`onboarding_done = true` in the file); after a quit with the bubble up it does. Check the glyph before the title renders as a ring, not an emoji | S5 |
| C37 | HEIC support in the app (A6) | With no engine installed (delete `%LOCALAPPDATA%\Morphwheel\engines\heic` if present; the dev venv must not have pillow-heif importable: run the frozen build), Shift-drag a `.heic` copy; after the wheel hides, click **Install** on the toast, read the consent, press Return, then click **Install**; wait; Shift-drag the `.heic` again onto JPG; open Settings → Conversion, click **Remove**; drop a partial batch (C24) and click **Details**; tray → About | The hub says `Needs HEIC support`; the toast `HEIC support isn't installed.` with the size appears once per run; Return on the consent cancels (Cancel is the default); Install starts `Installing HEIC support…` after a second (not for a fast download), then `HEIC support installed`; the next `.heic` drag converts without a restart (`catalog refreshed: missing engines none`); the Conversion page says Installed with a Remove button; Remove says `HEIC support removed` (with `The files still in use go at the next start.` right after a HEIC conversion); Details opens a plain window with the whole list, Copy copies it, Esc closes it; About opens the settings on About. The consent and the Details window come to the front from a toast click | S5 |
| C38 | Start with Windows and one instance | On the frozen build: turn the General page's toggle on, read `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` in `regedit`; sign out and in; in Task Manager → Startup apps, disable Morphwheel, open the settings; turn the toggle on again; turn it off. Then start `morphwheel.exe` a second time while it runs; from a second user session (if available) start it too. Run the elevated case (C21) and watch the restarted instance | The Run value holds the quoted exe path; the app is in the tray after the sign-in; after Task Manager's Disable the toggle reads off, turning it on clears the Disable (Task Manager says Enabled) and the value is rewritten; off deletes the value. A second start shows no second tray icon and opens (or brings forward) the settings of the running one; `already running: asked it to open the settings (True)` in the second start's log. Another session gets its own instance. After "Restart normally" exactly one instance runs | S5 |
| C39 | A right-to-left language (D3a) | Compile a Hebrew catalog (`.venv\Scripts\python.exe tools\translations.py update he`, translate a few strings in the `.ts`, then `release`), build so the `.qm` is bundled, set `language = "he"` and `onboarding_done = false` in `settings.toml`, start the app; open the settings from the tray, convert a file, open the HEIC consent, read the tray menu, drag a file. Then remove the setting and start again | The settings window, the toasts, the bubble, the dialogs and the tray menu are mirrored, with the translated strings in Hebrew and Latin file names at the right edge under the title; Qt's Cancel reads ביטול; the wheel is unchanged (slots in their places); the log says `language: he (right-to-left)`. Without the setting, on an English Windows, everything is English and left-to-right even though the catalog is there | S5 |
| C42 | Install, autostart, Launch, upgrade (S7 file 2) | Quit Morphwheel in every session (check Task Manager for `morphwheel-worker.exe`). Run `morphwheel-<version>-setup.exe`: no UAC prompt; the folder offered is `%LOCALAPPDATA%\Programs\Morphwheel`; the "Automatically start Morphwheel" box is unchecked. Tick it, finish with "Launch" ticked. Then start the app and run the installer again while it runs. Then right-click the installer, "Run as administrator" | The app starts in the tray as you (Task Manager: not elevated). `HKCU\...\Run\Morphwheel` holds the exe path, quoted only if the path has a space; Settings shows "Start with Windows" on. The second run says Morphwheel is running and offers Retry/Cancel (quit from the tray, Retry: it upgrades in place, the box is pre-ticked from the registry). The elevated run is refused with a message and installs nothing | S7 |
| C43 | Uninstall (S7 file 2) | With a plugin under `%APPDATA%\Morphwheel\plugins\` and a file in `Downloads\Morphwheel\`, uninstall from Settings > Apps while the app is quit. Answer No to the data question. Reinstall, uninstall again, answer Yes | After No: the app folder, the Start menu entry and the Run value are gone; `%APPDATA%\Morphwheel` (settings, the plugin) and `%LOCALAPPDATA%\Morphwheel` stay. After Yes: both folders are gone; `Downloads\Morphwheel\` and its file stay | S7 |
| C41 | The folder rule on the frozen build (RD-28) | On the frozen build, put a plugin in `plugins\x.utils\` whose `plugin.toml` says `entry = "utils:Converter"` beside a `utils.py` with a converter; Refresh list, enable it through the prompt, Shift-drag a PNG onto its target. Then rename the module and the entry to `x_utils` and repeat | The first conversion fails with a plugin error whose detail says `'utils' resolves outside the plugin's folder` (the frozen app bundles a module of that name ahead of any plugin folder); the renamed plugin converts. The log holds both outcomes | S6 |
| C44 | The wheel's Fluent icons (RD-36) | On the frozen build, drag a JPG with Shift and look at the wheel in Light, in Dark, and in a High Contrast theme, at sizes S, M and L (Settings → General), and once at 150 % scaling if a monitor allows. Hover Compress, PDF and More, then the hub; drag a `.mp4` once. | Compress, PDF and More show a small icon centred above their label, and the hub shows the dismiss icon above `Cancel`. Each icon has its label's color: dimmed with it on the `.mp4`, the accent's text color on hover, the system text color in High Contrast. No icon is clipped, blurred or overlaps its label, and no other slot moved. | S7 carry-over |
| C45 | One-click update (RD-45) | Needs two builds: install v0.2.0, then publish (or serve as a draft the maintainer tests with) a newer signed release. Wait 2 minutes after the start, or click About → Check for updates. Click *Update* on the toast. | A toast "Morphwheel X is available" and the tray item "Update to X…"; *Update* shows "Downloading…", Setup's progress window appears without questions, Morphwheel quits and starts again as X (Settings → About shows it); Start with Windows is as it was; the log says `update downloaded and verified` | S8 |
| C46 | Updates while busy, skipped, refused (RD-45) | Click *Update* while dragging (Shift held over the wheel) and while a 30-file batch converts; *Skip this version* on another offer; a release whose `.sig` is missing or from another key | The update starts only after the drop or the batch; a skipped version is never offered again (a later one is); a release without a valid signature is never offered and the log says why | S8 |
| C47 | The update switch and privacy (RD-43) | Turn off Settings → General → Updates and run for a day (or check the log after a start); watch the traffic with Resource Monitor | No request while off; while on, one HTTPS request to `api.github.com` a day and nothing else until *Update* | S8 |
| C48 | Theme and Animations (RD-48) | On the installed build: Settings → General → Appearance. Set *Theme* to the opposite of Windows' mode, then open the wheel and drop a PNG copy on JPG; set it back to *Follow Windows* and switch Windows' own mode once. Over RDP, set *Animations* to *On* and open the wheel, then *Off*, then *Follow Windows* | The Settings window turns at once; the next wheel and the result toast use the pinned scheme (`theme light`/`theme dark` in the log); after *Follow Windows* they follow Windows' switch again. The tray icon follows the taskbar, not the theme. *On*: the wheel scales in and the toast rises (`motion on`); *Off* and *Follow Windows* over RDP: instant (`motion off`). No restart needed for either | S8 |
| C49 | The new mark (RD-49) | On the installed build: look at the taskbar button, the Start menu entry, the installer's own icon, the Settings window's title bar and its About page, at 100 % and 150 % scaling if a monitor allows; then the tray icon on a dark and a light taskbar while idle, during a 12-file conversion (Animations *On*), paused, and with an unread alert | The lifted-slot wheel everywhere: four slots at taskbar sizes, eight from 32 px, nothing clipped, never the old ring. The tray: four slots in white (dark taskbar) or near-black (light), the north-east one longer; working turns it, a bright slot sweeping round; paused dims it with ‖; an alert adds the red badge | S8 |
| C50 | The new look (RD-50) | On the installed build, in Light and in Dark: open the wheel over a file and hover a slot; convert one file and then 12; open Settings → General, change the size with the mouse and with Tab and the arrows, flip both switches with the mouse and with Space; open About; trigger the HEIC offer and press Esc, then Return | Rounded slots and a soft shadow; the hub reads `name` over `PNG · 1 file`; toasts with a badge, the first button filled and readable, no gap under the title; the preview grows and shrinks with the picker, one save per change; the switches read On and Off; the dialog's Cancel is filled and both Esc and Return cancel. High Contrast: system colours, outlines, nothing tinted | S8 |
| C51 | Motion and the drag (RD-51) | With Settings → Appearance → Animations *On* (over RDP) and once on a local console with *Follow Windows*, `--debug`: open the wheel, sweep the pointer across five or six slots for a few seconds, open More, then drop a PNG copy on JPG; convert 12 files; in Settings flip a switch, change the size, change pages | The wheel pops in, each slot springs out and back, a quick sweep never jerks, More unfolds; Explorer's drag image keeps up. The log's `wheel hidden (fade …): N frames painted, mean … ms, max … ms` reads a mean under 4 ms and a max under 16 ms; `DropRequest … handled … ms` under 5 ms; the JPG is created. Toasts rise and the stack glides; the bar slides. The knob slides, the size card slides, a page rises in. *Off*: all of it instant | S8 |
| C52 | Glass (RD-52) | On the installed build, over RDP and, if you can, on a local console: open Settings over a colourful window or wallpaper; convert a file so the result toast shows over something busy; switch Theme between Light and Dark; then turn off Settings → Personalization → Colors → *Transparency effects* and open them again; then a High Contrast theme | Settings: the background is Mica (tinted by the wallpaper; over RDP possibly a plain colour), the cards a shade lighter, text crisp, nothing see-through or black. Toasts: what's behind them shows blurred under the tint, rounded corners. The Light/Dark switch changes the Mica too. With transparency off, or in High Contrast: solid, exactly the file-15 look | S8 |
| C53 | The redesigned wheel (RD-56) | On a build with S9, in Light and in Dark, sizes S, M and L, with no plugin enabled: Shift-drag a PNG; rest on the gap, then hover JPG, PNG, Compress and the centre; drag 12 mixed files onto JPG; drag a `.docx`; then enable a plugin and open More | Seven slots and no dead one (north-west is bare disc; with a plugin, More appears there); PNG is outlined, its label readable; the hovered slot's label is easy to read; the hub shows `PNG` over `1 file`, then `JPG`; under the wheel a pill reads the file's name, `Convert to JPG`, `Already PNG`, `Compress`, `Drop here to cancel`, `Convert to JPG · 2 skipped`, `Not a supported format` (`Unknown format` up to 0.3.0, and still for a `.txt`; S16); nothing is cut at M and L; the More arc doesn't cover the caption; the drag image doesn't hide both the hub and the caption | S9 |
| C54 | Help, the paused note and the tray's last result (RD-57) | On a build with S10: right-click the tray icon and choose **How to use**; read it in Light, Dark and one High Contrast theme; press Esc; open it again from Settings, About; try to open it from the tray with the keyboard while nothing is dragged (Win+B, Enter on the icon's menu). Convert a PNG, wait for the toast to go, then use **Show last result** and **Undo last conversion** from the tray menu. Choose **Pause Morphwheel**, quit, start again | The help window shows three pictures (a file under the pointer, a Shift key, a wheel with one slot lit) with their captions, readable in every theme, and closes on Esc; one window, brought back, never two. Before any conversion the two tray items are greyed. After one, Show opens the folder with the new file selected and Undo sends it to the Recycle Bin, then both are greyed. After the paused start a note says `Morphwheel is paused` with **Resume**; Resume clears the tray's paused mark and the wheel opens again | S10 |
| C55 | The new mark (RD-58) | On a build with S11, installed: look at the Start menu entry, the taskbar button and title bar of the Settings window, Settings' About page, the installer's own icon and *Installed apps*; then the tray icon on a dark and on a light taskbar, normal, paused, during a batch of 20 files (animations on, then off) and after a critical alert | Everywhere the same coral tile with the white and dark half discs, sharp at every size, never the old dark wheel (Windows may cache the old icon until the next sign-in). The tray shows the two halves in white (dark taskbar) or near-black (light), the lower one lighter; paused dims it under two bars; working turns it, or shows a dot with animations off; an alert adds the red badge | S11 |
| C56 | The installer's three pages and the S12 fixes (RD-59) | Build the installer with S12 and run it on a PC without Morphwheel; then on one that has it. In the app: open the HEIC consent, Tab to **Install**, press Enter; cause a failed conversion (a renamed text file as `.png`); open Settings at 150 % scaling on a 1366 by 768 screen; pause and resume from the tray | Setup opens on one page titled `Install Morphwheel` with the coral mark in its header and one check box (*start with Windows*); its button reads **Install**; no licence, folder or ready page; the finish page shows the coral panel, `Morphwheel is installed`, how to use it, and the Launch check box. An upgrade keeps the previous start-with-Windows choice. Enter on the focused **Install** starts the download. The failure toast's badge is `!`, its text ends with what to do, and the ✕ is easy to hit. Settings fits the screen and scrolls. The tray item reads **Pause Morphwheel**, then **Resume Morphwheel** | S12 |
| C57 | The redesigned toasts (RD-60) | On a build with S15, in Light and in Dark, with Settings → Appearance → Animations *On* (over RDP) and then *Off*: convert one file. The toast rises and fades in; the ring around ✕ empties in 6 s; rest the pointer on the toast and move it away. Click **Undo**, wait 10 s; click **Undo** again, then **Keep it**; click **Undo** again, then **Move to Recycle Bin**. Convert 12 files and watch the working toast. Convert a broken image and open **Details**. Show three toasts and close the lowest. Repeat the single conversion in one High Contrast theme. | The primary button is a coral pill with dark text; badges are sharp at 100 % and 150 %; the ring stops under the pointer and goes on after; the question appears inside the same toast, the focus stays in Explorer, nothing is recycled until **Move to Recycle Bin**, and an unanswered question returns to the result; the leaving toast sinks and fades and the others glide down; the working ring turns (a still arc with Animations *Off*, where everything is instant but the ring still empties smoothly, RD-64); Details lists the whole path and a technical line; High Contrast shows outlines and no coral | | |
| C40 | The Plugins page and the trust prompt (S6) | Copy `examples/sample_plugin` into `%APPDATA%\Morphwheel\plugins\sample_plugin\`, open Settings → Plugins, click Refresh list. Tick the row: press Return, then Esc. Tick again, click Enable. Shift-drag a PNG. Copy a second plugin, Refresh list, drag one row above the other with the mouse; then Alt+Down on the current row. Untick a row. Click Open plugins folder. Put a folder with no `plugin.toml` in, and a junction to another folder (`mklink /J`), Refresh list. With a Hebrew catalog in effect (C39), open the page | The row appears unchecked after Refresh list. The prompt names the plugin and its folder; Return does nothing (Cancel is the default), Esc closes it and the row stays unchecked; after Enable the row is checked, `settings.toml` holds `enabled`, and the target is in the More arc at the next drag. After the mouse drag the arc order follows at the next drag and `settings.toml` holds `order`; Alt+Down moves the row and writes once. Unticking shows no prompt and the target leaves the arc. Explorer opens the plugins folder. The folder without a manifest and the junction are listed under the broken folders with their reasons; neither is enableable. The page mirrors: check boxes and buttons on the right, rows in Hebrew, Latin names kept as runs | S6 |
| C58 | The wheel for images and for PDFs (S18, RD-70) | On a build with S18: Shift-drag one PNG and look at the wheel; open More. Drop it on **PDF**. Shift-drag one PDF of several pages; drop it on **JPG**. Shift-drag a PDF of one page; drop it on **PNG**. Shift-drag a PDF with a PNG together | Images: JPG, PNG, WebP, AVIF, Compress, PDF and Combine (dimmed for one file: it needs two); ICO is the first item in More. The PDF appears beside the image and opens with one page. A PDF shows JPG, PNG and Combine only, with the caption "Save the pages as JPG"; several pages give a new folder beside the PDF and the toast "N pages saved as JPG · In the new folder …"; one page gives one image beside it. The mixed drag offers Combine and PDF (the images become PDFs, the PDFs are skipped, RD-67c). Undo on the folder's toast moves the folder to the Recycle Bin, and Restore there brings it back whole | S18 |
| C59 | The Combine window after a real drop (S18, DC-9) | Select `scan10.png`, `scan2.png` and a PDF of three pages; Shift-drag them and drop on **Combine**. Watch where the window opens and whether it has the focus. Reorder with the mouse, with **Move up** and **Move down**, and with Alt+Up and Alt+Down. Tab to **Cancel** and press Enter. Drop again, press Esc. Drop again, close with the ✕. Drop again and press Enter on the list. Drop a fourth time and, with the window open, drop two other files on Combine. Repeat one drop in Dark, in a High Contrast theme, and at 150 % | Nothing appears while the drag is alive; the window opens after the wheel is gone, in front of Explorer and with the keyboard focus in the list (**if it opens behind Explorer or without focus, note it**: Windows may refuse the foreground to a window opened after a drop). Rows are in name order (`scan2` before `scan10`), each with its first page; the PDF's row says "3 pages". Cancel, Esc and ✕ make no file and show no toast. Enter on the list makes one PDF beside the first file, named after it with "(combined)", pages in the order shown; the toast says "Combined into one PDF" with the file count. The second drop replaces the rows of the first. No tooltip anywhere | S18 |
| C60 | The page resolution and the limits (S18, RD-70) | Settings → the PDF section: set the page resolution to 300 dpi, then convert a PDF's pages to PNG and read an image's size and its dpi in Properties → Details. Set 50, then type 5000. Convert a 60-megapixel photo to AVIF and to WebP, and combine about 300 phone photos | The images are twice as wide as at 150 dpi and declare 300 dpi; the field keeps 50 to 600. The large conversions either finish or fail with a toast and leave no file and an unchanged original; the app and later conversions keep working (**note any that failed**: the worker's memory ceiling is 4 GB, and photos up to 108 megapixels passed under it, see `docs/sprints/S18.md`) | S18 |
| C61 | Word, Excel and PowerPoint to PDF with Office (S19, RD-71) | On a build with S19 and Office closed: Settings → Formats, read the Office row. Shift-drag a real `.docx`, then an `.xlsx`, then a `.pptx` of your own (throwaway copies) and drop each on **PDF**. Then select three `.docx` together and drop them on **PDF**. Open Task Manager during and after | The row reads "Found" (with only some of the apps it lists them: "Found: Word, PowerPoint"). Each PDF appears beside its file with the document's layout, in a few seconds; the original is unchanged. No Office window appears at any time, and no `WINWORD.EXE`, `EXCEL.EXE` or `POWERPNT.EXE` remains a few seconds after the toast. None of the files appears in Office's recent files (File → Open → Recent) | S19 |
| C62 | Without Office (S19) | On a PC (or VM) without Microsoft Office: Settings → Formats; Shift-drag a `.docx` | The row reads "Not found". The wheel's PDF slice is dimmed and its caption says it needs Microsoft Office; dropping on it does nothing | S19 |
| C63 | Your own PowerPoint stays yours (S19) | Open PowerPoint with a presentation of your own and leave it open. Shift-drag a `.pptx` and drop it on **PDF**. Close PowerPoint and drop it again | The first drop makes no file; the toast says "PowerPoint is open. Close it, then try again" and your PowerPoint is untouched. The second drop makes the PDF | S19 |
| C64 | A document you open while a conversion runs (S19, the hand-back) | Drop a large `.docx` (many pages) on **PDF** and, while it converts, double-click another `.docx` of yours in Explorer. Type in it. Wait for the toast, then close Word yourself | Your document opens in a normal Word window, usable, with your macros and alerts as usual; it stays open after Morphwheel's PDF is made, and closing it works as always (it asks to save). **Note if Word closed by itself or showed nothing** | S19 |

## Scripted run (synthetic, S0-2)

`tools/drag_driver.py` drives rows C1–C8 and C12 with injected input (`SendInput`) against the real
Explorer and OLE drag loop, while the probe logs. `tools/uia_helper.ps1` finds the file icons through
UI Automation and checks every press point first. Results are **synthetic**: they say nothing about
hand timing, the physical console (C11) or the UAC prompt (C9), and they don't close the 👤 rows.

Run it with the RDP window visible and your hands off the mouse and keyboard for about a minute:

```bash
.venv\Scripts\python.exe tools\drag_driver.py --dry-run
.venv\Scripts\python.exe tools\drag_driver.py
```

Its results land next to the probe logs as `drag_driver-*.json`. It refuses to start unless the
desktop is reachable, stops at the first failure, and only ever releases the mouse button over the
probe's wheel or over its own window's item list; anything else is cancelled with Esc first.

**2026-10-28, RDP, one monitor at 200 %, Windows 11 25H2.** One clean run, no retries, every
row's files unchanged (sha256), source probe then the frozen build:

| Row | Result | Evidence |
|---|---|---|
| C8 | ✅ synthetic | `esc` logged, `DragLeave (button down)`: Esc cancels the OLE drag, no `DROP` |
| C1 | ✅ synthetic | `ENTER` 12 ms after `SHOW`; `DROP slot:Compress → CopyAction`; `source intact` |
| C2 | ✅ synthetic | `ENTER` 12 ms after `SHOW` with no movement for 2 s |
| C3 | ✅ synthetic | release over the hub: no `DROP`, overlay hid on release |
| C5 | ✅ synthetic | after Ctrl+C on another file, `ENTER`/`DROP` list the dragged file only |
| C7 | ✅ synthetic | threshold crossed, no `SHOW` without Shift |
| C6 | ✅ synthetic | title-bar press: `source_ok=False` (`TITLE_BAR_SCAFFOLDING_WINDOW_CLASS`), no `SHOW` |
| C12 | ✅ synthetic | frozen `drag_probe.exe`: `ENTER` 59 ms after `SHOW`; `DROP slot:Compress → CopyAction` |
| C4 | not run | UI Automation on this machine exposes no desktop icons, so the press point can't be verified. 👤 |
| C9 | 👤 | needs the UAC prompt |
| C10 | n/a | one monitor |
| C11 | 👤 | the physical console |

The drops aim at the Compress slot (south) rather than JPG: at 200 % the JPG point sits above the
item list, over Explorer's command bar, and an echoed RDP cursor position there at press time could
have clicked a toolbar button. `SHOW` comes about 550 ms after the press because the script holds
still before pressing Shift; that number says nothing about the app.

## Scripted run against the app (synthetic, S2)

`tools/wheel_driver.py` reuses the driver's machinery but starts the app itself
(`python -m morphwheel --debug`) and reads `morphwheel.log`. It drives rows C13–C20 and, since
2026-11-26, C23; C21 (UAC) and C22 (the mouse-button setting) stay by hand.

Since S3 the drops convert for real, so the driver also reads the engine's lines: C13 and C14 check
the Compress job (`success` or `already_compact`), C19 the WebP job (`2 file(s) -> webp (1 skipped)`,
`success`). **C23** drops `mw-test-a.png` on JPG (north) and checks the job line, the output line,
`job … finished: success`, a success toast, and the file itself: new beside the source (not left by
an earlier run), the logged size, a real JPEG, and the source's sha256 unchanged. JPG sits north, over
the command bar when the item is in the first row, so the wheel is opened low enough in the item
list for the JPG point to be inside it, and the run stops with Esc if it isn't. Outputs are left in
`%TEMP%\morphwheel-dragtest` and listed as `outputs_created` in the results; empty that folder by
hand after a few runs, or later rows can scroll out of view and stop the run. The checks run offline
in `tests/qt/test_wheel_driver.py` against the lines the dispatcher and the toast manager really
write, each with a negative control.

```bash
.venv\Scripts\python.exe tools\wheel_driver.py --dry-run
.venv\Scripts\python.exe tools\wheel_driver.py --rows C23
.venv\Scripts\python.exe tools\wheel_driver.py
```

**2026-10-29, RDP, one monitor at 200 %, Windows 11 25H2.** One clean run after a fix to the driver
itself (after Esc the wheel is already hidden, so the release goes over the item list). Every row's
files unchanged (sha256). The drops aim at Compress (south) and WebP (east) for the same RDP reason
as the S0 run:

| Row | Result | Evidence |
|---|---|---|
| C18 | ✅ synthetic | `Esc pressed`; Explorer's DragLeave arrived with the button down → `hide: left_halo`; no `DropRequest` |
| C13 | ✅ synthetic | `wheel shown` → `DragEnter: 1 url(s), plan ok` 10 ms later → `hover: slot:s hub=target compress` → `DropRequest: 1 file(s) -> compress, handled 0.6 ms after the drop` → `hide: dropped` |
| C14 | ✅ synthetic | six wheels: shown 1.9–8.1 ms after the Shift key went down (the poller samples every 8 ms); five DragEnters 10–15 ms after `wheel shown` (p95 15 ms). Criterion 2: ≤ 50 ms and ≤ 100 ms |
| C15 | ✅ synthetic | `hover: slot:n hub=target jpeg`, `hover: slot:ne hub=disabled png`, `hover: hub hub=cancel` |
| C16 | ✅ synthetic | outside the ring: `hide: left_halo`; Shift again: a second `wheel shown`; no `DropRequest` |
| C17 | ✅ synthetic | release over the hub: `hide: cancelled`, no `DropRequest` |
| C19 | ✅ synthetic | PNG + WebP onto WebP: `DragEnter: 2 url(s)`, `hub=target webp`, `DropRequest: 2 file(s) -> webp` (the WebP is skipped in the plan) |
| C20 | ✅ synthetic | a `.txt`: `DragEnter: 1 url(s), plan not_supported`, `hover: slot:s hub=not_supported -`, no `DropRequest`, hid on release |
| C21 | 👤 | needs the UAC prompt |
| C22 | 👤 | changes a system setting |

**2026-11-30, the installed 0.2.0 (`MORPHWHEEL_EXE`), RDP, one monitor at 175 %, trigger Ctrl+Shift.**
The driver now presses the trigger key from the settings and can start a built exe. Rows passed
across three runs (two stopped early when the RDP echo moved the pointer mid-drag: once a drop
became a hub cancel, once the wheel hid; no file was touched either time). Every row's files
unchanged (sha256); `motion off`, `theme dark`.

| Row | Result | Evidence |
|---|---|---|
| C18 | ❌ with Ctrl+Shift held; ✅ synthetic after letting go | Esc with the trigger held is Ctrl+Shift+Esc: Windows opened Task Manager, the app logged no `Esc pressed`, the drag went on. With the trigger let go first: `hide: left_halo`, then Esc cancels the drag, no `DropRequest`. Open for a decision |
| C13 | ✅ synthetic | `DragEnter: 1 url(s), plan ok` 12 ms after `wheel shown`; `DropRequest: 1 file(s) -> compress, handled 0.4 ms after the drop`; `job … finished: success` |
| C14 | ✅ synthetic | five wheels: shown 5.6–13.3 ms after the keys went down; four DragEnters 10–15 ms after `wheel shown`; drops handled in 0.3–0.4 ms; `wheel hidden … mean 2.9 ms, max 5.0 ms` |
| C15 | ✅ synthetic | `hover: slot:n hub=target jpeg`, `hover: slot:ne hub=disabled png`, `hover: hub hub=cancel` |
| C16 | ✅ synthetic | outside the ring, then the trigger again: a second `wheel shown`; no `DropRequest` |
| C17 | ✅ synthetic | release over the hub: `hide: cancelled`, no `DropRequest` |
| C19 | ✅ synthetic | PNG + WebP onto WebP: one new `mw-test-a.webp` |
| C20 | ✅ synthetic | a `.txt`: `plan not_supported`, `hub=not_supported`, no `DropRequest` |
| C23 | ✅ synthetic (the toast by its log line only) | `job … 1 file(s) -> jpeg (0 skipped)`, `mw-test-a.png -> mw-test-a.jpg (694 bytes, 3 ms)`, `finished: success`, `toast: success`; the output opens as a 64×64 JPEG; the source unchanged (sha256). The toast's look and its 6 s fade were not seen |

Also on the installed build, without input: `morphwheel.exe --worker-check` OK; a close request
logs `Windows asked Morphwheel to close; quitting` and both workers end; Windows lists
Morphwheel 0.2.0 per-user with a Start menu entry and no Run value (Start with Windows is off).


Two RDP facts the driver works around, and anyone scripting drags over RDP should know:
the client echoes earlier cursor positions back to the server for a while after injected moves
(a `GetCursorPos` read can jump back to where the cursor was), and a press that lands on an item's
padding starts a rubber-band selection, not a drag, so no DragEnter ever arrives.

## Automated checks (no desktop needed)

| ID | Check | Since |
|---|---|---|
| A1 | `force_copy` matrix: 126 combinations, never Move (`tests/unit/test_drop_guard.py`) | S0 |
| A2 | `drag_probe.py measure`: frozen cold start, memory, Qt modules in workers | S0 |
| A3 | Defender scan of the frozen build (`MpCmdRun -Scan -ScanType 3`) | S0 |
| A4 | `morphwheel.exe --worker-check` on the frozen build: every worker reports `morphwheel-worker.exe` and `qt_loaded=False` (A5a), and `wheel icons: OK` (RD-36) | S3 |
| A5 | `pytest -m integration`: real worker processes, crash and timeout, the tampering plugin, a deny-ACE folder | S3 |

**2026-12-05, the installed 0.4.0 trial build (`MORPHWHEEL_EXE`), RDP, trigger Shift.**
A local build of the working tree (S16 to S20), installed silently over 0.3.0 (exit 0; Windows
lists 0.4.0). `--worker-check` on the installed copy passes, Office conversion included. One full
run, every row passed, every row's files unchanged (sha256).

| Row | Result | Evidence |
|---|---|---|
| C18 | ✅ synthetic | Esc with Shift held: `hide: left_halo` |
| C13 | ✅ synthetic | `DropRequest: 1 file(s) -> compress, handled 0.3 ms after the drop`; `success`; DragEnter 13 ms after `wheel shown` |
| C14 | ✅ synthetic | five wheels: shown 1.8–15.8 ms after Shift; DragEnters 12–14 ms after `wheel shown`; drops handled in 0.3–0.8 ms |
| C15, C16, C17 | ✅ synthetic | |
| C19, C20 | ✅ synthetic | |
| C23 | ✅ synthetic | `mw-test-a.jpg`, 694 bytes, 3 ms |

Still by hand on this build: C57 to C64.

**2026-12-05, the macro canary (spike doc §5), Office 365 on this PC.** `canary.docm` and
`canary.xlsm` were made in Word's and Excel's own editors: an open-event macro that writes
`%TEMP%\mw-canary.txt`. `test_a_macro_never_runs` with `MORPHWHEEL_CANARY_DIR` set: **both pass**.
The control (plain automation, macros on) ran each macro and wrote the marker. Morphwheel's
conversion of the same copy left no marker. The whole Office suite then passed with real Office (12 of 12),
and no `WINWORD.EXE`, `EXCEL.EXE` or `POWERPNT.EXE` was left. Two things seen on the way:

- The control's Excel stayed running after `Quit` once it had run the macro. The control now runs
  in a kill-on-close job, as `make_pptx` already did.
- An empty workbook fails with "We didn't find anything to print", which Morphwheel reports as a
  general conversion failure. The canary now has text in A1.

Rows C57 to C61, C63 and C64 still need real Explorer drags by Yuval. C62 needs a PC without
Office: not run.

**2026-12-05, C57 to C64 on the installed 0.4.0 trial build, with a stand-in drag source.**
File Explorer itself wasn't the source. A small test window listed throwaway files and dragged them
as files. It offered Copy, Move and Link like Explorer, and later Copy only. The installed app ran
with `--any-source --debug`. The gesture was sent with SendInput: press, Shift, release on a
slice. Everything after the drag source is the real app. So these rows don't prove Explorer as the
source, and C13 to C20 still cover that.

| Row | Result | Evidence |
|---|---|---|
| Copy, never Move | ✅ | The source offered Move as its default with Shift held. Every drop on the wheel ended as `CopyAction` |
| C57 | ✅ partly | Undo asks inside the notification ("Move photo.jpg to the Recycle Bin? The original stays where it is."). Unanswered, it goes back to the result. Keep it keeps the file. Move to Recycle Bin recycles it ("Moved to Recycle Bin"). The ring stops while the pointer rests on the notification. 12 files to WebP: "12 files converted to WebP" with Undo all. The broken PNG: "The file couldn't be read. It may be damaged. Check that it opens.", and Details has the full path, the error message and the log line. Light and Dark, Animations Off and On, all look right. **Not run:** High Contrast, 150 %, three notifications at once. The working notification was too quick to see |
| C58 | ✅ | The image wheel: JPG, PNG outlined, WebP, AVIF, Compress, PDF, Combine grayed out, More. PNG to PDF works. The PDF wheel: JPG, PNG, Combine, PDF outlined. Three pages to JPG: a new folder, "3 pages saved as JPG · In a new folder: three-pages". One page to PNG: one image next to it. The mixed drag offers Combine and PDF, as RD-67c says (the row said Combine only, from the discovery's table; corrected) |
| C59 | ✅ | It opens after the wheel is gone, in front and with the focus. Name order (`scan2` before `scan10`), first-page pictures, "3 pages". Move up and Move down work, and Alt+Up and Alt+Down work from the list. Cancel and Esc make nothing. Enter makes `scan2 (combined).pdf`, "Combined into one PDF · 3 files", 5 pages in the order shown. **Not run:** ✕, the second drop while the window is open, Dark, High Contrast, 150 % |
| C60 | ✅ partly | At 300 dpi a page is 3542 × 4584 px and declares 300 dpi (1771 × 2292 at 150). The field keeps 50 to 600: 5000 can't be typed past "500", and 5 goes back. **Not run:** the 60-megapixel photo and the 300-photo Combine |
| C61 | ✅ | `.docx`, `.xlsx` and `.pptx` each to PDF, and three `.docx` at once (at most two Words). No Office window at any time, and none left after. Morphwheel left nothing in Office's recent files. Settings reads "Found", as S19 built it (the row said "Found: Word, Excel and PowerPoint"; corrected). **The `.xlsx` took 62 s** (the `.docx` about 4 s, the `.pptx` 3.5 s). Excel started in 0.7 s; the rest went on opening, exporting or ending Excel (nothing was logged in between, so which one isn't known). Not reproduced: in eight later runs from source the open and export took 0.3 to 0.4 s each. Those runs showed two other waits of about 10 s each (below) |
| C62 | not run | Needs a PC without Office |
| C63 | ✅ | With PowerPoint open on another presentation: no file, and "PowerPoint is open. Close it, then try again. Morphwheel won't use PowerPoint while you're working in it." That PowerPoint was left alone. After closing it, the drop made the PDF |
| C64 | ✅ | `yours.docx` was opened during the conversion. The log says "a document of the user's opened in our instance; handing it back". The PDF was made (8.3 s), and the document stayed open in a normal, usable Word window. Closing it asked to save, as usual, and no Word was left |

Other things seen:

- With the pointer still on the notification after **Keep it**, the notification closed by itself
  within about 7 s. **Fixed 2026-12-05:** swapping the buttons under a resting pointer hides the
  one it was on, and Qt then sends the notification a Leave although the pointer never left. A
  Leave now counts only when the pointer is really outside. Proven on screen with the real
  pointer (the pause held through Undo and Keep it) and by a new test.
- Word keeps a **Reading Locations** entry (`HKCU\…\Word\Reading Locations`) for every document
  it opens, ours included: 15 of the 43 there are Morphwheel's work folders. Each holds only a
  random folder and `document.docx`, never the file's name. Nothing reached Word's, Excel's or
  PowerPoint's recent-file lists. **Fixed 2026-12-05 (RD-72b):** Word now opens the copy as a
  hidden document, which leaves no entry; the whole Office suite and C64's hand-back pass again
  with real Office. The entries already there are left alone.
- With Settings open, the first close request from Windows (`taskkill`) only closed Settings, and
  the app kept running. A second request quit it. **Cause, proven with a probe window:**
  `taskkill` without `/F` sends its close only to the process's visible windows when it has any,
  and to its hidden ones otherwise. The wheel (hidden) gets it only when nothing is open. The
  installer isn't affected: Restart Manager uses the end-session messages, which quit cleanly
  (RD-47). The Combine window and Help would behave the same. **Fixed 2026-12-05 (RD-72a):** on
  the source build, ✕ and Alt+F4 close Settings and the app stays; one `taskkill` with Settings
  open quits it ("Morphwheel stopped"), and so does one with no window open. On the rebuilt,
  installed 0.4.0: the taskbar thumbnail's ✕ and Task View's ✕ close Settings and the app stays;
  one `taskkill` with Settings open quits it. Not tried: the thumbnail's right-click *Close
  window* and Task Manager's *End task*.
- Excel, from source, eight runs on `budget.xlsx`: starting Excel within seconds of the last
  Excel took 11 s (0.6 s after a pause), and Excel sometimes stayed after `Quit`, so it was
  ended after the 10 s wait (`QUIT_WAIT_S`). Totals 11 to 22 s. Neither wait is in the export.
  **Changed 2026-12-05 (RD-72c):** Excel's exit is now waited for off the worker's thread, so
  the PDF is reported at once. Left as Office's: the 11 s start right after another Excel, and a
  release of Excel's last COM reference that once blocked for 8.8 s.
- Settings' left navigation was drawn blank on the Conversion page, once, in the Light theme.
- Over Remote Desktop, the pointer echoes from the path of a long drag can pull the wheel
  past its halo or back to the hub. The test opened the wheel near the press point to avoid it.

**2026-12-01, the installed 0.3.0 trial build (`MORPHWHEEL_EXE`), RDP, trigger Shift.**
A local build of the working tree (S9 to S13), installed silently over 0.2.0 (the saved
`ctrl+shift` setting reads as Shift, RD-55). One full run, every row passed, every row's files
unchanged (sha256). A first run stopped at C15 because outputs left in the test folder by earlier
runs had moved the icons, so the driver picked up a JPG where it expected the PNG; the app was
right (`slot:n hub=disabled jpeg`). The folder was emptied of old outputs and the run repeated.

| Row | Result | Evidence |
|---|---|---|
| C18 | ✅ synthetic | Esc with Shift held: `hide: left_halo`, the drag cancelled, no `DropRequest` (failed on 0.2.0 with Ctrl+Shift) |
| C13 | ✅ synthetic | `DropRequest: 1 file(s) -> compress, handled 0.5 ms after the drop`; `success`; DragEnter 13 ms after `wheel shown` |
| C14 | ✅ synthetic | five wheels: shown 2.5–10.9 ms after Shift; DragEnters 12–14 ms after `wheel shown`; drops handled in 0.3–0.4 ms |
| C15 | ✅ synthetic | JPG a target, PNG onto a PNG disabled, the centre `hub=cancel`, no `DropRequest` |
| C16, C17 | ✅ synthetic | leave and reopen; release over the hub: no `DropRequest` |
| C19, C20 | ✅ synthetic | a mixed pair onto WebP; a `.txt` refused |
| C23 | ✅ synthetic | `mw-test-a.jpg`, 694 bytes, 3 ms |

Still by hand on this build: C53 to C56 (the look of the wheel, help, the mark, the installer's
pages), C57 (the toasts, on a build with S15), C24 to C26, C37, C42 to C52.
