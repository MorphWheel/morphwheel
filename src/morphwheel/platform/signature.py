"""The update signature (RD-43 S8-3, RD-45): ECDSA P-256 through Windows' own crypto (CNG).

Each release's ``SHA256SUMS.txt`` is signed with the maintainer's key, held offline, and the app
installs only an installer whose digest is in a list that verifies against the public key built
into it (``app/updates.py``). This module does the cryptography and nothing else.

Rules:

- **Windows does the maths** (``bcrypt.dll``, the CNG primitives Windows itself uses), never code
  of ours: this module only marshals bytes. ECDSA over P-256 with SHA-256; a signature is the
  64-byte ``r || s`` (IEEE P1363) that CNG produces and checks.
- **Verification fails closed:** any error (a malformed key or signature, a failed import, an
  unexpected status) is "not verified", never an exception the caller could mistake for success.
- **The private key is for the release tool only** (``tools/release.py``). At rest it is
  encrypted for the Windows account with DPAPI (``protect``), so a copied file is useless on
  another account; the backup export is the maintainer's explicit choice.
- **No Qt and no other layer** (P1): the app wires ``verify`` into the updater.
"""

from __future__ import annotations

import ctypes
import hashlib
import struct
from ctypes import byref
from ctypes import wintypes as wt

from morphwheel.platform._win32 import DATA_BLOB, bcrypt, crypt32, kernel32

ALGORITHM = "ECDSA_P256"
PUBLIC_BLOB = "ECCPUBLICBLOB"
PRIVATE_BLOB = "ECCPRIVATEBLOB"
PUBLIC_MAGIC = 0x31534345  # BCRYPT_ECDSA_PUBLIC_P256_MAGIC ("ECS1")
PRIVATE_MAGIC = 0x32534345  # BCRYPT_ECDSA_PRIVATE_P256_MAGIC ("ECS2")
COORD = 32  # bytes per P-256 coordinate
PUBLIC_KEY_BYTES = 2 * COORD  # X || Y
SIGNATURE_BYTES = 2 * COORD  # r || s
STATUS_SUCCESS = 0
CRYPTPROTECT_UI_FORBIDDEN = 0x1
DPAPI_DESCRIPTION = "Morphwheel release signing key"


class SignatureError(OSError):
    """A CNG or DPAPI call failed while making or using a key (never raised by ``verify``)."""


def _check(status: int, what: str) -> None:
    if status != STATUS_SUCCESS:
        raise SignatureError(f"{what} failed: NTSTATUS 0x{status & 0xFFFFFFFF:08X}")


class _Provider:
    """The ECDSA P-256 algorithm provider, closed on exit."""

    def __enter__(self) -> ctypes.c_void_p:
        self.handle = ctypes.c_void_p()
        _check(
            bcrypt.BCryptOpenAlgorithmProvider(byref(self.handle), ALGORITHM, None, 0),
            "BCryptOpenAlgorithmProvider",
        )
        return self.handle

    def __exit__(self, *exc: object) -> None:
        bcrypt.BCryptCloseAlgorithmProvider(self.handle, 0)


def _import(provider: ctypes.c_void_p, kind: str, blob: bytes) -> ctypes.c_void_p:
    key = ctypes.c_void_p()
    _check(
        bcrypt.BCryptImportKeyPair(provider, None, kind, byref(key), blob, len(blob), 0),
        "BCryptImportKeyPair",
    )
    return key


def _export(key: ctypes.c_void_p, kind: str) -> bytes:
    size = wt.ULONG()
    _check(bcrypt.BCryptExportKey(key, None, kind, None, 0, byref(size), 0), "BCryptExportKey")
    buffer = ctypes.create_string_buffer(size.value)
    _check(bcrypt.BCryptExportKey(key, None, kind, buffer, size, byref(size), 0), "BCryptExportKey")
    return buffer.raw[: size.value]


def public_blob(public_key: bytes) -> bytes:
    """CNG's ``BCRYPT_ECCKEY_BLOB`` header in front of ``X || Y``."""
    if len(public_key) != PUBLIC_KEY_BYTES:
        raise ValueError(f"a P-256 public key is {PUBLIC_KEY_BYTES} bytes, not {len(public_key)}")
    return struct.pack("<II", PUBLIC_MAGIC, COORD) + public_key


def verify(message: bytes, signature: bytes, public_key: bytes) -> bool:
    """Whether ``signature`` is the key's ECDSA P-256 signature of SHA-256(``message``).
    Fails closed: anything other than CNG's success is ``False``."""
    try:  # everything inside: a wrong type anywhere is "not verified", never an exception
        if len(signature) != SIGNATURE_BYTES or len(public_key) != PUBLIC_KEY_BYTES:
            return False
        digest = hashlib.sha256(message).digest()
        with _Provider() as provider:
            key = _import(provider, PUBLIC_BLOB, public_blob(public_key))
            try:
                status = bcrypt.BCryptVerifySignature(
                    key, None, digest, len(digest), signature, len(signature), 0
                )
            finally:
                bcrypt.BCryptDestroyKey(key)
    except Exception:  # an argument ctypes refuses, a failed import: never "verified"
        return False
    return bool(status == STATUS_SUCCESS)


def generate() -> tuple[bytes, bytes]:
    """A new key pair: ``(private blob, public key X || Y)``. For ``tools/release.py keygen``."""
    with _Provider() as provider:
        key = ctypes.c_void_p()
        _check(bcrypt.BCryptGenerateKeyPair(provider, byref(key), 256, 0), "BCryptGenerateKeyPair")
        try:
            _check(bcrypt.BCryptFinalizeKeyPair(key, 0), "BCryptFinalizeKeyPair")
            private = _export(key, PRIVATE_BLOB)
            public = _export(key, PUBLIC_BLOB)
        finally:
            bcrypt.BCryptDestroyKey(key)
    return private, public_key_of(public)


def public_key_of(blob: bytes) -> bytes:
    """``X || Y`` from a CNG public or private blob (the public part comes first in both)."""
    magic, length = struct.unpack_from("<II", blob)
    if magic not in (PUBLIC_MAGIC, PRIVATE_MAGIC) or length != COORD:
        raise ValueError("not a P-256 ECDSA key blob")
    return blob[8 : 8 + PUBLIC_KEY_BYTES]


def sign(message: bytes, private: bytes) -> bytes:
    """The 64-byte signature of SHA-256(``message``) with the private blob."""
    digest = hashlib.sha256(message).digest()
    with _Provider() as provider:
        key = _import(provider, PRIVATE_BLOB, private)
        try:
            out = ctypes.create_string_buffer(SIGNATURE_BYTES)
            size = wt.ULONG()
            _check(
                bcrypt.BCryptSignHash(
                    key, None, digest, len(digest), out, SIGNATURE_BYTES, byref(size), 0
                ),
                "BCryptSignHash",
            )
        finally:
            bcrypt.BCryptDestroyKey(key)
    return out.raw[: size.value]


def _blob(data: bytes) -> tuple[DATA_BLOB, ctypes.Array[ctypes.c_char]]:
    buffer = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _take(blob: DATA_BLOB) -> bytes:
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob.pbData, ctypes.c_void_p))


def protect(data: bytes) -> bytes:
    """``data`` encrypted for the current Windows account (DPAPI, no prompt)."""
    source, _keep = _blob(data)
    out = DATA_BLOB()
    if not crypt32.CryptProtectData(
        byref(source), DPAPI_DESCRIPTION, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, byref(out)
    ):
        raise SignatureError(f"CryptProtectData failed: error {ctypes.get_last_error()}")
    return _take(out)


def unprotect(data: bytes) -> bytes:
    """The inverse of ``protect``; fails on another account or a changed file."""
    source, _keep = _blob(data)
    out = DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        byref(source), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, byref(out)
    ):
        raise SignatureError(f"CryptUnprotectData failed: error {ctypes.get_last_error()}")
    return _take(out)
