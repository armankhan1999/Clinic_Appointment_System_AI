"""Where a staff request came from, for audit rows and security events (CTL-57)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Origin:
    """The browser's address and user agent; never a token or cookie."""

    ip: str | None
    user_agent: str | None
