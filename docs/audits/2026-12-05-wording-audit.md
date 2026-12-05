# Wording audit (2026-12-05)

**Status:** ✅ applied 2026-12-05, all of it, in American spelling, before 0.4.0 (Yuval: "Yes, all of it").

Everything a user or contributor reads: the app's 300 interface strings, the installer, the
website, `README.md`, `PRIVACY.md`, `SECURITY.md`, `CHANGELOG.md` and `docs/plugins.md`. The
internal docs (progress, decisions, sprint reports) are out of scope.

## The verdict

**The interface is mostly fine.** Its strings are short, concrete and say what to do next. The
problems there are a dozen cryptic or clipped phrases and a few words used two ways.

**The long-form docs are where it goes wrong**, `SECURITY.md` and `PRIVACY.md` most of all, then
parts of the README. They are written to be exhaustive and precise: every sentence carries one
more qualifier, one more parenthesis, one more clause after a colon or a semicolon. The result
is correct but tiring. It reads like a specification written for a reviewer, not a page written
for a person.

**The website is the best-written surface.** It has a handful of slogan-style lines (listed
below). They're optional fixes.

## The patterns

| # | Pattern | Examples | The fix |
|---|---|---|---|
| P1 | **The colon as an all-purpose joint.** A colon glues on a reason, an instruction or an aside | "Close it, then try again: Morphwheel doesn't share it with your work." · "A file that is still being saved or synced does this: try again in a moment." · "Update now: Morphwheel installs it and starts again by itself." | Two sentences, or "because" |
| P2 | **Overloaded sentences.** One sentence holds a rule, its exceptions and its reason | SECURITY.md's update sentence (about 70 words: "The app carries the public key and installs an update only if …, …, …, and …"). The README's development paragraph on `--debug`, `--any-source` and `--motion` | One fact per sentence; a list when there are more than two conditions |
| P3 | **Bold lead-in on every bullet** | PRIVACY.md ("**Office never opens your file.**", "**The copy is cleaned of what reaches out.**", "**Macros never run.**", "**What isn't cleaned.**"), SECURITY.md's whole safety model, the new changelog section | Keep bold for the one thing a skimmer must not miss; plain bullets otherwise |
| P4 | **"X, not Y" and "rather than"** | "reported, not retried" · "This isolation is for stability; it is not a sandbox" · "refused … rather than decoded" · "That isolation is for stability, not for security" (said twice in SECURITY.md) | State the fact once, positively |
| P5 | **Triplets and stacked negatives** | "Nothing to open, nothing to upload." · "No uploads, no account, no telemetry." · "no trial, no account and no ads" | Fine once, on the website. Not three times on one page |
| P6 | **Slogan headings** | "Private by design" · "At home in Windows" · "Whole selections" · "Changed your mind?" · "Promises" (README) | Say what the section is: "Your files stay on your PC", "Undo" |
| P7 | **Internal words leaking out** | "manifest", "engine", "worker", "Technical detail", decision IDs (RD-8, RD-28) in SECURITY.md, "Details has its message" | The user's words: `plugin.toml`, "HEIC support", "the converter" |
| P8 | **Clipped, cryptic captions** | "Convert first" · "Not for these files" · "No common format" · "Can't read this drag" · "Already compact" · "The files still in use go at the next start." | Full short phrases (rewrites below) |
| P9 | **One thing, several names** | A slice of the wheel is a "slice" (help, onboarding), a "format" (Settings, installer, website) and a "slot" (README). A notification is a "toast" in docs. "Beside" and "next to". Settings paths as "Settings, About, Logs", "Settings › About" and "Settings → General" | One word each (the glossary below) |
| P10 | **British and American spelling mixed** | "centre", "greyed out" in the help; "color", "license" elsewhere | Decide once (the decision below) |

## Facts that are wrong (fix regardless of style)

| Where | What it says | What's true |
|---|---|---|
| `SECURITY.md`, *Supported versions* | "0.1.x: the latest 0.1 release" | 0.3.0 is out, and 0.4.0 is next |
| `SECURITY.md`, *in scope* and *the safety model* | Nothing about documents | 0.4.0 opens PDFs and drives Microsoft Office. The cleaner, the macro switch and the Office instance belong in scope |
| `PRIVACY.md`, first paragraph | "…the two network requests it can make, and how Word, Excel and PowerPoint files are handled. Everything here…" | A broken sentence. It also counts wrong: the update check, the update download and the HEIC download are three requests |
| Plugin warnings | The trust dialog says "Plugins run Python code with your user permissions. Only enable plugins from sources you trust." The Plugins page says "Plugins are Python code that runs with your permissions. Only enable plugins you trust." | The same warning should read the same everywhere |

## The interface: proposed rewrites

Ordered by how often a user sees them.

| Where | Now | Proposed |
|---|---|---|
| Wheel caption | Convert first | Can't compress this format |
| Wheel caption | Not for these files | Can't take these files |
| Wheel caption | No common format | No format fits all these files |
| Wheel caption | Can't read this drag | Can't read these files |
| Toast title | Already compact | Already small |
| Toast | It's already as small as it gets, so no new file was made. | It's already as small as Compress can make it. No new file was made. |
| Toast | %1 — no smaller file was made | %1 couldn't be made smaller |
| Toast | %n skipped — already %1 | %n skipped (already %1) |
| Toast | Nothing was written. A file that is still being saved or synced does this: try again in a moment. | Nothing was saved. If the file is still downloading or syncing, wait a moment and try again. |
| Toast | PowerPoint is open. Close it, then try again: Morphwheel doesn't share it with your work. | PowerPoint is open. Close it, then try again. Morphwheel won't use PowerPoint while you're working in it. |
| Toast | The converter reported an error. Details has its message. | The conversion failed. Click Details to see why. |
| Toast | Technical detail: %1 | Error message: %1 |
| Toast | The log has more: Settings, About, Logs. | The log has more. Open it from Settings > About > Logs. |
| Toast | Saved to %1: the original's folder is read-only | Saved to %1, because the original's folder is read-only |
| Toast | In the new folder %1 | In a new folder: %1 |
| Toast (Undo) | %1 changed after the conversion, so it was kept. | %1 was edited after it was made, so it wasn't moved to the Recycle Bin. |
| Toast (update) | Update now: Morphwheel installs it and starts again by itself. | Click Update to install it. Morphwheel restarts on its own. |
| Toast (HEIC removed) | The files still in use go at the next start. | Some files were in use. They'll be removed the next time Morphwheel starts. |
| Tray tooltip | %n problem(s) — click for details | %n problem(s). Click for details. |
| Settings, Animations | Windows turns them off over Remote Desktop. On shows them anyway. | Follow Windows uses your Windows setting, which is off over Remote Desktop. On always shows them. |
| Settings, Plugins | The rows' order is the order of the formats in the wheel's More menu: drag a row, or use Move up and Move down. A check box turns a plugin on. | Plugins appear in the wheel's More menu in this order. Drag a row, or use Move up and Move down. Select a plugin's check box to turn it on. |
| Settings, Plugins | Links aren't followed; copy the folder here | This is a shortcut. Copy the plugin folder itself here. |
| Settings, Plugins | The manifest is invalid | plugin.toml has an error |
| Settings | Couldn't save the settings: %1. The change is in force until Morphwheel quits. | Couldn't save your settings (%1). Your change applies until you quit Morphwheel. |
| Settings | Some settings fell back to their defaults: | These settings couldn't be read and were reset: |
| Both plugin warnings | (the two versions above) | Plugins are Python code and run with your permissions. Only turn on plugins you trust. |

## The docs

- **`SECURITY.md`: rewrite.** Fix the facts above. Then split the *Release integrity* bullets into
  short sentences or a numbered list of the checks; drop the decision IDs; say the stability
  point once. Keep the safety model's content. It's good, just dense.
- **`PRIVACY.md`: edit.** Rewrite the first paragraph. Fewer bold lead-ins. Break up the long
  sentences in the update and Office sections. The tables are clear; leave them.
- **`README.md`: edit.** Rename "Promises". Split the development paragraph into a short list of
  flags. Use one word for a slice of the wheel.
- **`CHANGELOG.md`:** leave published versions as they are, since they are history. Edit only
  0.4.0 to the same rules before the release.
- **Website: optional.** Three changes if wanted: a plain heading for "Private by design" and "At
  home in Windows", and one of the three negation triplets.
- **Installer and `docs/plugins.md`:** fine. No changes proposed.

## A glossary to keep it consistent

| Use | Not | Notes |
|---|---|---|
| slice | slot, format (for the place you drop) | "Drop it on the JPG slice." A *format* is what the file becomes |
| notification | toast | "Toast" stays a code word |
| next to | beside | |
| Settings > General > Updates | "Settings, About, Logs", "Settings › About", "Settings → General" | One separator everywhere |
| HEIC support | the HEIC engine | |
| converter | worker, engine | In user text |
| turn on, turn off | enable, disable | Windows' own wording for switches |

## Decisions for Yuval

1. **Spelling:** American (color, center, gray, license), as Windows and most of the site already
   use, or British throughout. Recommended: American.
2. **Timing:** these rewrites, before 0.4.0 or after. Recommended: before. The interface strings
   and the docs ship in the installer and on the release page, and the release build hasn't been
   signed off yet. It means a rebuild, and the tests that pin exact strings change with the text.
3. **Scope:** all of the above, or only the interface and the wrong facts first.
