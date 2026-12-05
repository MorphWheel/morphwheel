# Security policy

## Supported versions

Only the latest release gets security fixes. Older versions should update; Morphwheel offers the
update itself.

| Version | Supported |
|---|---|
| 0.4.x | yes |
| older | no |

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private vulnerability reporting: open the
repository's **Security** tab and choose **Report a vulnerability**. We aim to reply within a few
days and to say what we'll do within two weeks.

## In scope

- Anything that makes Morphwheel change, move or delete a source file, or overwrite an existing
  file.
- Code execution through a crafted file: an image, a PDF, or a Word, Excel or PowerPoint file.
- A Word, Excel or PowerPoint file that makes Office run a macro, or reach the network, during a
  conversion.
- Getting past the plugin prompt, or loading plugin code into the main app.
- The HEIC download: its integrity, its pinned hash, where it's saved.
- The updater: making it install a file the maintainer didn't sign, use another server, or go
  back to an older version.
- The installer and the release workflow: installing as administrator, tampering with a
  release, or an installer that doesn't match its checksum.
- A lower-integrity (sandboxed) process opening the wheel or starting a conversion.

Out of scope: plugins you turned on yourself (they're your code, running as you), and attacks
that need an account that is already compromised.

## How Morphwheel protects your files

Each rule is enforced in code and covered by tests.

- **Every drop is a copy.** While Shift is held, Windows proposes a *move*, and File Explorer
  would delete the source after the drop. Morphwheel turns every drop into a copy before anything
  else happens.
- **Outputs are always new files.** A new file's name is claimed first, the output is written to
  a temporary file, and then renamed into place. Morphwheel never opens an existing file for
  writing.
- **Sources are checked.** Morphwheel records each source's size, modification time and NTFS file
  ID before converting it, and checks them afterwards. If a source changed, the conversion is
  reported as failed.
- **Conversions run in separate processes.** A pool of worker processes does the converting. Each
  task has a 120-second limit, renewed while it reports progress, up to ten times. Each worker can use
  at most 4 GB of memory. A worker that crashes or hangs is replaced. The workers don't load Qt.
  This keeps the app stable, but it isn't a sandbox.
- **Plugins are off until you turn them on.** The prompt names the plugin and its folder, and
  warns that it runs as you. Plugin code only runs in the workers: the app itself reads nothing
  but the plugin's `plugin.toml`. A plugin can't replace Morphwheel's, Pillow's or Python's own
  modules.
- **No administrator rights.** If Morphwheel starts as administrator, it offers to restart
  normally, or quits. The installer and the uninstaller refuse to run as administrator too, and
  install for your account only.
- **Drags from sandboxed apps are refused.** Morphwheel compares the integrity level of the app
  you drag from with its own.
- **Undo only touches what Morphwheel made.** It sends the new file to the Recycle Bin, and only
  if the file hasn't changed since.
- **Oversized images are refused.** The image decoder's limit stops decompression bombs before
  they're decoded.
- **HEIC support is downloaded only when you ask.** It comes from a pinned address on PyPI and is
  installed only if its SHA-256 matches the value built into the app.

## PDFs and Office files

- **PDFs** are read with pypdf and PDFium (through pypdfium2), in the workers. PDFium is built
  without a JavaScript engine. A PDF of more than 2,000 pages isn't split into images.
- **Office never opens your file.** Morphwheel copies it into a private folder and cleans the
  copy: every link to an outside file or address is pointed nowhere.
- **Files with active content are refused** before Office starts: macros, ActiveX controls, and
  embedded web pages or documents (altChunk). So are password-protected and old binary
  (`.doc`, `.xls`, `.ppt`) files.
- **Macros are switched off.** Office's macro setting is set to *disabled* and read back before
  any file opens.
- **Office runs as Morphwheel's own hidden instance.** It's tied to the worker process, so it
  closes if the worker ends. If you open a document of your own in it meanwhile, it stays open
  for you. While your own PowerPoint is open, Morphwheel doesn't convert
  presentations.

## Release integrity

- Every release has a `SHA256SUMS.txt` next to the installer. The release workflow checks the
  checksums of what it publishes.
- **Updates are signed by the maintainer.** The checksum list of each release is signed (ECDSA
  P-256) with a key kept offline on the maintainer's PC. The key is never in the repository or
  in CI. Before installing an update, Morphwheel checks that:
  1. the checksum list's signature verifies against the public key built into the app;
  2. the installer's SHA-256 matches its line in the list;
  3. the version is newer than the one running;
  4. everything was downloaded from GitHub over HTTPS.

  If any check fails, nothing is installed. A checksum list without a signature would prove
  nothing, since whoever could replace the installer could replace the list too.
- **Code signing** through SignPath Foundation is planned. Until it's approved, releases are
  unsigned. Once it is, the two executables and the installer will be signed; the uninstaller's
  stub will stay unsigned, which the signing step can't avoid.
- The release workflow publishes only on a tag push. Only the publishing job can write to the
  repository, every third-party action is pinned to a commit, and the GPL-licensed HEIC codecs
  are never bundled.

## Plugins are code

A Morphwheel plugin is Python code that runs with **your** permissions. Plugins are off until you
turn them on, and they run in the worker processes, which keeps the app stable but doesn't
protect your account. Only turn on plugins you trust.
