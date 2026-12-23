"""Turns Pydantic's errors into the `errors[]` of a 422 (backend LLD 6.5, 11.1; security part 35).

Only the field, a stable code and our own text leave the process. Pydantic's `input`, `msg` and `ctx` can
quote the rejected value, which may be a patient's phone number or a password, so `input` and `msg` are never
read and `ctx` only for limits that our own models declare.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from clinic.shared.api.schemas import MAX_PAGE_SIZE
from clinic.shared.errors import FieldProblem

# One request can hold thousands of unknown fields; the answer lists no more than a page of them.
MAX_REPORTED_ERRORS: Final = MAX_PAGE_SIZE

# An unknown field's name is the client's own text, so it is repeated only when it looks like a field name.
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")

_WHOLE_NUMBER = ("wrong_type", "Must be a whole number.")
_TRUE_OR_FALSE = ("wrong_type", "Must be true or false.")
_OBJECT = ("wrong_type", "Must be an object.")
_FORMAT = ("invalid_format", "The format is not valid.")
_FIXED: Final[Mapping[str, tuple[str, str]]] = {
    "missing": ("required", "This field is required."),
    "extra_forbidden": ("unknown_field", "Unknown field."),
    "null_not_allowed": ("null_not_allowed", "Leave the field out to keep its value."),
    "hidden_characters": ("hidden_characters", "Remove the hidden characters from this text."),
    "json_invalid": ("invalid_json", "The request body is not valid JSON."),
    "string_type": ("wrong_type", "Must be text."),
    "uuid_type": ("wrong_type", "Must be text."),
    "int_type": _WHOLE_NUMBER,
    "int_parsing": _WHOLE_NUMBER,
    "int_from_float": _WHOLE_NUMBER,
    "int_parsing_size": ("out_of_range", "The number is too large."),
    "bool_type": _TRUE_OR_FALSE,
    "bool_parsing": _TRUE_OR_FALSE,
    "list_type": ("wrong_type", "Must be a list."),
    "model_type": _OBJECT,
    "model_attributes_type": _OBJECT,
    "string_pattern_mismatch": _FORMAT,
    "string_unicode": _FORMAT,
    "timezone_aware": _FORMAT,
}
# Pydantic type: (code, the limit in ctx, text)
_LIMITS: Final[Mapping[str, tuple[str, str, str]]] = {
    "string_too_short": ("too_short", "min_length", "Length must be at least {}."),
    "string_too_long": ("too_long", "max_length", "Length must be at most {}."),
    "too_short": ("too_short", "min_length", "Must have at least {} items."),
    "too_long": ("too_long", "max_length", "Must have at most {} items."),
    "greater_than_equal": ("out_of_range", "ge", "Must be at least {}."),
    "greater_than": ("out_of_range", "gt", "Must be more than {}."),
    "less_than_equal": ("out_of_range", "le", "Must be at most {}."),
    "less_than": ("out_of_range", "lt", "Must be less than {}."),
    "literal_error": ("not_allowed", "expected", "Must be {}."),
    "enum": ("not_allowed", "expected", "Must be {}."),
}


def union_tag(name: str) -> str:
    """A `Discriminator` tag. Pydantic adds the tag to the error's path; `rejected_fields` drops it."""
    return f"<{name}>"


@dataclass(frozen=True)
class RejectedField:
    source: str  # body, query or path
    path: tuple[str | int, ...]
    code: str
    message: str

    @property
    def name(self) -> str:
        """`body.patient.phone`: the Phase 1 name in `error.details.fields`."""
        return ".".join(str(part) for part in (self.source, *self.path))

    @property
    def problem(self) -> FieldProblem:
        return FieldProblem("".join(f"/{part}" for part in self.path), self.code, self.message)


def rejected_fields(errors: Sequence[Mapping[str, Any]]) -> list[RejectedField]:
    return [_rejected_field(error) for error in errors[:MAX_REPORTED_ERRORS]]


def _rejected_field(error: Mapping[str, Any]) -> RejectedField:
    kind = str(error["type"])
    source, *path = error["loc"]
    if kind == "json_invalid":
        path = []  # the position in the text, not a field
    elif kind == "extra_forbidden" and not _FIELD_NAME.fullmatch(str(path[-1])):
        path.pop()  # the object that holds the field is named instead
    path = [part for part in path if not (isinstance(part, str) and part.startswith("<"))]
    code, message = _describe(kind, error.get("ctx") or {})
    return RejectedField(str(source), tuple(path), code, message)


def _describe(kind: str, context: Mapping[str, Any]) -> tuple[str, str]:
    if kind in _FIXED:
        return _FIXED[kind]
    if kind in _LIMITS:
        code, limit, text = _LIMITS[kind]
        return code, text.format(context[limit])
    if kind.endswith("_type"):
        return "wrong_type", "The type is not valid."
    if kind.endswith("_parsing"):
        return _FORMAT
    return "invalid_value", "The value is not valid."
