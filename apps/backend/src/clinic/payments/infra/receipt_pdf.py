"""The payment receipt as a PDF (E19-S06-AC1; D-90 ReportLab 5.2.0, the only module that imports it).

It is a payment receipt, never a tax invoice: the tax tags are printed exactly as the HIS supplied them and
nothing is computed from them. The standard PDF fonts cover Latin-1 only, so other characters are shown
as "?" rather than dropped silently; amounts are written "INR" for the same reason.
"""

import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

TITLE: Final = "Payment receipt (not a tax invoice)"
MARGIN: Final = 56.0  # points, about 20 mm
LINE: Final = 16.0
WIDTH: Final = 92  # characters per wrapped line at 10 pt


@dataclass(frozen=True, slots=True)
class ReceiptContent:
    receipt_no: str
    hospital_name: str
    hospital_address: Sequence[str]
    amount_paise: int
    method: str
    gateway_payment_id: str
    paid_at: datetime  # already in the hospital's zone
    tax_tags: Mapping[str, object] = field(default_factory=dict)


def render_receipt(content: ReceiptContent) -> bytes:
    """The PDF's bytes. The same content gives the same bytes (`invariant`): a retry stores the same file."""
    buffer = io.BytesIO()
    pdf = Canvas(buffer, pagesize=A4, invariant=1, pageCompression=0)
    pdf.setTitle(TITLE)
    pdf.setAuthor(_latin(content.hospital_name))
    _, height = A4
    y = height - MARGIN

    def write(text: str, *, font: str = "Helvetica", size: float = 10.0, gap: float = LINE) -> None:
        nonlocal y
        for part in _wrapped(_latin(text)):
            pdf.setFont(font, size)
            pdf.drawString(MARGIN, y, part)
            y -= gap

    write(content.hospital_name, font="Helvetica-Bold", size=14, gap=20)
    for line in content.hospital_address:
        write(line)
    y -= LINE
    write(TITLE, font="Helvetica-Bold", size=16, gap=26)
    for label, value in (
        ("Receipt number", content.receipt_no),
        ("Date", content.paid_at.strftime("%d %b %Y, %H:%M")),
        ("Amount paid", inr(content.amount_paise)),
        ("Payment method", METHOD_LABELS.get(content.method, content.method)),
        ("Gateway payment ID", content.gateway_payment_id),
    ):
        write(f"{label}: {value}")
    y -= LINE
    write("Tax tags from the hospital's HIS", font="Helvetica-Bold", size=11)
    tags = [(key, value) for key, value in content.tax_tags.items() if key != "schema_version"]
    if not tags:
        write("None were supplied by the HIS for this payment.")
    for tag, given in tags:
        write(f"{tag}: {given}")
    y -= LINE
    write("This receipt confirms a payment. It is not a tax invoice; the hospital's HIS issues any.", size=9)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


METHOD_LABELS: Final = {"upi": "UPI", "card": "Card", "netbanking": "Net banking", "wallet": "Wallet"}


def inr(paise: int) -> str:
    rupees, rest = divmod(paise, 100)
    return f"INR {rupees:,}.{rest:02d}"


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
