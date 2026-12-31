"""An object store on local disk that stands in for S3 while everything runs locally (decision D-69).

Not kept, by design for now: encryption by the adapter. Objects are plain files readable by the operating
system account that runs the process, and what is stored today holds ids, codes and times only
(shared/events.py). SSE-KMS comes with the S3 adapter, so production refuses the setting that enables this one
(LOCAL_OBJECT_DIR). Nothing expires objects here either; S3 does that with a lifecycle rule (P4-S02-T04).
One process only.
"""

import asyncio
import os
import tempfile
import threading
from pathlib import Path
from typing import Final, Self
from uuid import UUID

from clinic.config import WorkerSettings
from clinic.shared.object_store import (
    QUARANTINE,
    ObjectKey,
    ObjectNotFoundError,
    ObjectTooLargeError,
    QuarantinedObjectError,
)

_PRIVATE_DIRECTORY: Final = 0o700


class LocalObjectStore:
    """Implements `ErasableObjectStore` and `ListableObjectStore` in one directory, which must exist."""

    def __init__(self, root: Path) -> None:
        if not root.is_dir():
            raise NotADirectoryError("the local object store's directory does not exist")
        self._root = root.resolve()
        # Windows refuses to replace a file while another thread has it open, and resolving a path opens it.
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls, settings: WorkerSettings) -> Self:
        if settings.local_object_dir is None:
            raise ValueError("LOCAL_OBJECT_DIR is not set, so there is no local object store")
        return cls(settings.local_object_dir)

    async def put(self, key: ObjectKey, data: bytes) -> None:
        await asyncio.to_thread(self.write, key, data)

    async def get(self, key: ObjectKey, *, max_bytes: int) -> bytes:
        return await asyncio.to_thread(self.read, key, max_bytes)

    async def erase(self, key: ObjectKey) -> None:
        await asyncio.to_thread(self.remove, key)

    async def remaining(self, key: ObjectKey) -> int:
        return await asyncio.to_thread(self.count, key)

    async def listed(self, tenant_id: UUID, context: str) -> list[ObjectKey]:
        return await asyncio.to_thread(self.names, tenant_id, context)

    async def tenants(self, context: str) -> list[UUID]:
        return await asyncio.to_thread(self.holders, context)

    def path(self, key: ObjectKey) -> Path:
        path = self._root / str(key.tenant_id) / key.context / str(key.object_id)
        # The key cannot climb out; a link planted inside the directory could lead elsewhere.
        if path.resolve() != path:
            raise PermissionError("the object's path leads outside its tenant's directory")
        return path

    def write(self, key: ObjectKey, data: bytes) -> None:
        with self._lock:
            path = self.path(key)
        path.parent.parent.mkdir(mode=_PRIVATE_DIRECTORY, exist_ok=True)
        path.parent.mkdir(mode=_PRIVATE_DIRECTORY, exist_ok=True)
        # A complete file takes the object's name in one step: a crash leaves the old object or the new one.
        descriptor, name = tempfile.mkstemp(prefix=".partial-", dir=path.parent)  # mode 0600
        partial = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            with self._lock:
                partial.replace(path)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise

    def remove(self, key: ObjectKey) -> None:
        """A file has one version here, and no replica."""
        with self._lock:
            self.path(key).unlink(missing_ok=True)

    def count(self, key: ObjectKey) -> int:
        with self._lock:
            return 1 if self.path(key).is_file() else 0

    def names(self, tenant_id: UUID, context: str) -> list[ObjectKey]:
        """Complete objects only: a write in progress is a `.partial-` file, which is no key."""
        folder = self.path(ObjectKey(tenant_id, context, UUID(int=1))).parent
        with self._lock:
            names = sorted(each.name for each in folder.iterdir()) if folder.is_dir() else []
        keys = []
        for name in names:
            try:
                keys.append(ObjectKey.parse(f"{tenant_id}/{context}/{name}"))
            except ValueError:
                continue  # not an object: a partial write or a stray file
        return keys

    def holders(self, context: str) -> list[UUID]:
        with self._lock:
            names = sorted(each.name for each in self._root.iterdir() if each.is_dir())
        found = []
        for name in names:
            try:
                tenant_id = UUID(name)
            except ValueError:
                continue  # not a tenant's directory
            if str(tenant_id) == name and tenant_id.int != 0 and self.names(tenant_id, context):
                found.append(tenant_id)
        return found

    def read(self, key: ObjectKey, max_bytes: int) -> bytes:
        if key.context == QUARANTINE:
            raise QuarantinedObjectError("the file has not passed a malware scan")
        try:
            with self._lock, self.path(key).open("rb") as file:
                data = file.read(max_bytes + 1)
        except FileNotFoundError:
            raise ObjectNotFoundError("no object is stored under this key") from None
        if len(data) > max_bytes:
            raise ObjectTooLargeError(f"the stored object is over {max_bytes} bytes")
        return data
