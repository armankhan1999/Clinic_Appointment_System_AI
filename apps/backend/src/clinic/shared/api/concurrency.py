"""Optimistic concurrency of mutable objects: `ETag` on read, `If-Match` on change (backend LLD 7.2)."""

import re
from typing import Annotated

from fastapi import Depends, Header

from clinic.shared.errors import PreconditionFailed, PreconditionRequired

_ETAG = re.compile(r'"([1-9][0-9]{0,9})"')


def etag(version: int) -> str:
    return f'"{version}"'


async def _expected_version(if_match: Annotated[str | None, Header(max_length=100)] = None) -> int:
    if if_match is None:
        raise PreconditionRequired("Send the ETag of the version you changed as If-Match.")
    found = _ETAG.fullmatch(if_match.strip())
    if found is None:  # a list, a weak tag or "*" would let a change through that nobody compared
        raise PreconditionFailed("This was changed meanwhile. Please reload it and try again.")
    return int(found.group(1))


# The version the client read. The service compares it after locking the row and raises `PreconditionFailed`.
ExpectedVersion = Annotated[int, Depends(_expected_version)]
