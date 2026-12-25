"""Field ciphertext and blind indexes, given the plaintext keys (data LLD 5.5, 5.6).

Ciphertext of a `_ct` column: 0x01 | key version (2 bytes, big-endian) | nonce (12) | ciphertext | tag (16),
AES-256-GCM with the associated data "slotsense:v1|<tenant>|<table>|<column>|<row id>", so a value copied to
another tenant, table, column or row fails to open.

Blind index of a `_bidx` column: HMAC-SHA256(index key, domain || 0x00 || normalised value), 32 bytes. The
domain label keeps the same digits as a phone number and as a WhatsApp ID apart; the per-tenant key keeps one
tenant's index of a number apart from another's.
"""

import hashlib
import hmac
import os
import re
from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

import phonenumbers
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

type BlindIndexDomain = Literal[
    "phone", "wa_id", "telegram_chat", "email", "claim_subject", "erasure_subject"
]

FORMAT_V1: Final = 0x01
NONCE_BYTES: Final = 12
TAG_BYTES: Final = 16
HEADER_BYTES: Final = 1 + 2 + NONCE_BYTES
MAX_KEY_VERSION: Final = 32767  # tenant_data_keys.key_version is a smallint
# Row ids are UUIDs or short opaque keys our code makes; the separator would let one forge another's data.
_MAX_ROW_ID: Final = 128
_IDENTIFIER: Final = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_WA_ID: Final = re.compile(r"[0-9]{6,20}")
_TELEGRAM_CHAT: Final = re.compile(r"-?[0-9]{1,20}")
_MAX_EMAIL: Final = 254


class CipherError(Exception):
    """A ciphertext that does not open for this tenant, field and row, or is not one of ours. The text is
    fixed: it never quotes the bytes."""


@dataclass(frozen=True, slots=True)
class Field:
    """An encrypted column, named as the table and column it is stored in."""

    table: str
    column: str

    def __post_init__(self) -> None:
        if not (_IDENTIFIER.fullmatch(self.table) and _IDENTIFIER.fullmatch(self.column)):
            raise ValueError("table and column must each be a lowercase SQL identifier")


@dataclass(frozen=True, slots=True)
class Sealed:
    """What to store: the `_ct` value and its key version (`enc_key_version`)."""

    ciphertext: bytes
    key_version: int


@dataclass(frozen=True, slots=True)
class BlindIndex:
    """What to store: the `_bidx` value and its key version (`bidx_key_version`)."""

    value: bytes
    key_version: int


def associated_data(tenant_id: UUID, field: Field, row_id: UUID | str) -> bytes:
    row = str(row_id)
    if not 0 < len(row) <= _MAX_ROW_ID or "|" in row:
        raise ValueError(f"a row id is 1 to {_MAX_ROW_ID} characters without '|'")
    return f"slotsense:v1|{tenant_id}|{field.table}|{field.column}|{row}".encode()


def seal(key: bytes, key_version: int, aad: bytes, plaintext: bytes) -> bytes:
    if not 1 <= key_version <= MAX_KEY_VERSION:
        raise ValueError("key version out of range")
    nonce = os.urandom(NONCE_BYTES)
    header = bytes([FORMAT_V1]) + key_version.to_bytes(2, "big") + nonce
    return header + AESGCM(key).encrypt(nonce, plaintext, aad)


def key_version_of(ciphertext: bytes) -> int:
    """The key version an envelope names; raises CipherError for anything that is not an envelope."""
    if len(ciphertext) < HEADER_BYTES + TAG_BYTES or ciphertext[0] != FORMAT_V1:
        raise CipherError("not an encrypted field value")
    return int.from_bytes(ciphertext[1:3], "big")


def open_sealed(key: bytes, aad: bytes, ciphertext: bytes) -> bytes:
    key_version_of(ciphertext)
    nonce = ciphertext[3:HEADER_BYTES]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext[HEADER_BYTES:], aad)
    except InvalidTag:
        raise CipherError("the value does not open for this tenant, field and row") from None


def normalise(domain: str, value: str) -> str:
    """The one spelling of `value` that is hashed (data LLD 5.6). Raises ValueError, never quoting the value.

    A phone number must already be E.164: callers normalise it with `normalise_phone` when they validate the
    input, so a second, different normaliser here can never make two indexes of one number.
    """
    match domain:
        case "phone":
            try:
                parsed = phonenumbers.parse(value, None)
            except phonenumbers.NumberParseException:
                raise ValueError("not a phone number in its E.164 domain") from None
            e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
            if e164 != value or not phonenumbers.is_valid_number(parsed):
                raise ValueError("not a phone number in its E.164 domain")
            return value
        case "wa_id":
            if not _WA_ID.fullmatch(value):
                raise ValueError("not a WhatsApp ID in its digits-only domain")
            return value
        case "telegram_chat":
            if not _TELEGRAM_CHAT.fullmatch(value):
                raise ValueError("not a Telegram chat ID in its decimal domain")
            return str(int(value))
        case "email":
            lowered = value.strip().lower()
            local, at, host = lowered.partition("@")
            if (
                not (at and local and host)
                or "@" in host
                or len(lowered) > _MAX_EMAIL
                or not lowered.isprintable()
            ):
                raise ValueError("not an email address in its domain")
            return lowered
        case "claim_subject":
            # The caller's own spelling: a folded name and an ISO date (profile claims, revision 0049).
            if not value or "\x00" in value:
                raise ValueError("not a claim subject in its domain")
            return value
        case "erasure_subject":
            # An erased person's or account's id in its canonical text: the erasure's audit row and the
            # backups' replay entry hold this hash, never the id (data LLD 5.3, 5.4).
            try:
                canonical = str(UUID(value))
            except ValueError:
                raise ValueError("not a subject id in its domain") from None
            if canonical != value:
                raise ValueError("not a subject id in its domain")
            return value
        case _:
            raise ValueError("unknown blind index domain")


def blind_index(key: bytes, domain: BlindIndexDomain, value: str) -> bytes:
    message = domain.encode() + b"\x00" + normalise(domain, value).encode()
    return hmac.new(key, message, hashlib.sha256).digest()
