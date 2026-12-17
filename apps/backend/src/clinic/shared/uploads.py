"""Checks an uploaded file before it is stored and keeps it in quarantine (P7-S10-AC5; ADR-211; CTL-55).

Each feature declares an `UploadPolicy`: which types it takes and how large a file may be. The type the client
declares, the type of the content and the size must all pass, otherwise nothing is stored. The answer is then
415 for the type, 413 for a file that is too large and 422 for one that is empty or incomplete.

An accepted file is stored under the tenant's quarantine prefix. There is no malware scanner yet, so nothing
takes it out again: every object store refuses to read from quarantine (`ObjectStore.get`).

A file name is not a parameter on purpose. It is often a patient's name and never a path: the object gets an
id of its own.

The check proves what a file is, not that it is harmless. A valid image can carry text that a browser would
run as HTML, so whoever serves a file later sends this `content_type` with `nosniff` (CTL-55).
"""

import asyncio
import hashlib
import io
import posixpath
import re
import struct
import uuid
import zipfile
import zlib
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, Final, Protocol
from uuid import UUID
from xml.parsers import expat

from clinic.shared.errors import (
    FieldProblem,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
    ValidationProblem,
)
from clinic.shared.object_store import QUARANTINE, ObjectKey, ObjectStore
from clinic.shared.tenancy import current_tenant

CHUNK_BYTES: Final = 64 * 1024
# The list of contents of an Office file is far smaller; a longer one would only cost time to read.
MAX_ARCHIVE_LIST_BYTES: Final = 256 * 1024
# The XML that says what an Office file is, unpacked and all parts together.
MAX_PACKAGE_XML_BYTES: Final = 1024 * 1024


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
    """Stores the file for the current tenant.

    Raises `UnsupportedMediaTypeError`, `PayloadTooLargeError` or `ValidationProblem` with nothing stored.
    Each has the reason in `errors[]`, so a form can show it at the file field.
    """
    tenant_id = current_tenant().tenant_id
    essence = declared_type.partition(";")[0].strip().lower()
    if essence not in policy.types:
        raise _wrong_type("type_not_allowed", f"Must be one of: {', '.join(sorted(policy.types))}.")
    if declared_size is not None and declared_size > policy.max_bytes:
        raise _too_large(policy)
    data = await _read(source, policy)
    if not data:
        raise _incomplete("empty", "The file is empty.")
    if declared_size is not None and declared_size != len(data):
        raise _incomplete(
            "size_mismatch", "The file is not as large as it was said to be. Please send it again."
        )
    found, sha256 = await asyncio.to_thread(_inspect, data)
    if found is None or found != essence:
        raise _wrong_type("content_mismatch", "The file's content is not of the type it was sent as.")
    object_id = uuid.uuid7()
    await store.put(ObjectKey(tenant_id, QUARANTINE, object_id), data)
    return QuarantinedUpload(object_id, found, len(data), sha256)


_REFUSED: Final = "The file was not accepted."


def _incomplete(code: str, message: str) -> ValidationProblem:
    return ValidationProblem(_REFUSED, [FieldProblem("/file", code, message)])


def _wrong_type(code: str, message: str) -> UnsupportedMediaTypeError:
    return UnsupportedMediaTypeError(_REFUSED, errors=[asdict(FieldProblem("/file", code, message))])


def _too_large(policy: UploadPolicy) -> PayloadTooLargeError:
    message = f"Must be at most {policy.max_bytes} bytes."
    return PayloadTooLargeError(_REFUSED, errors=[asdict(FieldProblem("/file", "too_large", message))])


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
    behind an image, a PDF inside one or in front of an archive), and for an Office file with macros.
    """
    pdf_at = data.find(b"%PDF-", 0, _PDF_HEADER_SEARCH_BYTES)
    if data.startswith(_ZIP):
        return _office_type(data) if pdf_at < 0 else None
    if zipfile.is_zipfile(io.BytesIO(data)):
        return None
    if pdf_at >= 0:
        return FileType.PDF if _PDF.match(data) else None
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


class _DamagedPackageError(ValueError):
    """The bytes are not one plain Office file that every program would read the same way."""


_CONTENT_TYPES: Final = "[content_types].xml"
_ROOT_RELATIONSHIPS: Final = "_rels/.rels"
_MAIN_PART_TYPES: Final = {f"{office}.main+xml": office for office in (FileType.DOCX, FileType.XLSX)}
_MAIN_PART_RELATIONSHIPS: Final = frozenset(
    {
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
        "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",  # the Strict variant
    }
)
# Office finds macros by content type and relationship, whatever the part is called: vbaProject, vbaData,
# macrosheet, intlMacrosheet and every macroEnabled type. The usual names are a second check.
_MACRO_TYPE: Final = re.compile(r"vba|macro", re.IGNORECASE)
_MACRO_NAME: Final = re.compile(r"/vbaproject\.bin$|^xl/macrosheets/")


def _office_type(data: bytes) -> FileType | None:
    try:
        return _package_type(data)
    except _DamagedPackageError, struct.error, zlib.error, expat.ExpatError:
        return None


def _package_type(data: bytes) -> FileType | None:
    """The type of the one main part, which the package's own relationship must lead to."""
    parts = _archive_parts(data)
    described = [
        name for name in parts if name == _CONTENT_TYPES or ("_rels/" in name and not name.endswith("/"))
    ]
    if sum(parts[name].size for name in described) > MAX_PACKAGE_XML_BYTES:
        return None
    xml = {name: _elements(_content(data, parts[name])) for name in described}
    declared = [
        attributes.get(key, "")
        for elements in xml.values()
        for _, attributes in elements
        for key in ("ContentType", "Type")
    ]
    if any(_MACRO_TYPE.search(value) for value in declared) or any(map(_MACRO_NAME.search, parts)):
        return None

    types = xml.get(_CONTENT_TYPES, [])
    of_part = {
        attributes.get("PartName", "").lower(): attributes.get("ContentType", "")
        for tag, attributes in types
        if tag == "Override"
    }
    of_extension = {
        attributes.get("Extension", "").lower(): attributes.get("ContentType", "")
        for tag, attributes in types
        if tag == "Default"
    }
    main_parts = {
        f"/{name}": _MAIN_PART_TYPES[content_type]
        for name in parts.keys() - {_CONTENT_TYPES}
        if (content_type := of_part.get(f"/{name}", of_extension.get(name.rpartition(".")[2])))
        in _MAIN_PART_TYPES
    }
    targets = [
        posixpath.normpath(posixpath.join("/", attributes.get("Target", ""))).lower()
        for _, attributes in xml.get(_ROOT_RELATIONSHIPS, [])
        if attributes.get("Type") in _MAIN_PART_RELATIONSHIPS
    ]
    return main_parts[targets[0]] if len(main_parts) == 1 and targets == list(main_parts) else None


def _elements(xml: bytes) -> list[tuple[str, dict[str, str]]]:
    """Every element as (name without prefix, attributes).

    Package XML has no DTD, so one with a DTD or an entity is refused before it is parsed. A NUL byte means
    UTF-16, which would hide both from this search. XML that names another encoding than UTF-8 is refused: a
    program that follows it could read elements where this one sees text.
    """
    if any(mark in xml for mark in (b"<!DOCTYPE", b"<!ENTITY", b"\0")):
        raise _DamagedPackageError
    found: list[tuple[str, dict[str, str]]] = []

    def check_encoding(_version: str, encoding: str | None, _standalone: int) -> None:
        if encoding is not None and encoding.lower() != "utf-8":
            raise _DamagedPackageError

    parser = expat.ParserCreate("utf-8")  # without it, expat looks up the named encoding first
    parser.XmlDeclHandler = check_encoding
    parser.StartElementHandler = lambda name, attributes: found.append((name.rpartition(":")[2], attributes))
    parser.Parse(xml, True)
    return found


@dataclass(frozen=True, slots=True)
class _Part:
    """Where a file is in the archive, and how it is packed."""

    at: int
    packed_size: int
    size: int
    method: int


def _content(data: bytes, part: _Part) -> bytes:
    """Unpacks at most one byte more than the size the archive states, so a wrong size costs nothing."""
    content = data[part.at : part.at + part.packed_size]
    if part.method == zipfile.ZIP_DEFLATED:
        content = zlib.decompressobj(-zlib.MAX_WBITS).decompress(content, part.size + 1)
    elif part.method != zipfile.ZIP_STORED:
        raise _DamagedPackageError
    if len(content) != part.size:
        raise _DamagedPackageError
    return content


# The records of APPNOTE.TXT 4.3.7, 4.3.12 and 4.3.16. Both headers: signature, flags, method, checksum,
# packed size, size, length of the name and of the extra fields; the listed one also: length of the comment,
# offset of the file. The end: signature, size and offset of the list, length of the comment.
_FILE_HEADER: Final = struct.Struct("<4s2xHH4xIIIHH")
_LISTED_FILE: Final = struct.Struct("<4s4xHH4xIIIHHH8xI")
_END_OF_LIST: Final = struct.Struct("<4s8xIIH")
_ZIP64_LOCATOR: Final = b"PK\x06\x07"
_ZIP64_LOCATOR_BYTES: Final = 20
_ENCRYPTED: Final = 1 << 0
_SIZES_FOLLOW: Final = 1 << 3  # the flag for a record with checksum and sizes behind the file (4.3.9)

_EXTRA_FIELD: Final = struct.Struct("<HH")
# Padding (0xA220) and times (0x000A), as files of Office have them. Google Docs writes no field, and
# LibreOffice only ZIP64 for files above 4 GB. Others can give a file a second name (0x7075) or size (0x0001).
_EXTRA_FIELDS: Final = frozenset({0xA220, 0x000A})

# A backslash, a control character, or an escape that is broken or never used: one of a letter, a digit,
# - . _ ~ or a separator. Names are in lower case here.
_SECOND_SPELLING: Final = re.compile(
    r"[\\\x00-\x1f\x7f]|%(?![0-9a-f]{2})|%(?:[01].|2[def]|3[0-9]|[46][1-9a-f]|[57][0-9a]|5[cf]|7[ef])"
)


def _archive_parts(data: bytes) -> dict[str, _Part]:
    """The files of an archive by lower-case name; nothing is unpacked.

    The archive must be its files one behind the other from the first byte, then the list of them, then its
    end. Bytes anywhere else could be another file, which a program finds that reads the archive another way.
    For the same reason both headers of a file must agree, and its name has one spelling only.
    """
    list_at, listed = _file_list(data)
    parts: dict[str, _Part] = {}
    at = 0
    for offset, name, flags, method, *sizes in sorted(listed):
        signature, flags_here, method_here, *sizes_here, name_bytes, extra_bytes = _FILE_HEADER.unpack_from(
            data, at
        )
        name_at = at + _FILE_HEADER.size
        content_at = name_at + name_bytes + extra_bytes
        if offset != at or signature != _ZIP or data[name_at : name_at + name_bytes] != name:
            raise _DamagedPackageError
        if (flags_here, method_here) != (flags, method) or flags & _ENCRYPTED:
            raise _DamagedPackageError
        _check_extra_fields(data[name_at + name_bytes : content_at])

        checksum, packed_size, size = sizes
        key = name.lower().decode("latin-1")  # any byte is a character; the names looked up are ASCII
        if key in parts or not _has_one_spelling(key) or (key.endswith("/") and size):
            raise _DamagedPackageError
        if method == zipfile.ZIP_STORED and packed_size != size:
            raise _DamagedPackageError
        parts[key] = _Part(content_at, packed_size, size, method)

        at = content_at + packed_size
        if flags & _SIZES_FOLLOW:
            if any(here not in (0, there) for here, there in zip(sizes_here, sizes, strict=True)):
                raise _DamagedPackageError
            at += _sizes_record_bytes(data, at, checksum, packed_size, size)
        elif sizes_here != sizes:
            raise _DamagedPackageError
    if at != list_at:
        raise _DamagedPackageError
    return parts


def _file_list(data: bytes) -> tuple[int, list[tuple[Any, ...]]]:
    """Where the list of contents starts, and what it says of each file: offset, name, flags, method,
    checksum, packed size and size."""
    end = len(data) - _END_OF_LIST.size
    signature, list_bytes, list_at, comment_bytes = _END_OF_LIST.unpack_from(data, end)
    if signature != b"PK\x05\x06" or comment_bytes or list_at + list_bytes != end:
        raise _DamagedPackageError
    if list_bytes > MAX_ARCHIVE_LIST_BYTES or data[end - _ZIP64_LOCATOR_BYTES :].startswith(_ZIP64_LOCATOR):
        raise _DamagedPackageError
    listed = []
    at = list_at
    while at < end:
        signature, *packing, name_bytes, extra_bytes, comment_bytes, offset = _LISTED_FILE.unpack_from(
            data, at
        )
        if signature != b"PK\x01\x02" or comment_bytes:
            raise _DamagedPackageError
        name_at = at + _LISTED_FILE.size
        at = name_at + name_bytes + extra_bytes
        _check_extra_fields(data[name_at + name_bytes : at])
        listed.append((offset, data[name_at : name_at + name_bytes], *packing))
    if at != end:
        raise _DamagedPackageError
    return list_at, listed


def _check_extra_fields(extra: bytes) -> None:
    at = 0
    while at < len(extra):
        kind, length = _EXTRA_FIELD.unpack_from(extra, at)
        at += _EXTRA_FIELD.size + length
        if kind not in _EXTRA_FIELDS or at > len(extra):
            raise _DamagedPackageError


def _has_one_spelling(name: str) -> bool:
    """A part name as Open Packaging Conventions allow it (ECMA-376 Part 2); a folder ends in a slash."""
    segments = name.removesuffix("/").split("/")
    return _SECOND_SPELLING.search(name) is None and all(
        segment and not segment.endswith(".") for segment in segments
    )


def _sizes_record_bytes(data: bytes, at: int, *sizes: int) -> int:
    """The length of the record behind a file: sizes of 8 or 4 bytes, with or without a signature."""
    for layout in ("<IQQ", "<III"):
        record = struct.pack(layout, *sizes)
        for signature in (b"PK\x07\x08", b""):
            if data.startswith(signature + record, at):
                return len(signature + record)
    raise _DamagedPackageError
