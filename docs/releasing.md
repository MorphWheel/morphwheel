# Releasing Morphwheel

The steps from a finished `main` to a published release. The maintainer does every step that
touches GitHub or the release key.

## Before the tag

1. `CHANGELOG.md`: the version's section has its date, not "Unreleased".
2. `src/morphwheel/__init__.py` and `packaging/pyinstaller/file_version_info.txt` hold the version.
3. The gates are green locally, and CI is green on the commit to be tagged.

## The tag and the draft

4. Tag the commit `v<version>` and push the tag. The release workflow runs the gates again,
   builds the installer and creates a **draft** release with two files:
   `morphwheel-<version>-setup.exe` and `SHA256SUMS.txt`.

## Sign, check, publish

5. Download both files from the draft into an empty folder outside the repository.
6. Sign the checksum list with the release key:

   ```powershell
   .venv\Scripts\python.exe tools\release.py sign <folder>\SHA256SUMS.txt --key "$env:USERPROFILE\morphwheel-keys\morphwheel.key"
   ```

   This writes `SHA256SUMS.txt.sig` beside the list. It refuses a list whose files aren't in the
   folder with the listed digests, and a key the app doesn't trust.
7. Check the folder is what the app's updater will accept:

   ```powershell
   .venv\Scripts\python.exe tools\release.py ready <folder>
   ```

   It must end with `ready to publish`. **A release published without `SHA256SUMS.txt.sig` is not
   an update:** every installed copy skips it, with one line in its log and nothing on screen.
8. Attach `SHA256SUMS.txt.sig` to the draft, then publish the draft.

## After publishing

9. On a PC with the previous version installed, choose *Check for updates* in Settings › About
   and let it update itself (checklist rows C45–C47).
10. Point the website at the new version and push it (`docs/website.md`, *The download*):
    `.venv\Scripts\python.exe tools\site_version.py <version> --size-mb <size>`.
11. Update the README if the download or the status line changed.

The key file never enters the repository, a chat, or an upload. Its offline backup is the only
way to keep signing if this PC is lost (RD-45).
