"""The JSON Canonicalization Scheme, RFC 8785, for the audit hash chain (E02-S09; data LLD 5.7).

Object keys sorted by UTF-16 code units, no whitespace, strings escaped as ECMAScript's JSON.stringify does,
numbers in ECMAScript's Number::toString form. An integer beyond 2**53 is not exact as an IEEE double, so it
is written as the double nearest to it, as RFC 8785 section 3.2.2.3 requires; the chain itself writes bigint
columns as decimal strings, so only a large number inside args_json meets that rule.
"""

import json
import math
from collections.abc import Mapping, Sequence
from decimal import Decimal

type JsonValue = bool | int | float | str | Sequence[JsonValue] | Mapping[str, JsonValue] | None


class NotCanonical(ValueError):  # noqa: N818  # a value JSON cannot carry: NaN, an infinity, a non-JSON type
    pass


def canonical(value: JsonValue) -> bytes:
    """The UTF-8 bytes of `value` in RFC 8785 form."""
    return _text(value).encode("utf-8")


def _text(value: JsonValue) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int | float):
        return number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise NotCanonical("object keys are strings")
        items = sorted(value.items(), key=lambda item: _utf16(item[0]))
        return "{" + ",".join(f"{_key(key)}:{_text(item)}" for key, item in items) + "}"
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return "[" + ",".join(_text(item) for item in value) + "]"
    raise NotCanonical(f"{type(value).__name__} has no JSON form")


def _key(key: str) -> str:
    return json.dumps(key, ensure_ascii=False)


def _utf16(key: str) -> bytes:
    return key.encode("utf-16-be", "surrogatepass")


def number(value: int | float) -> str:
    """ECMAScript's Number::toString(10) of the double nearest `value`, from its shortest round-trip form."""
    try:
        as_float = float(value)
    except OverflowError:
        raise NotCanonical("the number is beyond the range of a double") from None
    if not math.isfinite(as_float):
        raise NotCanonical("JSON has no NaN or infinity")
    if as_float == 0:
        return "0"
    sign = "-" if as_float < 0 else ""
    _, digits, exponent = Decimal(repr(abs(as_float))).as_tuple()
    if not isinstance(exponent, int):  # never for a finite value
        raise NotCanonical("JSON has no NaN or infinity")
    s = "".join(map(str, digits)).rstrip("0")
    exponent += len(digits) - len(s)
    k = len(s)
    n = exponent + k  # value = 0.s * 10**n
    if k <= n <= 21:
        body = s + "0" * (n - k)
    elif 0 < n <= 21:
        body = f"{s[:n]}.{s[n:]}"
    elif -6 < n <= 0:
        body = "0." + "0" * -n + s
    else:
        power = n - 1
        mark = "+" if power >= 0 else "-"
        mantissa = s if k == 1 else f"{s[0]}.{s[1:]}"
        body = f"{mantissa}e{mark}{abs(power)}"
    return sign + body
