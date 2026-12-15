"""The queue table in code matches backend LLD 8.4, its source: names, type, visibility and receives.

Terraform (P4-S02-T01) and this table must describe the same queues, so the design is the one place to change.
"""

import re
from html import unescape
from pathlib import Path

import pytest

from clinic.shared.messaging.queue_table import QUEUES, queue_spec

LLD_8_4 = Path(__file__).resolve().parents[4] / "phase 2/source/lld/backend/part-11.html"
_ROW = re.compile(r'<tr id="q-(?P<name>[a-z-]+)">(?P<cells>.*?)</tr>')


def lld_rows() -> dict[str, tuple[bool, float, int]]:
    """name -> (fifo, visibility seconds, max receives) as the LLD table prints them."""
    rows = {}
    for row in _ROW.finditer(LLD_8_4.read_text(encoding="utf-8")):
        cells = [unescape(re.sub(r"<[^>]+>", "", cell)) for cell in row["cells"].split("</td>")]
        visibility = re.match(r"(\d+) s", cells[4])
        receives = re.match(r"\d+", cells[5])
        assert visibility is not None
        assert receives is not None
        rows[row["name"]] = (cells[1].startswith("FIFO"), float(visibility[1]), int(receives[0]))
    return rows


def test_the_table_holds_the_queues_of_the_lld_with_their_type_visibility_and_receives() -> None:
    expected = lld_rows()
    assert len(expected) == 16
    assert {
        name: (spec.fifo, spec.visibility_timeout_s, spec.max_receives) for name, spec in QUEUES.items()
    } == expected


def test_events_ordered_is_a_fifo_queue_with_five_receives() -> None:
    spec = queue_spec("events-ordered")
    assert (spec.fifo, spec.max_receives) == (True, 5)


def test_a_retry_waits_at_most_15_minutes_and_an_outbound_webhook_12_hours() -> None:
    caps = {name: spec.retry_cap_s for name, spec in QUEUES.items()}
    assert caps.pop("outbound-webhooks") == 12 * 3600
    assert set(caps.values()) == {15 * 60}


@pytest.mark.parametrize("name", ["", "Events", "events_ordered", "events-ordered.fifo", "unknown", "a b"])
def test_a_name_outside_the_table_is_not_a_queue(name: str) -> None:
    with pytest.raises(ValueError, match="queue name"):
        queue_spec(name)
