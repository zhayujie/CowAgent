"""A failed read of the device files must not cost anyone their pairing."""

import builtins
import json

import pytest

from channel.web.core import devices, identity


@pytest.fixture
def device_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(devices, "get_device_dir", lambda: str(tmp_path))
    monkeypatch.setattr(identity, "get_device_dir", lambda: str(tmp_path))
    monkeypatch.setattr(devices, "_cache", None)
    monkeypatch.setattr(identity, "_id", None)
    return tmp_path


def _fail_reads(monkeypatch, name):
    real = builtins.open

    def flaky(path, mode="r", *args, **kwargs):
        if str(path).endswith(name) and "r" in mode:
            raise OSError(24, "Too many open files")
        return real(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", flaky)


def test_paired_devices_survive_a_failed_read(device_dir, monkeypatch):
    _, phone = devices.add("Phone", "android")
    monkeypatch.setattr(devices, "_cache", None)  # the server restarts
    with monkeypatch.context() as m:
        _fail_reads(m, "devices.json")
        assert devices.verify(phone) is None
        _, laptop = devices.add("Laptop", "desktop")
        assert devices.verify(laptop)

    assert devices.verify(phone)
    assert devices.verify(laptop)
    devices.rename(devices.device_id_of(phone), "My phone")
    saved = json.loads((device_dir / "devices.json").read_text(encoding="utf-8"))
    assert {d["name"] for d in saved["devices"]} == {"My phone", "Laptop"}
    assert not any(key.startswith("_") for key in saved)


def test_device_id_survives_a_failed_read(device_dir, monkeypatch):
    first = identity.device_id()
    monkeypatch.setattr(identity, "_id", None)
    with monkeypatch.context() as m:
        _fail_reads(m, identity._ID_FILE)
        assert identity.device_id() == ""
    assert identity.device_id() == first
