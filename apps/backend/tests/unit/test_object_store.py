"""The object store port and its local-disk adapter (P4-S02-T03; backend LLD 8.1; CTL-18; decision D-69).

Every key is `<tenant id>/<context>/<object id>`, built from typed ids, so no outside text becomes a path.
The adapter stands in for S3: whole objects or nothing, bounded reads, and nothing outside its directory.
"""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

import pytest

from clinic.config import WorkerSettings
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.object_store import (
    ObjectKey,
    ObjectNotFoundError,
    ObjectStore,
    ObjectTooLargeError,
    QuarantinedObjectError,
)

from .messaging_doubles import TENANT_A, TENANT_B

EVENT = UUID("0193f6c2-7b1e-7c4a-9d0e-2f5a1c3b8e47")
KEY_A = ObjectKey(TENANT_A, "messages", EVENT)
KEY_B = ObjectKey(TENANT_B, "messages", EVENT)
LIMIT = 1024


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "objects"
    root.mkdir()
    return root


@pytest.fixture
def store(root: Path) -> LocalObjectStore:
    return LocalObjectStore(root)


def files(root: Path) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


# --- keys ---


def test_a_key_starts_with_the_tenant_and_round_trips() -> None:
    assert str(KEY_A) == f"{TENANT_A}/messages/{EVENT}"
    assert ObjectKey.parse(str(KEY_A)) == KEY_A


@pytest.mark.parametrize(
    "text",
    [
        "",
        "/",
        f"{TENANT_A}",
        f"{TENANT_A}/messages",
        f"{TENANT_A}/messages/",
        f"{TENANT_A}/messages/{EVENT}/more",
        f"/{TENANT_A}/messages/{EVENT}",
        f"{TENANT_A}/messages/..",
        f"../{TENANT_A}/{EVENT}",
        f"{TENANT_A}/../{EVENT}",
        f"{TENANT_A}/..%2f/{EVENT}",
        f"{TENANT_A}\\messages\\{EVENT}",
        f"C:/messages/{EVENT}",
        f"{TENANT_A}/Messages/{EVENT}",
        f"{TENANT_A}/messages/{str(EVENT).upper()}",
        f"{TENANT_A}/messages/{EVENT.hex}",
        f"{TENANT_A}/messages/{EVENT}\n",
        f"{TENANT_A}/messages/{EVENT}\0.json",
        f"{UUID(int=0)}/messages/{EVENT}",
    ],
)
def test_text_that_is_not_exactly_a_key_is_refused_without_echoing_it(text: str) -> None:
    with pytest.raises(ValueError, match="object key") as caught:
        ObjectKey.parse(text)
    if text.strip("/\\. "):
        assert text not in str(caught.value)


@pytest.mark.parametrize("context", ["", "..", "a/b", "a\\b", "Messages", "a b", "c:"])
def test_a_context_is_one_lower_case_word(context: str) -> None:
    with pytest.raises(ValueError, match="object key"):
        ObjectKey(TENANT_A, context, EVENT)


def test_a_key_needs_a_tenant() -> None:
    with pytest.raises(ValueError, match="object key"):
        ObjectKey(UUID(int=0), "messages", EVENT)


# --- the local-disk adapter ---


async def test_an_object_is_stored_under_its_tenants_prefix_and_read_back(
    store: LocalObjectStore, root: Path
) -> None:
    port: ObjectStore = store
    await port.put(KEY_A, b"one")
    assert files(root) == [str(KEY_A)]
    assert await port.get(KEY_A, max_bytes=LIMIT) == b"one"


async def test_tenants_do_not_share_objects(store: LocalObjectStore) -> None:
    await store.put(KEY_A, b"tenant a")
    with pytest.raises(ObjectNotFoundError):
        await store.get(KEY_B, max_bytes=LIMIT)
    await store.put(KEY_B, b"tenant b")
    assert await store.get(KEY_A, max_bytes=LIMIT) == b"tenant a"


async def test_a_second_put_replaces_the_object(store: LocalObjectStore, root: Path) -> None:
    await store.put(KEY_A, b"a longer first version")
    await store.put(KEY_A, b"second")
    assert await store.get(KEY_A, max_bytes=LIMIT) == b"second"
    assert files(root) == [str(KEY_A)]


async def test_a_missing_object_is_reported_without_its_path(store: LocalObjectStore, root: Path) -> None:
    with pytest.raises(ObjectNotFoundError) as caught:
        await store.get(KEY_A, max_bytes=LIMIT)
    assert str(root) not in str(caught.value)


async def test_a_read_is_bounded(store: LocalObjectStore) -> None:
    await store.put(KEY_A, b"x" * LIMIT)
    assert len(await store.get(KEY_A, max_bytes=LIMIT)) == LIMIT
    with pytest.raises(ObjectTooLargeError):
        await store.get(KEY_A, max_bytes=LIMIT - 1)


async def test_nothing_is_read_out_of_quarantine_and_the_answer_does_not_say_what_is_there(
    store: LocalObjectStore,
) -> None:
    """ADR-211: every adapter of the port refuses this, so each needs this test."""
    waiting, absent = ObjectKey(TENANT_A, "quarantine", EVENT), ObjectKey(TENANT_B, "quarantine", EVENT)
    await store.put(waiting, b"not scanned yet")
    said = set()
    for key in (waiting, absent):
        with pytest.raises(QuarantinedObjectError) as caught:
            await store.get(key, max_bytes=LIMIT)
        said.add(str(caught.value))
    assert len(said) == 1


async def test_a_write_that_fails_half_way_leaves_the_old_object_and_no_litter(
    store: LocalObjectStore, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await store.put(KEY_A, b"first")

    def disk_full(_descriptor: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", disk_full)
    with pytest.raises(OSError, match="No space"):
        await store.put(KEY_A, b"second")
    assert await store.get(KEY_A, max_bytes=LIMIT) == b"first"
    assert files(root) == [str(KEY_A)]


async def test_an_object_is_replaced_and_never_rewritten_in_place(
    store: LocalObjectStore, tmp_path: Path
) -> None:
    """So a crash at any moment leaves a whole object: a second name of the old file still holds all of it."""
    await store.put(KEY_A, b"first")
    (tmp_path / "old").hardlink_to(store.path(KEY_A))
    await store.put(KEY_A, b"second")
    assert (tmp_path / "old").read_bytes() == b"first"
    assert await store.get(KEY_A, max_bytes=LIMIT) == b"second"


async def test_writers_and_readers_of_one_key_never_see_part_of_an_object(store: LocalObjectStore) -> None:
    versions = [bytes([n]) * 200_000 for n in range(1, 9)]
    await store.put(KEY_A, versions[0])
    with ThreadPoolExecutor(max_workers=8) as pool:
        writes = [pool.submit(store.write, KEY_A, data) for data in versions for _ in range(5)]
        reads = [pool.submit(store.read, KEY_A, 200_000) for _ in range(40)]
        for write in writes:
            write.result(timeout=30)
        assert {read.result(timeout=30) for read in reads} <= set(versions)


def link_directory(link: Path, target: Path) -> None:
    """A directory link that needs no special right: a junction on Windows, a symbolic link elsewhere."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


async def test_a_link_inside_the_store_never_leads_out_of_it(
    store: LocalObjectStore, root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    (outside / "messages").mkdir(parents=True)
    (outside / "messages" / str(EVENT)).write_bytes(b"not ours")
    link_directory(root / str(TENANT_A), outside)
    with pytest.raises(PermissionError, match="outside"):
        await store.get(KEY_A, max_bytes=LIMIT)
    with pytest.raises(PermissionError, match="outside"):
        await store.put(KEY_A, b"overwritten")
    assert (outside / "messages" / str(EVENT)).read_bytes() == b"not ours"


async def test_a_link_to_another_tenants_prefix_is_not_followed(store: LocalObjectStore, root: Path) -> None:
    await store.put(KEY_B, b"tenant b")
    link_directory(root / str(TENANT_A), root / str(TENANT_B))
    with pytest.raises(PermissionError, match="outside"):
        await store.get(KEY_A, max_bytes=LIMIT)


def test_the_root_must_be_an_existing_directory(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        LocalObjectStore(tmp_path / "absent")


# --- settings ---


def worker_settings(**values: object) -> WorkerSettings:
    return WorkerSettings.model_validate(
        {"env": "test", "db_host": "db.example.test", "db_app_password": "made-up-app-password", **values}
    )


async def test_the_store_takes_its_root_from_the_settings(root: Path) -> None:
    store = LocalObjectStore.from_settings(worker_settings(local_object_dir=str(root)))
    await store.put(KEY_A, b"one")
    assert files(root) == [str(KEY_A)]


def test_without_the_setting_there_is_no_local_store() -> None:
    with pytest.raises(ValueError, match="LOCAL_OBJECT_DIR"):
        LocalObjectStore.from_settings(worker_settings())
