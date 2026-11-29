"""``engine.updates``: a check offers only a newer, well-formed release; a download keeps only an
installer whose digest is in a validly signed list; the real fetch talks HTTPS to GitHub only
(RD-43, RD-45). A fake server stands in for GitHub; the signature is CNG's, with a test key."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from fake_github import BASE, INSTALLER, Server
from morphwheel.core.versions import Release, Version
from morphwheel.engine import updates
from morphwheel.engine.updates import UpdateError
from morphwheel.platform import signature


@pytest.fixture(scope="module")
def keys() -> tuple[bytes, bytes]:
    return signature.generate()


def _offer(server: Server) -> Release:
    release = updates.check(server.fetch, Version(0, 1, 0))
    assert release is not None
    return release


# ----------------------------------------------------------------------------- check
def test_a_newer_release_is_offered_after_one_request(keys: tuple[bytes, bytes]) -> None:
    server = Server(keys)
    release = _offer(server)
    assert release.version == Version(0, 2, 0)
    assert server.requests == [(updates.API_URL, updates.MAX_API_BYTES)]


@pytest.mark.parametrize(
    ("current", "skipped"), [(Version(0, 2, 0), ""), (Version(0, 1, 0), "0.2.0")]
)
def test_nothing_is_offered_when_current_or_skipped(
    keys: tuple[bytes, bytes], current: Version, skipped: str
) -> None:
    assert updates.check(Server(keys).fetch, current, skipped) is None


def test_a_broken_answer_is_a_release_error(keys: tuple[bytes, bytes]) -> None:
    server = Server(keys)
    server.release["draft"] = True
    with pytest.raises(UpdateError) as caught:
        updates.check(server.fetch, Version(0, 1, 0))
    assert caught.value.kind == "release"

    def junk(url: str, limit: int) -> bytes:
        return b"<html>rate limited</html>"

    with pytest.raises(UpdateError, match="isn't JSON"):
        updates.check(junk, Version(0, 1, 0))


# ----------------------------------------------------------------------------- download
def test_a_good_update_is_verified_and_saved(keys: tuple[bytes, bytes], tmp_path: Path) -> None:
    server = Server(keys)
    installer = updates.download(_offer(server), server.fetch, server.verify, tmp_path)
    path = installer.path
    assert path == tmp_path / "morphwheel-0.2.0-setup.exe"
    assert path.read_bytes() == INSTALLER
    assert installer.sha256 == hashlib.sha256(INSTALLER).hexdigest()
    assert installer.still_intact()
    path.write_bytes(b"changed")
    assert not installer.still_intact()
    assert [p.name for p in tmp_path.iterdir()] == [path.name]  # no temporary left


def _tampered(server: Server, change: str) -> None:
    if change == "installer":
        server.installer = INSTALLER + b"evil"
        server.release["assets"][0]["size"] = len(server.installer)
    elif change == "same-size installer":
        server.installer = b"X" + INSTALLER[1:]
    elif change == "sums":
        server.sums = f"{hashlib.sha256(b'evil').hexdigest()}  {server.name}\n".encode()
    elif change == "signature":
        server.sig = bytes([server.sig[0] ^ 1]) + server.sig[1:]
    elif change == "short signature":
        server.sig = server.sig[:63]
    elif change == "another key":
        server.sig = signature.sign(server.sums, signature.generate()[0])
    elif change == "an older release's signed list":
        # validly signed, but for 0.1.9's installer: the tag's installer has no line
        name = "morphwheel-0.1.9-setup.exe"
        server.sums = f"{hashlib.sha256(INSTALLER).hexdigest()}  {name}\n".encode()
        server.sig = signature.sign(server.sums, KEYS_FOR_REPLAY[0])


KEYS_FOR_REPLAY: list[bytes] = []


@pytest.mark.parametrize(
    "change",
    [
        "installer",
        "same-size installer",
        "sums",
        "signature",
        "short signature",
        "another key",
        "an older release's signed list",
    ],
)
def test_a_tampered_update_is_refused_and_leaves_nothing(
    keys: tuple[bytes, bytes], tmp_path: Path, change: str
) -> None:
    KEYS_FOR_REPLAY[:] = [keys[0]]
    server = Server(keys)
    release = _offer(server)
    _tampered(server, change)
    with pytest.raises(UpdateError) as caught:
        updates.download(release, server.fetch, server.verify, tmp_path)
    assert caught.value.kind == "integrity"
    assert list(tmp_path.iterdir()) == []


def test_the_installer_is_fetched_only_after_the_signature(
    keys: tuple[bytes, bytes], tmp_path: Path
) -> None:
    server = Server(keys)
    release = _offer(server)
    server.sig = bytes(64)
    with pytest.raises(UpdateError):
        updates.download(release, server.fetch, server.verify, tmp_path)
    assert not any(url.endswith(".exe") for url, _ in server.requests)


def test_the_installer_download_is_capped_at_its_size(
    keys: tuple[bytes, bytes], tmp_path: Path
) -> None:
    server = Server(keys)
    updates.download(_offer(server), server.fetch, server.verify, tmp_path)
    caps = dict(server.requests)
    assert caps[f"{BASE}/download/v0.2.0/{server.name}"] == len(INSTALLER)
    assert caps[f"{BASE}/download/v0.2.0/SHA256SUMS.txt.sig"] == 64


def test_an_earlier_download_is_removed(keys: tuple[bytes, bytes], tmp_path: Path) -> None:
    (tmp_path / "morphwheel-0.1.5-setup.exe").write_bytes(b"old")
    (tmp_path / "morphwheel-0.2.0-setup.exe.123.part").write_bytes(b"half")
    (tmp_path / "keep.txt").write_bytes(b"not ours")
    server = Server(keys)
    updates.download(_offer(server), server.fetch, server.verify, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.txt", "morphwheel-0.2.0-setup.exe"]


# ----------------------------------------------------------------------------- the real fetch
@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("https://api.github.com/repos/MorphWheel/morphwheel/releases/latest", True),
        ("https://github.com/MorphWheel/morphwheel/releases/download/v0.2.0/x.exe", True),
        ("https://objects.githubusercontent.com/github-production-release-asset/1", True),
        ("https://release-assets.githubusercontent.com/github-production-release-asset/1", True),
        ("http://github.com/MorphWheel/morphwheel", False),  # not HTTPS
        ("https://github.com.evil.example/x", False),
        ("https://evil.example/github.com", False),
        ("https://user@github.com/x", False),
        ("https://127.0.0.1/x", False),
        ("file:///C:/x.exe", False),
        ("https://github.com:8443/x", False),  # another port
        ("https://github.com:443/x", False),  # only the default, spelled by omission
        ("https://user:pw@github.com/x", False),
        ("https://[::1/x", False),  # doesn't parse
    ],
)
def test_only_https_to_github_is_allowed(url: str, ok: bool) -> None:
    assert updates.allowed(url) is ok


def test_the_real_fetch_refuses_a_url_before_any_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("no connection may be opened")

    monkeypatch.setattr(updates.urllib.request, "build_opener", no_network)
    with pytest.raises(UpdateError, match="refused"):
        updates.fetch_https("https://evil.example/morphwheel-0.2.0-setup.exe", 100)


def test_a_redirect_off_github_is_refused() -> None:
    handler = updates.GitHubRedirects()
    with pytest.raises(UpdateError, match="refused a redirect"):
        handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/x.exe")


class _Response:
    def __init__(self, body: bytes, final: str) -> None:
        self.body, self.final = body, final

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def geturl(self) -> str:
        return self.final

    def read(self, n: int) -> bytes:  # consumes, as a socket does
        chunk, self.body = self.body[:n], self.body[n:]
        return chunk


def _opener(response: _Response, seen: list[Any]) -> Any:
    class Opener:
        def open(self, request: Any, timeout: float) -> _Response:
            seen.append((request, timeout))
            return response

    return Opener()


def test_the_real_fetch_caps_and_identifies_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def opener(*handlers: object) -> Any:  # a fresh 11-byte answer per request
        return _opener(_Response(b"x" * 11, updates.API_URL), seen)

    monkeypatch.setattr(updates.urllib.request, "build_opener", opener)
    assert updates.fetch_https(updates.API_URL, 11) == b"x" * 11
    request, timeout = seen[0]
    assert request.get_header("User-agent") == updates.USER_AGENT
    assert timeout == updates.TIMEOUT_S
    with pytest.raises(UpdateError, match="larger than expected"):
        updates.fetch_https(updates.API_URL, 10)


def test_the_real_fetch_refuses_where_it_ended_up(monkeypatch: pytest.MonkeyPatch) -> None:
    response = _Response(b"x", "https://evil.example/x")
    monkeypatch.setattr(updates.urllib.request, "build_opener", lambda *h: _opener(response, []))
    with pytest.raises(UpdateError, match="ended at"):
        updates.fetch_https(updates.API_URL, 10)


def test_a_network_failure_is_a_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Down:
        def open(self, request: Any, timeout: float) -> Any:
            raise OSError("getaddrinfo failed")

    monkeypatch.setattr(updates.urllib.request, "build_opener", lambda *h: Down())
    with pytest.raises(UpdateError) as caught:
        updates.fetch_https(updates.API_URL, 10)
    assert caught.value.kind == "network"


def test_a_failed_write_leaves_no_part_file(
    keys: tuple[bytes, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review finding 4."""
    server = Server(keys)
    release = _offer(server)

    def locked(self: Path, target: Path) -> Path:
        raise PermissionError("the target is locked by an antivirus scan")

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(UpdateError) as caught:
        updates.download(release, server.fetch, server.verify, tmp_path)
    assert caught.value.kind == "write"
    assert list(tmp_path.iterdir()) == []


def test_a_server_that_drips_bytes_runs_out_of_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review finding 7: the socket timeout is per read; the whole response has a deadline."""
    clock = {"t": 0.0}
    monkeypatch.setattr(updates.time, "monotonic", lambda: clock["t"])

    class Drip:
        def read(self, n: int) -> bytes:
            clock["t"] += 60  # a byte a minute
            return b"x"

    with pytest.raises(UpdateError, match="took too long"):
        updates._read_capped(Drip(), 10_000, deadline=updates.DEADLINE_S)


def test_an_older_or_equal_release_without_a_signature_is_up_to_date(
    keys: tuple[bytes, bytes],
) -> None:
    """v0.1.0 has no SHA256SUMS.txt.sig: checked from v0.1.0 (or newer), that is "up to date",
    never "couldn't check" (seen 2026-11-29 on the installed build). A newer release without
    the signature is still refused."""
    server = Server(keys, tag="v0.1.0")
    server.release["assets"] = server.release["assets"][:2]  # no .sig, like the real v0.1.0
    assert updates.check(server.fetch, Version(0, 1, 0)) is None
    assert updates.check(server.fetch, Version(0, 2, 0)) is None
    with pytest.raises(UpdateError, match="not attached"):
        updates.check(server.fetch, Version(0, 0, 9))
