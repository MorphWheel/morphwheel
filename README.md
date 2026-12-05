# Morphwheel

**Shift-drag a file in Windows File Explorer, drop it on a wheel, get it converted.**

> **[Download the latest release](https://github.com/MorphWheel/morphwheel/releases/latest)** for
> Windows 11. It is an early (0.x) version: the installer isn't code-signed yet, so Windows may
> warn before running it.

Start dragging an image, a PDF or an Office file in File Explorer and press **Shift**. A wheel of
formats appears around your cursor. Drop the file on a format, and a new converted file is created
next to the original. No app window opens; a small notification in the corner shows the result, with
*Show in folder* and *Undo*.

Morphwheel is a free, open-source (MIT) file converter for Windows. It converts images, combines
images and PDFs into one PDF, saves a PDF's pages as images, and turns Word, Excel and PowerPoint
files into PDFs through your own Microsoft Office.

## What you can count on

- **Your original file is never touched.** Morphwheel never moves, overwrites or deletes a source file.
  Every drop is accepted as a copy, outputs are always new files, and each source is checked after
  every conversion.
- **Local and private.** Your files never leave your PC, and there is no telemetry. The only
  network use is a daily check for a new version (off with one switch) and downloads you ask for:
  an update, or HEIC support. See [PRIVACY.md](PRIVACY.md).
- **One-click updates.** When a new version is out, Morphwheel says so; *Update* downloads it,
  checks the maintainer's signature, installs it and starts again.
- **Extensible in Python.** The built-in converters use the same plugin API you can use to write your
  own. See [docs/plugins.md](docs/plugins.md).

## Install

- **The installer:** download `morphwheel-<version>-setup.exe` from the
  [Releases](https://github.com/MorphWheel/morphwheel/releases) page and run it. It installs for
  your user account only, into `%LOCALAPPDATA%\Programs\Morphwheel`, and needs no administrator
  rights (it refuses to run as administrator). The optional *Start with Windows* box is off by default.
  `SHA256SUMS.txt`, next to the installer, lets you verify the download.
- **winget**, once the first stable release is published and accepted into the community
  repository:

  ```powershell
  winget install MorphWheel.Morphwheel
  ```

- **Code signing:** the first releases are unsigned until code signing through SignPath Foundation
  is approved (the application follows the first release); Windows SmartScreen may warn about an
  unrecognized app. Verify the checksum instead.

Windows 11 is supported; Windows 10 22H2 is best-effort. 64-bit only.

## Use

1. Start dragging one or more files in File Explorer or on the Desktop.
2. Press **Shift**. The wheel appears at the cursor, with the formats the dragged files can become
   (below) and **More** (ICO and your plugins). The wheel stays open after you release Shift.
3. Drop on a slice. A slice that can't take the dragged files is grayed out, and the wheel says why.
   Dropping in the center cancels; moving out past the wheel returns to a normal drag.
4. A notification shows the result. *Undo* sends the new file to the Recycle Bin (only the file Morphwheel
   created, and only if it is unchanged since).

What the wheel offers:

| Dragged | Formats |
|---|---|
| Images: JPG, PNG, WebP, AVIF, BMP, TIFF, static GIF, and HEIC/HEIF with the opt-in engine | **JPG, PNG, WebP, AVIF, Compress, PDF, Combine**; ICO in More |
| A PDF | **JPG** and **PNG** (its pages, into a new folder), **Combine** |
| Images and PDFs together | **Combine**, and **PDF** for the images |
| A `.docx`, `.xlsx` or `.pptx` | **PDF**, when Microsoft Office is installed |

*Compress* writes a smaller copy, resized to a 2048 px longest side, and keeps it only if it is
actually smaller. *Combine* opens a window first: put the files in order, then choose *Combine*;
nothing is made until you do. Word, Excel and PowerPoint files are laid out by your own Office,
hidden, from a private copy with its internet links cut and macros off; files with macros are
refused (see [PRIVACY.md](PRIVACY.md)).

The tray menu has *Undo last conversion*, *Show last result*, *Pause Morphwheel*, *Settings…*,
*How to use*, *About Morphwheel* and *Quit*.
The trigger key is Shift. Settings cover the wheel size, the quality per format,
the Compress preset, the resolution of PDF pages saved as images, *Start with Windows* and the
plugins. The language follows Windows. You can also set it in `settings.toml`; there's no picker
yet.

### HEIC and HEIF

HEIC support is an optional download. In **Settings > Conversion > HEIC support**, choose
*Install…*. After you agree, Morphwheel downloads the pinned `pillow-heif` wheel from PyPI, checks
its SHA-256, and keeps it in your profile (`%LOCALAPPDATA%\Morphwheel\engines\`). It's never part
of the installer, because its wheel bundles GPL-licensed codecs; Morphwheel itself stays MIT.
*Remove*, in the same place, deletes it.

### Plugins

A plugin is a folder with a `plugin.toml` and a converter module, under
`%APPDATA%\Morphwheel\plugins\`. Plugins are off until you turn them on, on the *Plugins* page. They run as you, in a worker
process, so only turn on plugins you trust.
[docs/plugins.md](docs/plugins.md) has a converter in thirty lines, the contract, and the rules.

## Privacy and security

- [PRIVACY.md](PRIVACY.md): what the app stores, what it reads, and its network requests (the daily update
  check, and the downloads you ask for).
- [SECURITY.md](SECURITY.md): how to report a vulnerability, and the safety model.
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md): every bundled component and its license.
- [CHANGELOG.md](CHANGELOG.md).

## Development

Requires Python 3.12 on Windows.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev,heic]"
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m mypy
.venv\Scripts\lint-imports.exe
```

Run from source with `.venv\Scripts\python.exe -m morphwheel`. Useful switches:

- `--debug`: a verbose log, also on the console.
- `--any-source`: open the wheel for drags from any window, not only File Explorer.
- `--motion on` or `--motion off`: force animations on or off, whatever the *Animations* setting
  says (Settings > General > Appearance).
- `--install-heic`: install HEIC support from the command line.
- `--worker-check`: the smoke test the release build runs.

Building the installer: `pyinstaller packaging/pyinstaller/morphwheel.spec`, then
`ISCC.exe packaging\inno\morphwheel.iss` (Inno Setup 6.3 or later). The release workflow in
`.github/workflows/release.yml` does the same on a tag.

To contribute, read [`CONTRIBUTING.md`](CONTRIBUTING.md) and the
[code of conduct](CODE_OF_CONDUCT.md). Design documents, decisions and progress are in [`docs/`](docs/README.md).

## License

[MIT](LICENSE). Third-party components keep their own licenses, listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md); Qt for Python (PySide6) is used under the LGPLv3.

### The name and logo

The MIT license covers Morphwheel's code and files, but it doesn't give anyone the right to use
the Morphwheel name or logo as the name or logo of their own product. You're welcome to fork
Morphwheel and publish your version: please give it a different name and icon, so nobody mistakes
it for the official project. Saying that your project is based on Morphwheel, or works with it,
is fine.
