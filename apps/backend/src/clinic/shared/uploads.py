"""Checks an uploaded file before it is stored and keeps it in quarantine (P7-S10-AC5; ADR-211; CTL-55).

Each feature declares an `UploadPolicy`: which types it takes and how large a file may be. The type the client
declares, the type of the content and the size must all pass, otherwise the answer is a 422 and nothing is
stored. An accepted file is stored under the tenant's quarantine prefix. There is no malware scanner yet, so
nothing takes it out again: every object store refuses to read from quarantine (`ObjectStore.get`).

A file name is not a parameter on purpose. It is often a patient's name and never a path: the object gets an
id of its own.

The check proves what a file is, not that it is harmless. A valid image can carry text that a browser would
run as HTML, so whoever serves a file later sends this `content_type` with `nosniff` (CTL-55).
"""

import asyncio
import hashlib
import io
import re
import struct
import uuid
import zipfile
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol
from uuid import UUID

from clinic.shared.errors import FieldProblem, ValidationProblem
from clinic.shared.object_store import QUARANTINE, ObjectKey, ObjectStore
from clinic.shared.tenancy import current_tenant

CHUNK_BYTES: Final = 64 * 1024
# The list of contents of an Office file is far smaller; a longer one would only cost time to read.
MAX_ARCHIVE_LIST_BYTES: Final = 256 * 1024


class FileType(StrEnum):
    """Every type a feature may allow. SVG and HTML are missing because both can run scripts: SVG logos need
    the sanitiser of E05-S06-AC4 first."""

    PDF = "application/pdf"
    PNG = "image/png"
    JPEG = "image/jpeg"
    DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    CSV = "text/csv"


@dataclass(frozen=True, slots=True)
class UploadPolicy:
    """What one feature accepts. `max_bytes` also bounds memory, which holds the file until it is stored."""

    types: frozenset[FileType]
    max_bytes: int

    def __post_init__(self) -> None:
        if not self.types or self.max_bytes < 1:
            raise ValueError("an upload policy needs at least one type and a size limit")


class ByteSource(Protocol):
    """An upload as it arrives, for example Starlette's `UploadFile`."""

    async def read(self, size: int, /) -> bytes: ...


@dataclass(frozen=True, slots=True)
class QuarantinedUpload:
    """A stored file that waits for its malware scan; the fields are those of `clinic.documents`."""

    object_id: UUID
    content_type: FileType
    size_bytes: int
    sha256: bytes


async def quarantine_upload(
    store: ObjectStore,
    policy: UploadPolicy,
    source: ByteSource,
    *,
    declared_type: str,
    declared_size: int | None = None,
) -> QuarantinedUpload:
    """Stores the file for the current tenant, or raises `ValidationProblem` with nothing stored."""
    tenant_id = current_tenant().tenant_id
    essence = declared_type.partition(";")[0].strip().lower()
    if essence not in policy.types:
        raise _refused("type_not_allowed", f"Must be one of: {', '.join(sorted(policy.types))}.")
    if declared_size is not None and declared_size > policy.max_bytes:
        raise _too_large(policy)
    data = await _read(source, policy)
    if not data:
        raise _refused("empty", "The file is empty.")
    if declared_size is not None and declared_size != len(data):
        raise _refused(
            "size_mismatch", "The file is not as large as it was said to be. Please send it again."
        )
    found, sha256 = await asyncio.to_thread(_inspect, data)
    if found is None or found != essence:
        raise _refused("content_mismatch", "The file's content is not of the type it was sent as.")
    object_id = uuid.uuid7()
    await store.put(ObjectKey(tenant_id, QUARANTINE, object_id), data)
    return QuarantinedUpload(object_id, found, len(data), sha256)


def _refused(code: str, message: str) -> ValidationProblem:
    return ValidationProblem("The file was not accepted.", [FieldProblem("/file", code, message)])


def _too_large(policy: UploadPolicy) -> ValidationProblem:
    return _refused("too_large", f"Must be at most {policy.max_bytes} bytes.")


async def _read(source: ByteSource, policy: UploadPolicy) -> bytes:
    data = bytearray()
    while chunk := await source.read(CHUNK_BYTES):
        data += chunk
        if len(data) > policy.max_bytes:
            raise _too_large(policy)
    return bytes(data)


def _inspect(data: bytes) -> tuple[FileType | None, bytes]:
    return detected_type(data), hashlib.sha256(data).digest()


_PNG_START: Final = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
_PNG_END: Final = b"\x00\x00\x00\x00IEND\xaeB`\x82"
_JPEG: Final = re.compile(rb"\xff\xd8\xff[\xc0-\xfe]")
_PDF: Final = re.compile(rb"%PDF-[0-9]\.[0-9]")
# PDF readers also open a file whose header starts later than this module allows, up to here.
_PDF_HEADER_SEARCH_BYTES: Final = 1024
_ZIP: Final = b"PK\x03\x04"


def detected_type(data: bytes) -> FileType | None:
    """The type the content is, judged from the bytes and never from what the client said.

    None when it is none of `FileType`, when it is damaged, when it is a second type as well (an archive
    behind an image, a PDF inside one), and for an Office file with macros.
    """
    if data.startswith(_ZIP):
        return _office_type(data)
    if zipfile.is_zipfile(io.BytesIO(data)):
        return None
    if _PDF.match(data):
        return FileType.PDF
    if b"%PDF-" in data[:_PDF_HEADER_SEARCH_BYTES]:
        return None
    if data.startswith(_PNG_START):
        return FileType.PNG if data.endswith(_PNG_END) else None
    if _JPEG.match(data):  # cameras append data of their own, so the end says nothing
        return FileType.JPEG
    return FileType.CSV if _is_table_text(data) else None


_CONTROL_CHARACTER: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _is_table_text(data: bytes) -> bool:
    """CSV has no signature: it is UTF-8 text that is not markup."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    return not text.lstrip().startswith("<") and _CONTROL_CHARACTER.search(text) is None


_OFFICE_FOLDERS: Final = {b"word/": FileType.DOCX, b"xl/": FileType.XLSX}
_MACROS: Final = re.compile(rb"/vbaproject\.bin$|^xl/macrosheets/")


def _office_type(data: bytes) -> FileType | None:
    names = _archive_names(data)
    if b"[content_types].xml" not in names or any(_MACROS.search(name) for name in names):
        return None
    found = {folder for folder in _OFFICE_FOLDERS if any(name.startswith(folder) for name in names)}
    return _OFFICE_FOLDERS[found.pop()] if len(found) == 1 else None


# The two records of APPNOTE.TXT 4.3.12 and 4.3.16 that list an archive's contents.
_LISTED_FILE: Final = struct.Struct("<4s24xHHH12x")  # signature, lengths of name, extra field and comment
_END_OF_LIST: Final = struct.Struct("<4s8xIIH")  # signature, size and offset of the list, comment length
_ZIP64_LOCATOR: Final = b"PK\x06\x07"
_ZIP64_LOCATOR_BYTES: Final = 20


def _archive_names(data: bytes) -> set[bytes]:
    """The lower-case names in an archive's list of contents.

    Empty unless the file is one plain archive from its first to its last byte, so nothing can be in front of
    it, behind it or in its comment. Nothing is decompressed.
    """
    end = len(data) - _END_OF_LIST.size
    if end < 0:
        return set()
    signature, list_bytes, at, comment_bytes = _END_OF_LIST.unpack_from(data, end)
    if signature != b"PK\x05\x06" or comment_bytes or at + list_bytes != end:
        return set()
    if list_bytes > MAX_ARCHIVE_LIST_BYTES or data[end - _ZIP64_LOCATOR_BYTES :].startswith(_ZIP64_LOCATOR):
        return set()
    names = set()
    while at < end:
        if at + _LISTED_FILE.size > end:
            return set()
        signature, name_bytes, extra_bytes, comment_bytes = _LISTED_FILE.unpack_from(data, at)
        if signature != b"PK\x01\x02":
            return set()
        at += _LISTED_FILE.size
        names.add(data[at : at + name_bytes].lower())
        at += name_bytes + extra_bytes + comment_bytes
    return names if at == end else set()
