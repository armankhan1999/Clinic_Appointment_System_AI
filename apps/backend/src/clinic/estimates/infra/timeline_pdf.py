"""The cashless case timeline as a PDF (E20-S06-AC4; D-90 ReportLab 5.2.0).

Every step with its time in UTC and in the hospital's zone, who recorded it and from where (the HIS or the
desk), corrections included and voided steps marked. The standard PDF fonts cover Latin-1 only, so other
characters are shown as "?" rather than dropped silently. The patient's name is not printed: the case number
identifies the case to the insurer and the hospital.
"""

import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
from zoneinfo import ZoneInfo

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

TITLE: Final = "Cashless insurance case timeline"
MARGIN: Final = 56.0
LINE: Final = 15.0
WIDTH: Final = 95


@dataclass(frozen=True, slots=True)
class TimelineStep:
    label: str
    recorded_at: datetime  # UTC
    source: str
    actor: str
    detail: str | None
    voided: bool


@dataclass(frozen=True, slots=True)
class TimelineContent:
    hospital_name: str
    branch_name: str
    reference: str
    payer_name: str
    status: str
    zone: ZoneInfo
    steps: Sequence[TimelineStep]
    exported_at: datetime  # UTC


def render_timeline(content: TimelineContent) -> bytes:
    buffer = io.BytesIO()
    pdf = Canvas(buffer, pagesize=A4, invariant=1, pageCompression=0)
    pdf.setTitle(f"{TITLE} {content.reference}")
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

    zone_name = content.zone.key
    write(content.hospital_name, font="Helvetica-Bold", size=14, gap=20)
    write(TITLE, font="Helvetica-Bold", size=16, gap=26)
    for label, value in (
        ("Case", content.reference),
        ("Branch", content.branch_name),
        ("Payer", content.payer_name),
        ("Status", content.status.replace("_", " ")),
        ("Exported", _both(content.exported_at, content.zone)),
        ("Times", f"UTC, and local time in {zone_name}; recorded by the SlotSense AI server clock"),
    ):
        write(f"{label}: {value}")
    y -= LINE
    if not content.steps:
        write("No steps have been recorded on this case.")
    for number, step in enumerate(content.steps, start=1):
        mark = " (voided by a correction)" if step.voided else ""
        write(f"{number}. {step.label}{mark}", font="Helvetica-Bold")
        write(f"   {_both(step.recorded_at, content.zone)}")
        write(f"   Recorded by {step.actor}, source: {'HIS' if step.source == 'his' else 'desk'}")
        if step.detail:
            write(f"   {step.detail}")
        y -= 4
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _both(moment: datetime, zone: ZoneInfo) -> str:
    utc = moment.astimezone(UTC)
    local = moment.astimezone(zone)
    return f"{utc:%d %b %Y %H:%M:%S} UTC / {local:%d %b %Y %H:%M:%S} {local.tzname() or zone.key}"


def _latin(text: str) -> str:
    return "".join(char if char.isprintable() and ord(char) < 256 else "?" for char in text)


def _wrapped(text: str) -> list[str]:
    words, lines, current = text.split(" "), [], ""
    for word in words:
        if current and len(current) + 1 + len(word) > WIDTH:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}" if current else word
    return [*lines, current] if current else lines or [""]
