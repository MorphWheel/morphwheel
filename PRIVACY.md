# Privacy

Morphwheel runs on your PC, and your files stay there. This page lists what it stores, what it
reads, when it uses the network, and how it handles Word, Excel and PowerPoint files. It describes
the released code; the paths come from `src/morphwheel/settings/paths.py`.

## No telemetry, no accounts

Morphwheel collects no usage data, has no account and has no server of its own. There are no
analytics or crash reporters.

## The network

Morphwheel connects to the internet in three cases, all to GitHub or PyPI over HTTPS.

### The update check

Once a day, a couple of minutes after it starts, Morphwheel asks GitHub whether a newer version is
out. It's one request to `api.github.com` for the project's latest release. GitHub requires a name
in the `User-Agent` header, so the request carries the app's version (`Morphwheel/0.4.0`). Like
any request, it also carries your IP address. It carries nothing about you, your PC or your
files: no account, no ID, no cookie.

The first-run note mentions the check. You can turn it off in **Settings > General > Updates**.
*Check for updates* on the About page checks once, when you click it.

### Downloading an update

When you click **Update**, Morphwheel downloads the release's installer and its checksum list from
GitHub (`github.com` and its file host) into `%LOCALAPPDATA%\Morphwheel\updates\`. It installs the
update only if the list carries the maintainer's signature and the installer matches the list (see
[SECURITY.md](SECURITY.md)). Then it starts the installer and quits, so the installer can replace
it. If you choose *Skip this version*, the settings file remembers it.

### The HEIC download

Morphwheel downloads HEIC support only when you ask for it. When you choose **Install…** under
*HEIC support* in Settings, it first shows this text:

> Morphwheel downloads pillow_heif-… (… MB) from PyPI, the Python package site, and keeps it in
> your user folder. It is separate open-source software under the GPLv2 license.

The command-line switch `morphwheel --install-heic` counts as the request and downloads straight
away.

If you accept, Morphwheel downloads one file, the pinned `pillow-heif` wheel, from PyPI's file
host (`files.pythonhosted.org`). It checks the file's SHA-256 against the value built into the app,
then unpacks it into `%LOCALAPPDATA%\Morphwheel\engines\heic\`. Nothing is uploaded. *Remove*, in
the same place, deletes it.

## Word, Excel and PowerPoint files

When you drop a `.docx`, `.xlsx` or `.pptx` on **PDF**, your own Microsoft Office lays it out.
Morphwheel ships no document engine of its own. Office runs hidden and closes when the PDF is
done. If you open a document of your own in it meanwhile, it stays open for you, with its usual
settings back.

What happens to your file:

- Office never opens your file. Morphwheel copies it into a private folder,
  `%LOCALAPPDATA%\Morphwheel\office\`, and Office opens the copy, read-only. The folder is deleted
  when the conversion ends, or at the next conversion if Morphwheel was stopped halfway. Your file
  is left as it is, and so is the mark Windows puts on files from the internet.
- The copy is cleaned first. A document can name things Office would fetch when it opens: a
  picture linked to a web address, a template on a server, a linked workbook. In the copy, each of
  these points nowhere, so Office doesn't fetch them. Hyperlinks stay, and still work in the PDF,
  but Office doesn't follow them.
- **Macros never run.** Morphwheel sets Office's macro setting to *disabled* and checks it before
  anything opens. A file with macros or controls inside, such as a `.docm` renamed to `.docx`, is
  refused before Office starts.
- A document with a web page or another document embedded in it (an *altChunk*) is refused too,
  because Word would load that page's pictures from the internet.
- A password-protected file is refused. Morphwheel never asks for a password.

What isn't covered: Office may still contact Microsoft as it always does, for licensing and
updates, under your Office privacy settings. Morphwheel doesn't change them. Old `.doc`, `.xls`
and `.ppt` files, `.rtf` and `.csv` aren't converted at all, because they can't be cleaned this
way.

PowerPoint is a single program shared by all its windows. So while your own PowerPoint is open,
Morphwheel doesn't convert presentations and asks you to close it. Morphwheel turns off two Word
options for the conversion (updating links when a document opens, and when it prints) and turns
them back on before Office closes. Morphwheel sends nothing anywhere.

## What is stored, and where

| What | Where | Notes |
|---|---|---|
| Settings | `%APPDATA%\Morphwheel\settings.toml` | the trigger key, wheel size, quality, Compress preset, page resolution, start with Windows, pause, onboarding done, language, which plugins are on and in what order, whether to check for updates and a skipped version |
| Plugins | `%APPDATA%\Morphwheel\plugins\` | folders you put there |
| Logs | `%LOCALAPPDATA%\Morphwheel\logs\` | rotating text files; see below |
| HEIC support | `%LOCALAPPDATA%\Morphwheel\engines\` | the optional download |
| Office work folders | `%LOCALAPPDATA%\Morphwheel\office\` | the private copy and its PDF during a conversion, deleted afterwards |
| Updates | `%LOCALAPPDATA%\Morphwheel\updates\` | the last downloaded installer, replaced by the next |
| Converted files | next to the source file | or in `Downloads\Morphwheel` when the source folder is read-only |
| Start with Windows | the registry value `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\Morphwheel` | written only while the option is on; removed when you turn it off, or at uninstall |

The uninstaller removes the app and the registry value. It then asks (default *No*) whether to
delete your settings, plugins, logs and HEIC support too. It never touches converted files.

## The logs

The log records what the app did and how long it took: the gesture and the drop, the conversions,
their results, errors with tracebacks, and timings. Lines include **file names, and sometimes full
paths**, for example the folder HEIC support was unpacked into, or a path inside an error. The log
never leaves your PC unless you attach it to a bug report yourself. **Settings > About > Logs**
opens the folder.

## What the app reads on your system

To notice a drag and show the wheel, Morphwheel:

- registers for raw mouse input (Windows' Raw Input, with the *input sink* flag). It sees mouse
  button presses and releases, and mouse movement while it's tracking a gesture, even while File
  Explorer owns the drag. It reads the cursor position at those moments;
- checks the trigger key (Shift) with `GetAsyncKeyState` every 8 ms while a press is being
  tracked. It reads only whether the key is up or down;
- looks at the window under the cursor when you press the mouse button: its window class, to tell
  whether it's File Explorer or the desktop, and its process's integrity level, to refuse drags
  from sandboxed apps;
- reads the names of the files you drop, and the first bytes of each, to tell their format.

There is no keyboard hook, no keystroke logging and no screen capture. Morphwheel writes to the
clipboard only when you click *Copy* in a dialog, and never reads it. Mouse and key state are used
in the moment and not stored. The log records the gesture's outcome, not the input.

## Deleting everything

Uninstall and answer *Yes* to the data question, or delete `%APPDATA%\Morphwheel` and
`%LOCALAPPDATA%\Morphwheel` yourself. Files you converted stay where they are.
