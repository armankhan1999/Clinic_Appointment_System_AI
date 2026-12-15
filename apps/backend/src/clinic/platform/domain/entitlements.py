"""Which features and limits a tenant holds at one moment (ADR-227; data LLD 3.2).

Pure rules: no I/O and no clock reads. Times are the database's, see `EntitlementSnapshot`.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

type FeatureKind = Literal["switch", "limit"]
type Source = Literal["override", "pilot", "plan"]

# The first source with a row in effect decides, whether that row turns the feature on or off.
PRECEDENCE: Final[tuple[Source, ...]] = ("override", "pilot", "plan")


@dataclass(frozen=True, slots=True)
class Feature:
    """A switch or a limit of the catalogue, with what every plan gives: the least any tenant has."""

    name: str
    kind: FeatureKind
    in_every_plan: bool
    lowest_limit: int


@dataclass(frozen=True, slots=True)
class Grant:
    """One entitlement row of a tenant. An override that nobody approved is a request and never gets here."""

    source: Source
    enabled: bool
    limit: int | None
    effective_from: datetime
    effective_to: datetime | None

    def in_effect(self, at: datetime) -> bool:
        return self.effective_from <= at and (self.effective_to is None or at < self.effective_to)


@dataclass(frozen=True, slots=True)
class EntitlementSnapshot:
    """The catalogue and one tenant's rows, read together at `as_of` on the database's clock."""

    as_of: datetime
    features: Mapping[str, Feature]
    grants: Mapping[str, tuple[Grant, ...]]

    def grant_for(self, code: str, at: datetime) -> Grant | None:
        """The row that decides `code` at `at`; of two overlapping rows of one source, the later one."""
        current = [grant for grant in self.grants.get(code, ()) if grant.in_effect(at)]
        for source in PRECEDENCE:
            rows = [grant for grant in current if grant.source == source]
            if rows:
                return max(rows, key=lambda grant: grant.effective_from)
        return None
