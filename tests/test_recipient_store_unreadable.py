"""A recipient directory that cannot be read must not be erased by the next write.

`RecipientStore.remember()` runs on **every** accepted inbound message
(`integration.attach_scheduler_to_tool`), and it reads the whole directory,
mutates the dict, and writes the whole file back. `_load_unlocked` used to turn
any read failure -- a file caught mid-`os.replace`, a partially written one
after a crash, a wrong-typed `recipients` -- into `{}`, so the write that
followed replaced the directory with a single entry.

`task_store` guards the identical write and says why:

    with self.lock:
        # Strict: saving over a store that failed to load would erase it.
        tasks = self.load_tasks(strict=True)

The directory is what routes a scheduled delivery back through the instance
that first saw the contact (`_recover_instance_id_from_directory`), so losing it
is not cosmetic: the channels whose entries vanished can no longer be resolved
to their login.

Not overwriting is only half of it. A file that can never be parsed again also
freezes the directory: the warning repeats on every message, `get()` and
`list()` stay empty, and no new contact is learned until someone edits the file
by hand. So the two failures are handled differently -- an `OSError` (transient)
leaves the file alone, while unparseable content or the wrong shape is moved
aside once and the store starts fresh.
"""
import json
import os
from pathlib import Path

import pytest

from agent.tools.scheduler import recipient_store as store_module
from agent.tools.scheduler.recipient_store import RecipientStore

CORRUPT = b'{"version": 1, "recipients": {"weixin:ada": {'


def _store(tmp_path, payload=CORRUPT):
    path = tmp_path / "recipients.json"
    path.write_bytes(payload)
    return RecipientStore(str(path)), path


def _aside(path):
    return Path(str(path) + ".unreadable")


def test_unparseable_content_is_moved_aside_and_the_store_starts_fresh(tmp_path):
    store, path = _store(tmp_path)

    store.remember("feishu", "u-1", name="Ada")

    assert _aside(path).read_bytes() == CORRUPT, "the bytes must stay recoverable"
    assert list(json.loads(path.read_text(encoding="utf-8"))["recipients"]) == ["feishu:u-1"]
    assert store.get("feishu", "u-1")["name"] == "Ada", "the store is writable again"


def test_repeated_inbound_messages_do_not_keep_moving_the_file(tmp_path):
    """`remember` runs per message; the move must happen once, not every time."""
    store, path = _store(tmp_path)

    for n in range(5):
        store.remember("feishu", f"u-{n}", name=f"U{n}")

    assert _aside(path).read_bytes() == CORRUPT, "the original is still the original"
    assert len(store.list()) == 5, "and every contact since was learned"


@pytest.mark.parametrize("payload", [
    b'{"version": 1, "recipients": []}',   # wrong-typed container
    b"[]",                                  # a top-level list, `value.get` used to raise
    b"null",
    b"",
])
def test_content_of_the_wrong_shape_starts_a_fresh_directory(tmp_path, payload):
    store, path = _store(tmp_path, payload)

    store.remember("feishu", "u-1", name="Ada")

    assert _aside(path).read_bytes() == payload
    assert store.get("feishu", "u-1")["name"] == "Ada"


def test_reads_do_not_raise_on_content_of_the_wrong_shape(tmp_path):
    """`[]` used to surface as AttributeError out of `get()` and `list()`."""
    store, _ = _store(tmp_path, b"[]")

    assert store.get("weixin", "ada") is None
    assert store.list() == []


def test_a_transient_os_error_leaves_the_file_alone(tmp_path, monkeypatch):
    """A rename in flight or a locked file is worth retrying, not setting aside."""
    store, path = _store(tmp_path)

    def boom(_handle):
        raise OSError("resource temporarily unavailable")

    monkeypatch.setattr(store_module.json, "load", boom)

    store.remember("feishu", "u-1", name="Ada")

    assert path.read_bytes() == CORRUPT, "the file was overwritten"
    assert not _aside(path).exists(), "a transient failure must not move the file"
    assert store.get("weixin", "ada") is None, "reading stays a miss rather than an error"
    assert store.list() == []


def test_a_file_that_cannot_be_moved_aside_is_not_replaced(tmp_path, monkeypatch):
    """Neither readable nor renameable: the bytes must survive somewhere."""
    store, path = _store(tmp_path)

    def refuse(_src, _dst):
        raise OSError("access is denied")

    monkeypatch.setattr(store_module.os, "replace", refuse)

    store.remember("feishu", "u-1", name="Ada")

    assert path.read_bytes() == CORRUPT
    assert not _aside(path).exists()


def test_a_healthy_directory_still_accumulates(tmp_path):
    path = tmp_path / "recipients.json"
    store = RecipientStore(str(path))
    store.remember("weixin", "ada", name="Ada", instance_id="bot:west")

    store.remember("feishu", "u-1", name="Bob")

    reopened = RecipientStore(str(path))
    assert reopened.get("bot:west", "ada")["name"] == "Ada"
    assert reopened.get("feishu", "u-1")["name"] == "Bob"
    assert len(reopened.list()) == 2
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1
    assert not _aside(path).exists(), "a healthy store is never moved aside"


def test_the_save_still_goes_through_a_temporary_sibling(tmp_path, monkeypatch):
    """A crash mid-write must not be the thing that creates the broken file."""
    path = tmp_path / "recipients.json"
    store = RecipientStore(str(path))
    seen = []

    real_replace = os.replace

    def record(src, dst):
        seen.append((str(src), str(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(store_module.os, "replace", record)

    store.remember("feishu", "u-1", name="Ada")

    assert seen == [(str(path) + ".tmp", str(path))]


def test_a_directory_saved_with_a_bom_is_still_read(tmp_path):
    """Notepad can save UTF-8 with a BOM; the contacts must not be set aside."""
    store, path = _store(tmp_path, b"\xef\xbb\xbf" + json.dumps({
        "version": 1,
        "recipients": {"weixin:ada": {"channel_type": "weixin", "receiver": "ada", "name": "Ada"}},
    }).encode("utf-8"))

    store.remember("feishu", "u-1", name="Bob")

    assert [item["name"] for item in store.list()] == ["Bob", "Ada"]
    assert not _aside(path).exists()
