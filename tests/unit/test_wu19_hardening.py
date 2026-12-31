import json
import time

import pytest

from lco.application.logging_setup import configure_logging
from lco.orchestrator.persistence import PersistenceLockError, JsonPersistence, persistence_lock


def test_persistence_schema_and_legacy_data(tmp_path):
    store = JsonPersistence(tmp_path)
    store.save("value", {"status": "ok"})
    assert store.load("value")["_schema_version"] == 2
    (tmp_path / "legacy.json").write_text(json.dumps({"status": "legacy"}), encoding="utf-8")
    assert store.load("legacy")["status"] == "legacy"


def test_corrupt_and_empty_json_are_rejected(tmp_path):
    store = JsonPersistence(tmp_path)
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        store.load("bad")
    (tmp_path / "empty.json").write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        store.load("empty")


def test_lock_conflict_and_stale_recovery(tmp_path):
    store = JsonPersistence(tmp_path)
    with persistence_lock(tmp_path):
        with pytest.raises(PersistenceLockError):
            store.save("blocked", {"x": 1})
    lock = tmp_path / ".lco.persistence.lock"
    lock.write_text("stale", encoding="utf-8")
    old = time.time() - 20
    import os
    os.utime(lock, (old, old))
    store.save("recovered", {"x": 1})
    assert store.load("recovered")["x"] == 1


def test_rotating_logging_creates_file(tmp_path):
    logger = configure_logging(tmp_path)
    logger.info("hardening smoke")
    assert (tmp_path / "lco.log").exists()
