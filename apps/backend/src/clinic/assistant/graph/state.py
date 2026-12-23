"""What a conversation's checkpoint holds (E10-S01-T02, E10-S08-T02, T04; backend LLD 9.2).

Only redacted text is kept: the patient's words with placeholders and the model's replies as it wrote them,
for the last ten exchanges. A staged booking change waits here for the patient's Confirm tap instead of in
process memory, so a restart keeps it and erasing the thread removes it (E02-S07). The per-turn fields
(`action`, `buttons`, `outcome`, `guard`) are overwritten by every turn. The patient's own words and the
reply as sent are never state: they live on the turn's context only (`nodes.TurnContext`).
"""

from typing import Annotated, Final, TypedDict

MAX_EXCHANGES: Final = 10


class Exchange(TypedDict):
    user: str  # redacted
    reply: str  # as the model wrote it, placeholders kept


class Pending(TypedDict):
    token: str
    kind: str  # book, cancel or reschedule
    params: dict[str, str]
    expires_at: str  # ISO 8601, UTC


class Offer(TypedDict):
    """Choices a code-rendered list offered as buttons (E10-S01-T03): ids and ISO times only."""

    token: str
    kind: str  # slot
    options: list[dict[str, str]]
    expires_at: str  # ISO 8601, UTC


def keep_last_exchanges(current: list[Exchange] | None, new: list[Exchange] | None) -> list[Exchange]:
    """The reducer of `exchanges`: a turn appends its exchange; only the last ten stay."""
    return [*(current or []), *(new or [])][-MAX_EXCHANGES:]


class AssistantState(TypedDict, total=False):
    exchanges: Annotated[list[Exchange], keep_last_exchanges]
    pending: Pending | None
    offer: Offer | None
    route: str | None  # the last turn's subgraph: a message no rule routes continues there
    # Counts only (backend LLD 9.10): failed tool calls since the conversation began or since its last turn
    # on the larger model, and how many turns used it, which bounds what one patient spends on it.
    failed_tools: int
    hard_turns: int
    language: str
    # This turn: a button payload, fixed button rows and how the turn ended; never the patient's words
    action: str | None
    buttons: list[list[dict[str, str]]]
    outcome: str
    guard: str | None
