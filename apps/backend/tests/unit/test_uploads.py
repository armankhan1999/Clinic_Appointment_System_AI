"""Uploads are checked before storage and wait in quarantine (P7-S10-T05; P7-S10-AC5; ADR-211; CTL-55)."""

import contextvars
import hashlib
import io
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from clinic.shared.errors import MissingTenantContext, ValidationProblem
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.object_store import ObjectKey, QuarantinedObjectError
from clinic.shared.observability import configure_logging
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope
from clinic.shared.uploads import (
    CHUNK_BYTES,
    FileType,
    UploadPolicy,
    detected_type,
    quarantine_upload,
)

from .messaging_doubles import TENANT_A, TENANT_B

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
EXIF_JPEG = b"\xff\xd8\xff\xe1\x00\x10Exif\x00\x00" + JPEG[20:]
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
CSV = "\ufeffdoctor,branch\r\nडॉ. आशा राव,Pune\r\n".encode()
SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>'
HTML = b"<!DOCTYPE html><script>alert(1)</script>"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600  # .doc, .xls and password-protected Office files


def archive(*names: str, comment: bytes = b"") -> bytes:
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as made:
        for name in names:
            made.writestr(name, "x" * 50)
        made.comment = comment
    return file.getvalue()


CONTENT_TYPES = "[Content_Types].xml"
DOCX = archive(CONTENT_TYPES, "_rels/.rels", "word/document.xml", "word/styles.xml")
XLSX = archive(CONTENT_TYPES, "_rels/.rels", "xl/workbook.xml", "xl/worksheets/sheet1.xml")
SAMPLES = {
    FileType.PDF: PDF,
    FileType.PNG: PNG,
    FileType.JPEG: JPEG,
    FileType.DOCX: DOCX,
    FileType.XLSX: XLSX,
    FileType.CSV: CSV,
}
ANY_TYPE = UploadPolicy(types=frozenset(FileType), max_bytes=1024 * 1024)
PHOTOS = UploadPolicy(types=frozenset({FileType.JPEG, FileType.PNG}), max_bytes=1024)


class Source:
    """An upload as it arrives: at most `size` bytes a read, and a record of how much was asked for."""

    def __init__(self, data: bytes) -> None:
        self._file = io.BytesIO(data)
        self.reads: list[int] = []

    async def read(self, size: int) -> bytes:
        self.reads.append(size)
        return self._file.read(size)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def store(root: Path) -> LocalObjectStore:
    return LocalObjectStore(root)


@pytest.fixture(autouse=True)
def tenant_a() -> Iterator[None]:
    with tenant_scope(context(TENANT_A)):
        yield


def context(tenant_id: UUID) -> TenantContext:
    actor = Actor(kind="staff", audit_id="0193f6c2-7d1e-7000-8000-000000000001")
    return TenantContext(tenant_id=tenant_id, actor=actor, source="staff", request_id="req-12345678")


def stored(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


async def refused(
    store: LocalObjectStore, data: bytes, declared: str, policy: UploadPolicy = ANY_TYPE, **options: Any
) -> tuple[str, str]:
    """The one entry of `errors[]` as (code, message)."""
    with pytest.raises(ValidationProblem) as caught:
        await quarantine_upload(store, policy, Source(data), declared_type=declared, **options)
    assert (caught.value.status, caught.value.code) == (422, "VALIDATION_ERROR")
    [error] = caught.value.extensions["errors"]
    assert error["pointer"] == "/file"
    return error["code"], error["message"]


# --- accepted: quarantine, and nowhere else ---


@pytest.mark.parametrize("file_type", list(FileType))
async def test_ac5_an_accepted_file_lands_in_its_tenants_quarantine(
    store: LocalObjectStore, root: Path, file_type: FileType
) -> None:
    data = SAMPLES[file_type]
    upload = await quarantine_upload(
        store, ANY_TYPE, Source(data), declared_type=file_type.value, declared_size=len(data)
    )
    assert stored(root) == [f"{TENANT_A}/quarantine/{upload.object_id}"]
    assert (root / stored(root)[0]).read_bytes() == data
    assert (upload.content_type, upload.size_bytes) == (file_type, len(data))
    assert upload.sha256 == hashlib.sha256(data).digest()
    assert upload.object_id.version == 7


async def test_ac5_nothing_can_read_a_file_out_of_quarantine(store: LocalObjectStore) -> None:
    """There is no scanner yet, so no code path may hand the file on as clean."""
    upload = await quarantine_upload(store, ANY_TYPE, Source(PDF), declared_type="application/pdf")
    key = ObjectKey(TENANT_A, "quarantine", upload.object_id)
    with pytest.raises(QuarantinedObjectError) as caught:
        await store.get(key, max_bytes=ANY_TYPE.max_bytes)
    assert not isinstance(caught.value, OSError), (
        "an outage is retried; this never becomes readable by waiting"
    )
    with pytest.raises(QuarantinedObjectError):
        await store.get(ObjectKey.parse(str(key)), max_bytes=ANY_TYPE.max_bytes)


async def test_each_tenant_has_its_own_quarantine_and_no_tenant_means_no_file(
    store: LocalObjectStore, root: Path
) -> None:
    with tenant_scope(context(TENANT_B)):
        upload = await quarantine_upload(store, ANY_TYPE, Source(PDF), declared_type="application/pdf")
    assert stored(root) == [f"{TENANT_B}/quarantine/{upload.object_id}"]

    source = Source(PDF)
    coroutine = quarantine_upload(store, ANY_TYPE, source, declared_type="application/pdf")
    with pytest.raises(MissingTenantContext):
        contextvars.Context().run(coroutine.send, None)
    assert (source.reads, len(stored(root))) == ([], 1)


@pytest.mark.parametrize("declared", ["IMAGE/PNG", "image/png; charset=binary", " image/png "])
async def test_the_declared_type_is_compared_without_case_or_parameters(
    store: LocalObjectStore, declared: str
) -> None:
    assert (
        await quarantine_upload(store, PHOTOS, Source(PNG), declared_type=declared)
    ).content_type == "image/png"


# --- refused before storage: declared type, detected type, size ---


@pytest.mark.parametrize(
    "declared",
    [
        "",
        "image/svg+xml",
        "text/html",
        "application/pdf",  # a type we know, but not of this feature
        "image/pngx",
        "image/png, text/html",
        "ximage/png",
        "image/*",
        "image",
        "application/octet-stream",
        "image/jpg",
    ],
)
async def test_ac5_a_declared_type_outside_the_features_list_is_refused_unread(
    store: LocalObjectStore, root: Path, declared: str
) -> None:
    source = Source(PNG)
    with pytest.raises(ValidationProblem) as caught:
        await quarantine_upload(store, PHOTOS, source, declared_type=declared)
    [error] = caught.value.extensions["errors"]
    assert (error["code"], error["message"]) == ("type_not_allowed", "Must be one of: image/jpeg, image/png.")
    assert (source.reads, stored(root)) == ([], [])


@pytest.mark.parametrize(
    ("declared", "data"),
    [
        ("image/png", JPEG),
        ("image/png", SVG),
        ("image/png", HTML),
        ("image/png", b"\x89PNG\r\n\x1a\n" + HTML),  # the signature alone is not a PNG
        ("image/png", PNG[:20] + HTML),
        ("image/png", PNG + HTML),  # anything after the end of the image
        ("image/jpeg", PNG),
        ("image/jpeg", b"\xff\xd8\xff"),
        ("image/jpeg", b"\xff\xd8" + HTML),
        ("image/jpeg", b"\xff\xd8\xff<script>"),
        ("application/pdf", HTML + PDF),
        ("application/pdf", b"\n" + PDF),
        ("application/pdf", b"%PDF-" + HTML),
        ("application/pdf", b"%!PS-Adobe-3.0"),
        ("text/csv", HTML),
        ("text/csv", b"\r\n  " + SVG),
        ("text/csv", b"\xef\xbb\xbf<html>"),
        ("text/csv", b"a,b\x00c"),
        ("text/csv", b"a,b\x1b[2J"),
        ("text/csv", "name\r\nJos\xe9".encode("latin-1")),
        ("text/csv", "a,b".encode("utf-16")),
        ("text/csv", b"%PDF-1.7\n%%EOF"),
        (FileType.DOCX, XLSX),
        (FileType.XLSX, DOCX),
        (FileType.DOCX, OLE),
        (FileType.DOCX, archive("word/document.xml")),
        (FileType.DOCX, archive(CONTENT_TYPES, "ppt/presentation.xml")),
        (FileType.DOCX, archive(CONTENT_TYPES, "word/document.xml", "xl/workbook.xml")),
        (FileType.DOCX, archive("a.txt", "b.exe")),
        (FileType.DOCX, b"PK\x03\x04" + b"\x00" * 100),
        (FileType.DOCX, b"PK\x05\x06" + b"\x00" * 18),  # an empty archive
    ],
)
async def test_ac5_content_that_is_not_the_declared_type_is_refused(
    store: LocalObjectStore, root: Path, declared: str, data: bytes
) -> None:
    assert await refused(store, data, declared) == (
        "content_mismatch", "The file's content is not of the type it was sent as.",
    )  # fmt: skip
    assert stored(root) == []


@pytest.mark.parametrize(
    ("declared", "data"),
    [
        ("application/pdf", PDF + DOCX),
        ("application/pdf", PDF + archive("payload.class")),
        ("image/png", PNG[:-12] + archive("payload.class") + PNG[-12:]),
        ("image/jpeg", JPEG + archive("payload.class")),
        ("image/jpeg", JPEG + archive("payload.class", comment=b"\xff\xd9" * 500)),
        ("image/jpeg", JPEG[:-2] + PDF + JPEG[-2:]),
        (FileType.DOCX, PDF + DOCX),
        (FileType.DOCX, DOCX + PDF),
        (FileType.DOCX, DOCX + HTML),
        (FileType.DOCX, HTML + DOCX),
        (FileType.DOCX, archive(CONTENT_TYPES, "word/document.xml", comment=HTML)),
    ],
)
async def test_a_file_that_is_two_types_at_once_is_neither(
    store: LocalObjectStore, root: Path, declared: str, data: bytes
) -> None:
    code, _ = await refused(store, data, declared)
    assert (code, stored(root)) == ("content_mismatch", [])


@pytest.mark.parametrize(
    "part", ["xl/vbaProject.bin", "xl/VBAPROJECT.BIN", "xl/macrosheets/sheet1.xml", "word/vbaProject.bin"]
)
async def test_an_office_file_with_macros_is_refused(store: LocalObjectStore, part: str) -> None:
    folder = part.partition("/")[0]
    main, declared = ("workbook.xml", FileType.XLSX) if folder == "xl" else ("document.xml", FileType.DOCX)
    data = archive(CONTENT_TYPES, f"{folder}/{main}", part)
    assert (await refused(store, data, declared))[0] == "content_mismatch"


async def test_an_archive_cannot_make_the_check_expensive() -> None:
    """A list of contents this long is no Office file of ours; it is refused before it is read."""
    data = archive(CONTENT_TYPES, "word/document.xml", *[f"word/{number:05}.xml" for number in range(6000)])
    assert detected_type(data) is None
    few = archive(CONTENT_TYPES, "word/document.xml", *[f"word/{number:05}.xml" for number in range(1000)])
    assert detected_type(few) is FileType.DOCX


def test_damaged_files_have_no_type_and_never_raise() -> None:
    for data in SAMPLES.values():
        for cut in range(0, len(data), 7):
            detected_type(data[:cut])
            detected_type(data[:cut] + b"\xff" * 4 + data[cut + 4 :])
    directory = DOCX.index(b"PK\x01\x02")
    for length in (b"\xff\xff", b"\x00\x00"):  # a name length that leaves the list of contents
        broken = DOCX[: directory + 28] + length + DOCX[directory + 30 :]
        assert detected_type(broken) is None
    assert detected_type(DOCX[:-2] + b"\x05\x00") is None, "the end promises a comment that is not there"


def test_an_archive_with_a_second_list_of_contents_is_refused() -> None:
    """ZIP64 readers follow a locator in front of the end record to another list than the one checked here."""
    last = zipfile.ZipInfo("word/styles.xml")
    last.comment = b"PK\x06\x07" + bytes(16)
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as made:
        made.writestr(CONTENT_TYPES, "x")
        made.writestr(last, "x")
    assert detected_type(file.getvalue()) is None
    assert detected_type(file.getvalue().replace(b"PK\x06\x07", b"note")) is FileType.DOCX


async def test_ac5_size_is_counted_not_believed(store: LocalObjectStore, root: Path) -> None:
    policy = UploadPolicy(types=frozenset({FileType.CSV}), max_bytes=3 * CHUNK_BYTES)
    largest = b"a" * policy.max_bytes
    assert (
        await quarantine_upload(store, policy, Source(largest), declared_type="text/csv")
    ).size_bytes == len(largest)
    before = stored(root)
    assert await refused(store, largest + b"a", "text/csv", policy) == (
        "too_large", "Must be at most 196608 bytes.",
    )  # fmt: skip

    endless = Source(b"a" * (50 * CHUNK_BYTES))
    with pytest.raises(ValidationProblem) as caught:
        await quarantine_upload(store, policy, endless, declared_type="text/csv", declared_size=10)
    [error] = caught.value.extensions["errors"]
    assert (error["code"], error["message"]) == ("too_large", "Must be at most 196608 bytes.")
    assert max(endless.reads) <= CHUNK_BYTES
    assert sum(endless.reads) <= policy.max_bytes + CHUNK_BYTES, "stops at the limit"

    declared_too_large = Source(CSV)
    with pytest.raises(ValidationProblem):
        await quarantine_upload(
            store, policy, declared_too_large, declared_type="text/csv", declared_size=policy.max_bytes + 1
        )
    assert declared_too_large.reads == [], "what says it is too large is not read"
    assert (await refused(store, CSV, "text/csv", declared_size=len(CSV) - 1))[0] == "size_mismatch"
    assert (await refused(store, CSV, "text/csv", declared_size=len(CSV) + 1))[0] == "size_mismatch"
    assert (await refused(store, b"", "text/csv"))[0] == "empty"
    assert (await refused(store, b"", "text/csv", declared_size=0))[0] == "empty"
    assert stored(root) == before


def test_a_policy_names_its_types_and_a_limit() -> None:
    with pytest.raises(ValueError, match="policy"):
        UploadPolicy(types=frozenset(), max_bytes=10)
    with pytest.raises(ValueError, match="policy"):
        UploadPolicy(types=frozenset({FileType.PDF}), max_bytes=0)


async def test_svg_and_html_have_no_type_at_all(store: LocalObjectStore) -> None:
    """Both can run scripts. SVG logos need the sanitiser of E05-S06-AC4 first; no feature can allow them."""
    assert {file_type.value for file_type in FileType}.isdisjoint({"image/svg+xml", "text/html"})
    assert (detected_type(SVG), detected_type(HTML)) == (None, None)


async def test_neither_the_answer_nor_the_log_holds_anything_of_the_file(
    store: LocalObjectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """`quarantine_upload` takes no file name: a name is often a patient's name, and never a path."""
    configure_logging("DEBUG")
    with pytest.raises(ValidationProblem) as caught:
        await quarantine_upload(store, PHOTOS, Source(b"Asha Rao 9876543210"), declared_type="image/png")
    with pytest.raises(ValidationProblem) as declared:
        await quarantine_upload(store, PHOTOS, Source(PNG), declared_type="asha-rao/x-ray")
    said = (
        json.dumps([caught.value.extensions, declared.value.extensions])
        + str(caught.value)
        + str(declared.value)
    )
    out = capsys.readouterr().out
    assert "asha" not in (said + out).lower()
    assert "98765" not in said + out
