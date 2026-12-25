"""Strict base models and field types for every request (P7-S10-AC1, CTL-21, backend LLD 7.2).

An unknown field, a wrong type, or a value outside its declared length, range or pattern is a 422; nothing is
ignored or coerced. JSON bodies are strict: "5" is not a number and 1 is not a boolean. JSON has no type for
ids, dates and times, so those arrive as text, and the date and time types below accept only the format they
name. Query values always arrive as text, so `QueryParams` converts numbers and booleans.

`tests/unit/test_request_route_table.py` fails the build when a request model does not use these bases.
"""

import datetime as dt
import re
from typing import Annotated, Final
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    field_validator,
)
from pydantic_core import PydanticCustomError, PydanticKnownError

MAX_PAGE_SIZE: Final = 100
# The last page whose OFFSET still fits Postgres' bigint at the largest page size.
MAX_PAGE: Final = (2**63 - 1) // MAX_PAGE_SIZE
# Python's calendar minus the widest arithmetic on a request date: a time zone offset below, a seven-day week
# and an offset above. Outside it the services would raise OverflowError.
MIN_DATE: Final = dt.date.min + dt.timedelta(days=1)
MAX_DATE: Final = dt.date.max - dt.timedelta(days=8)


class StrictModel(BaseModel):
    """Inherit `RequestBody`, `PatchBody` or `QueryParams`, not this class."""

    # hide_input_in_errors: a rejected value can be a phone number or a password, so str(error) leaves it out.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class RequestBody(StrictModel):
    """A JSON body, or an object nested in one."""

    model_config = ConfigDict(strict=True)


class PatchBody(RequestBody):
    """A partial update: a field left out keeps its value. Null is refused: no field can be cleared."""

    @field_validator("*", mode="before")
    @classmethod
    def _refuse_null(cls, value: object) -> object:
        if value is None:
            raise PydanticCustomError("null_not_allowed", "Leave the field out to keep its value.")
        return value


class QueryParams(StrictModel):
    """The whole query string of an endpoint, declared as `Annotated[Model, Query()]`."""


class PageQuery(QueryParams):
    page: int = Field(default=1, ge=1, le=MAX_PAGE)
    page_size: int = Field(default=50, ge=1, le=MAX_PAGE_SIZE)


def _text_like(pattern: str) -> BeforeValidator:
    """Only text in this format. Pydantic alone would also read numbers as Unix timestamps or seconds."""
    expected = re.compile(pattern)

    def check(value: object) -> object:
        if not isinstance(value, str):
            raise PydanticKnownError("string_type")
        if expected.fullmatch(value) is None:
            raise PydanticKnownError("string_pattern_mismatch", {"pattern": pattern})
        return value

    return BeforeValidator(check)


_DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_MINUTE = r"[0-9]{2}:[0-9]{2}"

# Text a person typed: surrounding spaces are dropped before the length is checked, and NUL is refused because
# Postgres cannot store it. Every use adds its own max_length. Not for passwords, whose spaces count.
PlainText = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[^\x00]*$")]
Identifier = Annotated[UUID, Strict(False)]
# A room as the hospital names it, for example "14" or "OPD-3", shown to patients on screens and in messages:
# ASCII letters, digits, spaces, '/' and '-' only, so no dot and it cannot read as a link (security review);
# the database checks the same rule on doctor_branches.room (D-96).
Room = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=20, pattern=r"^[A-Za-z0-9][A-Za-z0-9 /-]*$"
    ),
]
# YYYY-MM-DD
IsoDate = Annotated[dt.date, Strict(False), Field(ge=MIN_DATE, le=MAX_DATE), _text_like(_DAY)]
# HH:MM or HH:MM:SS on the clinic's clock, so without an offset
ClockTime = Annotated[dt.time, Strict(False), _text_like(_MINUTE + r"(:[0-9]{2})?")]
# An exact moment: ISO 8601 date and time with Z or an offset
Instant = Annotated[
    AwareDatetime,
    Strict(False),
    Field(
        ge=dt.datetime.combine(MIN_DATE, dt.time.min, dt.UTC),
        le=dt.datetime.combine(MAX_DATE, dt.time.min, dt.UTC),
    ),
    _text_like(_DAY + "T" + _MINUTE + r"(:[0-9]{2}(\.[0-9]{1,6})?)?(Z|[+-][0-9]{2}:[0-9]{2})"),
]
