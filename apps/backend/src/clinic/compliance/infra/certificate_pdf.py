"""The erasure certificate as a PDF (E02-S06-AC3, AC4, AC5; data LLD 5.3 "Certificate"; D-90 ReportLab).

It names the request, never the person: no name, number or erased value is in it, only the request reference,
the subject's hash and what each store did. The standard PDF fonts cover Latin-1 only, so other characters are
shown as "?" rather than dropped silently.
"""

import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

TITLE: Final = "Certificate of erasure"
MARGIN: Final = 56.0  # points, about 20 mm
LINE: Final = 15.0
WIDTH: Final = 92  # characters per wrapped line at 10 pt


@dataclass(frozen=True, slots=True)
class StoreLine:
    store: str
    result: str
    finished_at: datetime | None  # already in the hospital's zone
    detail: str


@dataclass(frozen=True, slots=True)
class CertificateContent:
    hospital_name: str
    reference: str
    subject_hash: str
    approved_at: datetime  # already in the hospital's zone, as every time here
    deadline: datetime
    issued_at: datetime
    stores: Sequence[StoreLine]
    kept: Sequence[str]
    statements: Sequence[str]


def render_certificate(content: CertificateContent) -> bytes:
    """The PDF's bytes. The same content gives the same bytes (`invariant`)."""
    buffer = io.BytesIO()
    pdf = Canvas(buffer, pagesize=A4, invariant=1, pageCompression=0)
    pdf.setTitle(TITLE)
    pdf.setAuthor(_latin(content.hospital_name))
    _, height = A4
    y = height - MARGIN

    def write(text: str, *, font: str = "Helvetica", size: float = 10.0, gap: float = LINE) -> None:
        nonlocal y
        for part in _wrapped(_latin(text)):
            if y < MARGIN:
                pdf.showPage()
                y = height - MARGIN
            pdf.setFont(font, size)
            pdf.drawString(MARGIN, y, part)
            y -= gap

    write(content.hospital_name, font="Helvetica-Bold", size=14, gap=20)
    write(TITLE, font="Helvetica-Bold", size=16, gap=26)
    on_time = "yes" if content.issued_at <= content.deadline else "no"
    for label, value in (
        ("Request", content.reference),
        ("Subject reference (a one-way hash, not the person's details)", content.subject_hash),
        ("Approved", _when(content.approved_at)),
        ("Issued", _when(content.issued_at)),
        ("Deadline (30 days after approval)", f"{_when(content.deadline)}; met: {on_time}"),
    ):
        write(f"{label}: {value}")
    y -= LINE
    write("Each store", font="Helvetica-Bold", size=11)
    for store in content.stores:
        finished = _when(store.finished_at) if store.finished_at else "not run"
        write(f"{store.store}: {store.result}, {finished}. {store.detail}".rstrip(". ") + ".")
    y -= LINE
    write("Kept, and why", font="Helvetica-Bold", size=11)
    for kept in content.kept or ("Nothing was kept.",):
        write(kept)
    y -= LINE
    for statement in content.statements:
        write(statement, size=9, gap=13)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _when(moment: datetime) -> str:
    return moment.strftime("%d %b %Y, %H:%M %Z").strip()


def _latin(text: str) -> str:
    return "".join(char if char.isprintable() and ord(char) < 256 else "?" for char in text)


def _wrapped(text: str) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        if current and len(current) + 1 + len(word) > WIDTH:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}" if current else word
    return [*lines, current] if current else lines or [""]
