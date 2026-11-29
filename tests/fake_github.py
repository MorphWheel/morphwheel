"""A stand-in for GitHub as the updater sees it (RD-45): the ``releases/latest`` answer and the
three assets, by URL, signed with a test key through CNG. Shared by the engine's and the app's
update tests."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from morphwheel.engine import updates
from morphwheel.engine.updates import UpdateError
from morphwheel.platform import signature

BASE = "https://github.com/MorphWheel/morphwheel/releases"
INSTALLER = b"MZ" + b"\x90" * 4000  # a stand-in installer


class Server:
    """GitHub as the updater sees it: the API answer and the three assets, by URL."""

    def __init__(self, keys: tuple[bytes, bytes], tag: str = "v0.2.0") -> None:
        private, self.public = keys
        version = tag[1:]
        self.name = f"morphwheel-{version}-setup.exe"
        self.installer = INSTALLER
        self.sums = f"{hashlib.sha256(INSTALLER).hexdigest()}  {self.name}\n".encode()
        self.sig = signature.sign(self.sums, private)
        self.release: dict[str, Any] = {
            "tag_name": tag,
            "draft": False,
            "prerelease": False,
            "html_url": f"{BASE}/tag/{tag}",
            "assets": [
                self._asset(self.name, len(INSTALLER), tag),
                self._asset("SHA256SUMS.txt", len(self.sums), tag),
                self._asset("SHA256SUMS.txt.sig", 64, tag),
            ],
        }
        self.requests: list[tuple[str, int]] = []

    @staticmethod
    def _asset(name: str, size: int, tag: str) -> dict[str, Any]:
        return {"name": name, "size": size, "browser_download_url": f"{BASE}/download/{tag}/{name}"}

    def fetch(self, url: str, limit: int) -> bytes:
        self.requests.append((url, limit))
        tag = self.release["tag_name"]
        bodies = {
            updates.API_URL: json.dumps(self.release).encode(),
            f"{BASE}/download/{tag}/{self.name}": self.installer,
            f"{BASE}/download/{tag}/SHA256SUMS.txt": self.sums,
            f"{BASE}/download/{tag}/SHA256SUMS.txt.sig": self.sig,
        }
        if url not in bodies:
            raise UpdateError(f"404 {url}", kind="network")
        return bodies[url]

    def verify(self, message: bytes, sig: bytes) -> bool:
        return signature.verify(message, sig, self.public)
