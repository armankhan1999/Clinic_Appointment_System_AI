"""Uploads are checked before storage and wait in quarantine (P7-S10-T05; P7-S10-AC5; ADR-211; CTL-55)."""

import contextvars
import hashlib
import io
import json
import struct
import tracemalloc
import zipfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from clinic.shared.errors import (
    MissingTenantContext,
    PayloadTooLargeError,
    ProblemError,
    UnsupportedMediaTypeError,
)
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.object_store import ObjectKey, QuarantinedObjectError
from clinic.shared.observability import configure_logging
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope
from clinic.shared.uploads import (
    CHUNK_BYTES,
    MAX_PACKAGE_XML_BYTES,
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
ROOT_RELATIONSHIPS = "_rels/.rels"
DOCX_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
XLSX_MAIN = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
PPTX_MAIN = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
STRICT_TO_MAIN = "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument"
TO_MAIN = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
NOTHING: Mapping[str, str] = {}


def content_types(parts: Mapping[str, str], extensions: Mapping[str, str] = NOTHING) -> str:
    known = {"rels": "application/vnd.openxmlformats-package.relationships+xml", "xml": "application/xml"}
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        + "".join(
            f'<Default Extension="{extension}" ContentType="{of}"/>'
            for extension, of in {**known, **extensions}.items()
        )
        + "".join(f'<Override PartName="/{part}" ContentType="{of}"/>' for part, of in parts.items())
        + "</Types>"
    )


def relationships(*targets: tuple[str, str]) -> str:
    """Each target as (relationship type, target)."""
    return (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{number}" Type="{of}" Target="{target}"/>'
            for number, (of, target) in enumerate(targets)
        )
        + "</Relationships>"
    )


def package(
    main: str,
    main_type: str,
    files: Mapping[str, str | bytes] = NOTHING,
    *,
    first: Mapping[str, bytes] | None = None,
    parts: Mapping[str, str] = NOTHING,
    extensions: Mapping[str, str] = NOTHING,
    stream: bool = False,
) -> bytes:
    """An Office file. `files` adds to it or replaces what it would hold; `first` is stored uncompressed in
    front; `stream` writes the sizes behind each file, as a program does that cannot seek."""

    class Pipe(io.BytesIO):
        def seekable(self) -> bool:
            return not stream

        def seek(self, *_: object) -> int:
            raise io.UnsupportedOperation

        def tell(self) -> int:
            if stream:
                raise io.UnsupportedOperation
            return super().tell()

    file = Pipe() if stream else io.BytesIO()
    content: dict[str, str | bytes] = {
        CONTENT_TYPES: content_types({main: main_type, **parts}, extensions),
        ROOT_RELATIONSHIPS: relationships((TO_MAIN, main)),
        main: "<main/>" * 20,
        **files,
    }
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as made:
        for name, stored_data in (first or {}).items():
            made.writestr(name, stored_data, zipfile.ZIP_STORED)
        for name, data in content.items():
            made.writestr(name, data)
    return file.getvalue()


def docx(files: Mapping[str, str | bytes] = NOTHING, **options: Any) -> bytes:
    return package("word/document.xml", options.pop("main_type", DOCX_MAIN), files, **options)


def xlsx(files: Mapping[str, str | bytes] = NOTHING, **options: Any) -> bytes:
    return package("xl/workbook.xml", options.pop("main_type", XLSX_MAIN), files, **options)


def with_gap(data: bytes, at: int, filler: bytes) -> bytes:
    """The archive with `filler` put in at `at` and every offset corrected, so that it still opens."""
    end = len(data) - 22
    list_at = struct.unpack_from("<I", data, end + 16)[0]
    listed, position = bytearray(data[list_at:end]), 0
    while position < len(listed):
        offset = struct.unpack_from("<I", listed, position + 42)[0]
        struct.pack_into("<I", listed, position + 42, offset + len(filler) * (offset >= at))
        position += 46 + sum(struct.unpack_from("<HHH", listed, position + 28))
    last = bytearray(data[end:])
    struct.pack_into("<I", last, 16, list_at + len(filler))
    made = data[:at] + filler + data[at:list_at] + bytes(listed) + bytes(last)
    with zipfile.ZipFile(io.BytesIO(made)) as opened:
        assert opened.testzip() is None
    return made


DOCX = docx({"word/styles.xml": "<styles/>"})
XLSX = xlsx({"xl/worksheets/sheet1.xml": "<sheet/>"})
HIDDEN = archive("payload.class").partition(b"PK\x01\x02")[0]  # a file that no list of contents names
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


STATUSES = {
    "type_not_allowed": (415, "UNSUPPORTED_MEDIA_TYPE"),
    "content_mismatch": (415, "UNSUPPORTED_MEDIA_TYPE"),
    "too_large": (413, "PAYLOAD_TOO_LARGE"),
    "empty": (422, "VALIDATION_ERROR"),
    "size_mismatch": (422, "VALIDATION_ERROR"),
}


async def refused(
    store: LocalObjectStore, data: bytes, declared: str, policy: UploadPolicy = ANY_TYPE, **options: Any
) -> tuple[str, str]:
    """The one entry of `errors[]` as (code, message); its code decides the status."""
    with pytest.raises(ProblemError) as caught:
        await quarantine_upload(store, policy, Source(data), declared_type=declared, **options)
    [error] = caught.value.extensions["errors"]
    assert error["pointer"] == "/file"
    assert (caught.value.status, caught.value.code) == STATUSES[error["code"]]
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
    with pytest.raises(UnsupportedMediaTypeError) as caught:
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
        (FileType.DOCX, archive(CONTENT_TYPES, ROOT_RELATIONSHIPS, "word/document.xml")),
        (FileType.DOCX, package("ppt/presentation.xml", PPTX_MAIN)),
        (FileType.DOCX, docx({"xl/workbook.xml": "<workbook/>"}, parts={"xl/workbook.xml": XLSX_MAIN})),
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
        (FileType.DOCX, DOCX[:-2] + struct.pack("<H", len(HTML)) + HTML),
        (FileType.DOCX, docx(first={"word/media/a.bin": PDF})),
        (FileType.DOCX, docx(first={"word/media/a.bin": b"\n" * 900 + PDF})),
        (FileType.DOCX, with_gap(DOCX, 0, HIDDEN)),
        (FileType.DOCX, with_gap(DOCX, DOCX.index(b"PK\x03\x04", 4), HTML)),
        (FileType.DOCX, with_gap(DOCX, DOCX.index(b"PK\x01\x02"), HIDDEN)),
    ],
)
async def test_a_file_that_is_two_types_at_once_is_neither(
    store: LocalObjectStore, root: Path, declared: str, data: bytes
) -> None:
    code, _ = await refused(store, data, declared)
    assert (code, stored(root)) == ("content_mismatch", [])


def test_a_file_of_another_kind_may_be_inside_an_office_file() -> None:
    """The two cases above without what makes them a second type: the check is not only strict."""
    assert detected_type(docx(first={"word/media/a.bin": b"\n" * 2000 + PDF})) is FileType.DOCX
    assert detected_type(docx({"word/embeddings/a.xlsx": XLSX, "word/media/a.pdf": PDF})) is FileType.DOCX


@pytest.mark.parametrize(
    "part", ["xl/vbaProject.bin", "xl/VBAPROJECT.BIN", "xl/macrosheets/sheet1.xml", "word/vbaProject.bin"]
)
async def test_an_office_file_with_macros_is_refused(store: LocalObjectStore, part: str) -> None:
    made, declared = (xlsx, FileType.XLSX) if part.startswith("xl/") else (docx, FileType.DOCX)
    assert (await refused(store, made({part: "x"}), declared))[0] == "content_mismatch"


OFFICE_2006 = "http://schemas.microsoft.com/office/2006/relationships"


@pytest.mark.parametrize(
    "data",
    [
        docx({"word/a.dat": OLE}, parts={"word/a.dat": "application/vnd.ms-office.vbaProject"}),
        docx({"word/a.dat": OLE}, parts={"word/a.dat": "APPLICATION/VND.MS-OFFICE.VBAPROJECT"}),
        docx({"word/a.dat": OLE}, parts={"word/a.dat": "application/vnd.ms-office.&#118;baProject"}),
        docx({"word/a.dat": OLE}, extensions={"dat": "application/vnd.ms-office.vbaProject"}),
        docx(
            {
                "word/a.dat": OLE,
                "word/_rels/document.xml.rels": relationships((f"{OFFICE_2006}/vbaProject", "a.dat")),
            },
            extensions={"dat": "application/octet-stream"},
        ),
        xlsx({"xl/a.xml": "<a/>"}, parts={"xl/a.xml": "application/vnd.ms-excel.macrosheet+xml"}),
        xlsx({"xl/a.xml": "<a/>"}, parts={"xl/a.xml": "application/vnd.ms-excel.intlmacrosheet+xml"}),
        xlsx({"xl/_rels/workbook.xml.rels": relationships((f"{OFFICE_2006}/xlMacrosheet", "a.xml"))}),
        xlsx({"xl/_rels/workbook.xml.rels": relationships((f"{OFFICE_2006}/xlIntlMacrosheet", "a.xml"))}),
        xlsx({"xl/b/_RELS/a.xml.rels": relationships((f"{OFFICE_2006}/vbaProject", "a.dat"))}),
        docx({"word/a.docm": b"x"}, extensions={"docm": "application/vnd.ms-word.document.macroEnabled.12"}),
    ],
)
async def test_macros_under_another_name_are_refused(store: LocalObjectStore, data: bytes) -> None:
    """The name of a part means nothing to Office: its content type and its relationship do."""
    declared = FileType.XLSX if b"xl/workbook.xml" in data else FileType.DOCX
    assert (await refused(store, data, declared))[0] == "content_mismatch"


@pytest.mark.parametrize(
    "data",
    [
        docx(main_type="application/vnd.ms-word.document.macroEnabled.main+xml"),
        xlsx(main_type="application/vnd.ms-excel.sheet.macroEnabled.main+xml"),
        docx(main_type=DOCX_MAIN.replace("document.main", "template.main")),
        docx(main_type=f"{DOCX_MAIN}; a=b"),
        docx(main_type="application/xml"),
        docx({ROOT_RELATIONSHIPS: relationships()}),
        docx({ROOT_RELATIONSHIPS: relationships((TO_MAIN, "word/other.xml")), "word/other.xml": "<a/>"}),
        docx(
            {ROOT_RELATIONSHIPS: relationships((TO_MAIN, "word/document.xml"), (TO_MAIN, "word/other.xml"))}
        ),
        docx({ROOT_RELATIONSHIPS: relationships((f"{TO_MAIN}x", "word/document.xml"))}),
        docx({"word/second.xml": "<main/>"}, parts={"word/second.xml": DOCX_MAIN}),
    ],
)
def test_the_main_part_decides_and_must_be_exactly_one_without_macros(data: bytes) -> None:
    assert detected_type(data) is None


@pytest.mark.parametrize(
    "data",
    [
        docx({CONTENT_TYPES: content_types({}, {"xml": DOCX_MAIN})}),  # what System.IO.Packaging writes
        docx({ROOT_RELATIONSHIPS: relationships((TO_MAIN, "/word/document.xml"))}),
        docx({ROOT_RELATIONSHIPS: relationships((STRICT_TO_MAIN, "word/document.xml"))}),
        docx({"_rels/": b"", "word/": b"", "word/_rels/": b""}),
        docx({CONTENT_TYPES: b"\xef\xbb\xbf" + content_types({"word/document.xml": DOCX_MAIN}).encode()}),
        docx(stream=True),
    ],
)
def test_the_ways_office_programs_write_a_file_are_accepted(data: bytes) -> None:
    assert detected_type(data) is FileType.DOCX


GOOD_TYPES = content_types({"word/document.xml": DOCX_MAIN})


@pytest.mark.parametrize(
    "xml",
    [
        GOOD_TYPES.replace("<Types", '<!DOCTYPE Types [<!ENTITY a "b">]><Types'),
        GOOD_TYPES.replace("<Types", '<!DOCTYPE Types SYSTEM "http://127.0.0.1/a.dtd"><Types'),
        GOOD_TYPES.replace("</Types>", "<!-- <!ENTITY --></Types>"),
        GOOD_TYPES.replace("UTF-8", "UTF-16").replace("<Types", "<!DOCTYPE Types []><Types").encode("utf-16"),
        GOOD_TYPES.replace("UTF-8", "UTF-16")
        .replace("<Types", "<!DOCTYPE Types []><Types")
        .encode("utf-16-le"),
        GOOD_TYPES.removesuffix("</Types>"),
        GOOD_TYPES + "<Types/>",
        "",
    ],
)
def test_package_xml_with_a_dtd_or_errors_is_refused(xml: str | bytes) -> None:
    assert detected_type(docx({CONTENT_TYPES: xml})) is None
    assert detected_type(docx({"word/_rels/document.xml.rels": xml})) is None


@pytest.mark.parametrize("encoding", ["no-such", "utf-7", "zlib", "iso-8859-1"])
def test_package_xml_in_another_encoding_is_refused(encoding: str) -> None:
    """In UTF-7 `+ADw-` is `<`: a macro's content type could stand there as text."""
    assert detected_type(docx({CONTENT_TYPES: GOOD_TYPES.replace("UTF-8", encoding)})) is None
    assert detected_type(docx({CONTENT_TYPES: GOOD_TYPES.replace("UTF-8", "utf-8")})) is FileType.DOCX


def test_package_xml_cannot_unpack_to_more_than_the_limit() -> None:
    """Both parts count together, and what a part says of its own size is not believed."""
    padding = " " * (
        MAX_PACKAGE_XML_BYTES - len(GOOD_TYPES) - len(relationships((TO_MAIN, "word/document.xml")))
    )
    assert detected_type(docx({CONTENT_TYPES: GOOD_TYPES + padding})) is FileType.DOCX
    assert detected_type(docx({CONTENT_TYPES: GOOD_TYPES + padding + " "})) is None

    bomb = docx({CONTENT_TYPES: GOOD_TYPES + " " * (64 * 1024 * 1024)})
    size = struct.pack("<I", len(GOOD_TYPES) + 64 * 1024 * 1024)
    assert bomb.count(size) == 2
    for data in (bomb, bomb.replace(size, struct.pack("<I", len(GOOD_TYPES)))):
        tracemalloc.start()
        assert detected_type(data) is None
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert peak < 2 * MAX_PACKAGE_XML_BYTES


def patched(data: bytes, at: int, value: bytes) -> bytes:
    return data[:at] + value + data[at + len(value) :]


def listed_at(data: bytes, name: str) -> tuple[int, int]:
    """Where the header in front of a file and its entry in the list of contents start."""
    listed = data.rindex(name.encode()) - 46
    return struct.unpack_from("<I", data, listed + 42)[0], listed


def test_the_header_in_front_of_a_file_says_what_the_list_says() -> None:
    """One program reads the list of contents, another the headers in front of the files."""
    here, listed = listed_at(DOCX, "word/styles.xml")
    for field, size in {
        6: 2,
        8: 2,
        14: 4,
        18: 4,
        22: 4,
        30: 1,
    }.items():  # flags, method, checksum, sizes, name
        assert detected_type(patched(DOCX, here + field, bytes([DOCX[here + field] ^ 2]))) is None, (
            field,
            size,
        )
    same_in_both = patched(patched(DOCX, here + 6, b"\x02"), listed + 8, b"\x02")  # "best compression"
    assert detected_type(same_in_both) is FileType.DOCX
    here_stored, listed_stored = listed_at(stored := docx(first={"word/a.bin": b"hidden"}), "word/a.bin")
    for field in (0, 3):  # nothing is said to be in it, or more than there is
        shorter = patched(
            patched(stored, here_stored + 22, bytes([field])), listed_stored + 24, bytes([field])
        )
        assert detected_type(shorter) is None

    encrypted = patched(patched(DOCX, here + 6, b"\x01"), listed + 8, b"\x01")
    assert detected_type(encrypted) is None


def test_sizes_that_follow_the_file_leave_zeros_or_the_same_in_front() -> None:
    data = docx({"word/styles.xml": "<styles/>" * 9}, stream=True)
    here, listed = listed_at(data, "word/styles.xml")
    sizes = data[listed + 16 : listed + 28]
    assert data[here + 14 : here + 26] == bytes(12)
    assert detected_type(data) is FileType.DOCX
    assert detected_type(patched(data, here + 14, sizes)) is FileType.DOCX
    for field in (0, 4, 8):
        assert detected_type(patched(data, here + 14 + field, b"\x07")) is None
    record = data.index(b"PK\x07\x08", here)
    for field in (4, 8, 12):
        assert detected_type(patched(data, record + field, bytes([data[record + field] ^ 1]))) is None


@pytest.mark.parametrize(
    "name",
    [
        "word\\a.xml",
        "/word/a.xml",
        "word//a.xml",
        "word/./a.xml",
        "word/../a.xml",
        "../a.xml",
        "word/a.xml.",  # Windows drops the dot
        "word./a.xml",
        "word/a\x01.xml",
        "word/a\x7f.xml",
        "word/%61.xml",
        "word/%2E%2e/a.xml",
        "word%2Fa.xml",
        "word%5ca.xml",
        "word/a%00.xml",
        "word/a%.xml",
        "word/a%zz.xml",
        "word//",
    ],
)
def test_a_part_name_with_a_second_spelling_is_refused(name: str) -> None:
    """`replace` because zipfile itself rewrites some of these names."""
    plain = "n" * len(name)
    data = docx({plain: "" if name.endswith("/") else "x"})
    assert detected_type(data) is FileType.DOCX
    assert detected_type(data.replace(plain.encode(), name.encode())) is None


@pytest.mark.parametrize(
    "name", ["word/a b.xml", "word/a%20b.xml", "word/चित्र.png", "word/.a/b..c.xml", "word/"]
)
def test_other_part_names_are_accepted(name: str) -> None:
    assert detected_type(docx({name: ""})) is FileType.DOCX


def test_a_folder_holds_nothing_and_no_name_comes_twice() -> None:
    folder = docx({"word/media_": "x"})
    assert detected_type(folder) is FileType.DOCX
    assert detected_type(folder.replace(b"word/media_", b"word/media/")) is None

    for other in (b"[content_types].XML", b"[Content_Types].xm\0"):
        twice = docx({"[Content_Types].xm_": GOOD_TYPES})
        assert detected_type(twice) is FileType.DOCX
        assert detected_type(twice.replace(b"[Content_Types].xm_", other)) is None


UNICODE_PATH = struct.pack("<HHBI", 0x7075, 5 + 17, 1, 0) + b"word/document.xml"
PADDING = struct.pack("<HHHH", 0xA220, 8, 0xA028, 0) + bytes(4)


@pytest.mark.parametrize(
    ("extra", "accepted"),
    [
        (PADDING, True),
        (struct.pack("<HHIHHQQQ", 0x000A, 32, 0, 1, 24, 0, 0, 0), True),
        (struct.pack("<HHBI", 0x5455, 5, 1, 0), False),
        (PADDING + PADDING, True),
        (UNICODE_PATH, False),
        (PADDING + UNICODE_PATH, False),
        (struct.pack("<HHQQ", 0x0001, 16, 1, 1), False),  # ZIP64 sizes
        (struct.pack("<HH", 0x9901, 0), False),  # encryption
        (PADDING + b"\x00", False),
        (PADDING[:-1], False),
        (b"\x20\xa2", False),
        (struct.pack("<HH", 0xA220, 400), False),
    ],
)
def test_extra_fields_hold_times_or_padding_only(extra: bytes, accepted: bool) -> None:
    """Such a field can give a file another name or size for the programs that read it."""
    here, listed = listed_at(DOCX, "word/styles.xml")
    end = len(DOCX) - 22
    name = len("word/styles.xml")
    size = struct.pack("<H", len(extra))

    in_list = patched(DOCX, listed + 30, size)
    in_list = in_list[: listed + 46 + name] + extra + in_list[listed + 46 + name :]
    list_bytes = struct.unpack_from("<I", DOCX, end + 12)[0] + len(extra)
    in_list = patched(in_list, end + len(extra) + 12, struct.pack("<I", list_bytes))

    in_front = with_gap(patched(DOCX, here + 28, size), here + 30 + name, extra)
    for data in (in_list, in_front):
        assert (detected_type(data) is FileType.DOCX) is accepted


async def test_an_archive_cannot_make_the_check_expensive() -> None:
    """A list of contents this long is no Office file of ours; it is refused before it is read."""
    assert detected_type(docx({f"word/{number:05}.xml": "x" for number in range(6000)})) is None
    assert detected_type(docx({f"word/{number:05}.xml": "x" for number in range(1000)})) is FileType.DOCX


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


def with_last(**attributes: bytes) -> bytes:
    """DOCX and one file more, listed last, with a comment or extra fields."""
    last = zipfile.ZipInfo("word/last.xml")
    for name, value in attributes.items():
        setattr(last, name, value)
    file = io.BytesIO(DOCX)
    with zipfile.ZipFile(file, "a") as made:
        made.writestr(last, "x")
    return file.getvalue()


def test_a_listed_file_has_no_comment() -> None:
    assert detected_type(with_last()) is FileType.DOCX
    assert detected_type(with_last(comment=b"x")) is None


def test_an_archive_with_a_second_list_of_contents_is_refused() -> None:
    """ZIP64 readers follow a locator in front of the end record to another list than the one checked here. It
    can stand inside a field that is allowed."""
    data = with_last(extra=struct.pack("<HH", 0x000A, 20) + b"PK\x06\x07" + bytes(16))
    assert detected_type(data) is None
    assert detected_type(data.replace(b"PK\x06\x07", b"time")) is FileType.DOCX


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
    with pytest.raises(PayloadTooLargeError) as caught:
        await quarantine_upload(store, policy, endless, declared_type="text/csv", declared_size=10)
    [error] = caught.value.extensions["errors"]
    assert (error["code"], error["message"]) == ("too_large", "Must be at most 196608 bytes.")
    assert max(endless.reads) <= CHUNK_BYTES
    assert sum(endless.reads) <= policy.max_bytes + CHUNK_BYTES, "stops at the limit"

    declared_too_large = Source(CSV)
    with pytest.raises(PayloadTooLargeError):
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
    with pytest.raises(UnsupportedMediaTypeError) as caught:
        await quarantine_upload(store, PHOTOS, Source(b"Asha Rao 9876543210"), declared_type="image/png")
    with pytest.raises(UnsupportedMediaTypeError) as declared:
        await quarantine_upload(store, PHOTOS, Source(PNG), declared_type="asha-rao/x-ray")
    said = (
        json.dumps([caught.value.extensions, declared.value.extensions])
        + str(caught.value)
        + str(declared.value)
    )
    out = capsys.readouterr().out
    assert "asha" not in (said + out).lower()
    assert "98765" not in said + out
