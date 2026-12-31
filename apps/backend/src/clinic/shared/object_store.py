"""The object store port: whole objects under tenant-prefixed keys (backend LLD 8.1; CTL-18; ADR-211).

Today `LocalObjectStore` implements it on local disk (decision D-69); an S3 adapter with SSE-KMS implements
the same protocol with the cloud work. An `ObjectKey` is the only way to name an object, and it is built from
typed ids, so no adapter ever turns text from outside into a path or a key.
"""

import re
from dataclasses import dataclass
from typing import Final, Protocol, Self
from uuid import UUID

# The context of uploads that no malware scan has passed yet (shared/uploads.py).
QUARANTINE: Final = "quarantine"
_CONTEXT: Final = re.compile(r"[a-z]+(?:-[a-z]+)*")


class ObjectNotFoundError(LookupError):
    """No object is stored under the key."""


class ObjectTooLargeError(ValueError):
    """The stored object is larger than the reader allows."""


class QuarantinedObjectError(RuntimeError):
    """The object is an upload that no malware scan has passed. Not an OSError: a retry does not change it."""


@dataclass(frozen=True, slots=True)
class ObjectKey:
    """`<tenant id>/<context>/<object id>`; the tenant is the one the calling code already trusts."""

    tenant_id: UUID
    context: str  # which part of the product owns the object, for example messages
    object_id: UUID

    def __post_init__(self) -> None:
        if self.tenant_id.int == 0 or not _CONTEXT.fullmatch(self.context):
            raise ValueError("object key needs a tenant and a context of lower-case words joined by hyphens")

    def __str__(self) -> str:
        return f"{self.tenant_id}/{self.context}/{self.object_id}"

    @classmethod
    def parse(cls, text: str) -> Self:
        """The key `text` spells exactly; ValueError, without the text, for anything else."""
        parts = text.split("/")
        if len(parts) == 3:
            try:
                key = cls(UUID(parts[0]), parts[1], UUID(parts[2]))
            except ValueError:
                pass
            else:
                # UUID() also accepts upper case, braces and no hyphens; one object has one spelling.
                if str(key) == text:
                    return key
        raise ValueError("object key is not <tenant id>/<context>/<object id>")


class ObjectStore(Protocol):
    """Every call is bounded in time by its adapter and raises OSError when the store cannot be reached."""

    async def put(self, key: ObjectKey, data: bytes) -> None:
        """Store `data` whole, replacing any object under `key`; a reader never sees part of it."""
        ...

    async def get(self, key: ObjectKey, *, max_bytes: int) -> bytes:
        """The object; ObjectNotFoundError if there is none, ObjectTooLargeError above `max_bytes`.

        Every adapter raises QuarantinedObjectError for a key in `QUARANTINE`, stored or not: only the
        malware scanner reads there, with access of its own (ADR-211).
        """
        ...


class ErasableObjectStore(ObjectStore, Protocol):
    """A store the erasure removes a person's objects from for good (E02-S06-AC2)."""

    async def erase(self, key: ObjectKey) -> None:
        """Remove every stored version of the object in every copy the store keeps; nothing to do when none is
        stored. The S3 adapter deletes each version in the Mumbai bucket and in the `ap-south-2` replica
        explicitly, because replication does not carry version deletes."""
        ...

    async def remaining(self, key: ObjectKey) -> int:
        """How many versions of the object are still stored, across every copy: 0 after `erase`."""
        ...


class ListableObjectStore(ObjectStore, Protocol):
    """A store whose objects in one context can be listed: the erasure replay log (data LLD 5.4)."""

    async def listed(self, tenant_id: UUID, context: str) -> list[ObjectKey]:
        """Every object stored under `<tenant id>/<context>/`, in key order; none when there is nothing."""
        ...

    async def tenants(self, context: str) -> list[UUID]:
        """Every tenant with at least one object under `<tenant id>/<context>/`, in id order."""
        ...
