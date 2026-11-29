"""``platform.signature``: ECDSA P-256 through CNG signs, verifies and fails closed; the release
key round-trips through DPAPI (RD-45)."""

from __future__ import annotations

import hashlib

import pytest

from morphwheel.platform import signature

MESSAGE = ("ab" * 32 + "  morphwheel-0.2.0-setup.exe\n").encode()


@pytest.fixture(scope="module")
def keys() -> tuple[bytes, bytes]:
    return signature.generate()


def test_a_signature_verifies_with_its_key(keys: tuple[bytes, bytes]) -> None:
    private, public = keys
    sig = signature.sign(MESSAGE, private)
    assert len(sig) == signature.SIGNATURE_BYTES
    assert len(public) == signature.PUBLIC_KEY_BYTES
    assert signature.verify(MESSAGE, sig, public)


def test_a_changed_message_or_signature_fails(keys: tuple[bytes, bytes]) -> None:
    private, public = keys
    sig = signature.sign(MESSAGE, private)
    assert not signature.verify(MESSAGE + b"x", sig, public)
    assert not signature.verify(MESSAGE.replace(b"0.2.0", b"0.2.1"), sig, public)
    for index in (0, 31, 32, 63):  # r and s, first and last bytes
        flipped = bytearray(sig)
        flipped[index] ^= 0x01
        assert not signature.verify(MESSAGE, bytes(flipped), public)


def test_another_key_fails(keys: tuple[bytes, bytes]) -> None:
    private, _ = keys
    _, other = signature.generate()
    assert not signature.verify(MESSAGE, signature.sign(MESSAGE, private), other)


@pytest.mark.parametrize(
    ("sig", "key"),
    [
        (b"", None),
        (b"\x00" * 64, None),  # zeros: r = s = 0 is never valid
        (b"\xff" * 64, None),  # out of range
        (b"\x01" * 63, None),  # short
        (b"\x01" * 65, None),  # long
        (None, b"\x00" * 64),  # not a point on the curve: the import fails
        (None, b"\x01" * 63),
    ],
)
def test_malformed_input_fails_closed(
    keys: tuple[bytes, bytes], sig: bytes | None, key: bytes | None
) -> None:
    private, public = keys
    good = signature.sign(MESSAGE, private)
    assert signature.verify(MESSAGE, sig if sig is not None else good, key or public) is False


def test_signatures_differ_but_all_verify(keys: tuple[bytes, bytes]) -> None:
    """ECDSA is randomized: two signatures of one list differ, and both verify."""
    private, public = keys
    first, second = signature.sign(MESSAGE, private), signature.sign(MESSAGE, private)
    assert first != second
    assert signature.verify(MESSAGE, first, public)
    assert signature.verify(MESSAGE, second, public)


def test_the_private_key_round_trips_through_dpapi(keys: tuple[bytes, bytes]) -> None:
    private, public = keys
    sealed = signature.protect(private)
    assert private not in sealed
    assert signature.unprotect(sealed) == private
    assert signature.verify(MESSAGE, signature.sign(MESSAGE, signature.unprotect(sealed)), public)
    tampered = bytearray(sealed)
    tampered[len(tampered) // 2] ^= 0x01
    with pytest.raises(signature.SignatureError):
        signature.unprotect(bytes(tampered))


def test_the_public_key_comes_from_either_blob(keys: tuple[bytes, bytes]) -> None:
    private, public = keys
    assert signature.public_key_of(private) == public
    with pytest.raises(ValueError, match="P-256"):
        signature.public_key_of(b"\x00" * 72)


def test_a_known_answer_from_another_implementation() -> None:
    """A P-256 key and signature made outside CNG (OpenSSL 3.5.5, the copy Git for Windows ships,
    2026-11-29; ``openssl dgst -sha256 -verify`` accepted it), so this module can't pass only by
    agreeing with itself."""
    public = bytes.fromhex(KNOWN_PUBLIC)
    sig = bytes.fromhex(KNOWN_SIGNATURE)
    assert hashlib.sha256(KNOWN_MESSAGE).hexdigest() == KNOWN_DIGEST
    assert signature.verify(KNOWN_MESSAGE, sig, public)
    assert not signature.verify(KNOWN_MESSAGE + b"!", sig, public)


KNOWN_MESSAGE = b"Morphwheel known-answer test\n"
KNOWN_DIGEST = "6c17721595d404658f279214e4b07398d5ba692bc0be8fbeb1464897724b7e95"
KNOWN_PUBLIC = (
    "8e1f72dbe691968af24875172b356c21c7602f32978805109f2f39e06417bb2e"
    "1000939314659714061da97b4acd61fd2f80f053514bd24517b4eb1c73cb86f3"
)
KNOWN_SIGNATURE = (
    "4f5f66e1312e58d0225d9b054c4f9825c3b0f44e89825ed706f2d1cd852aa4b0"
    "88236959dfd48d472e315ddc39fdf283908d71a96a7b973634462f44c4c660e1"
)


@pytest.mark.parametrize("junk", [None, "text", 3, bytearray(64)])
def test_verify_never_raises(keys: tuple[bytes, bytes], junk: object) -> None:
    """Review finding 9: whatever it is given, verify answers False, never an exception."""
    _, public = keys
    assert signature.verify(junk, b"\x01" * 64, public) is False  # type: ignore[arg-type]
    assert signature.verify(MESSAGE, junk, public) is False  # type: ignore[arg-type]
