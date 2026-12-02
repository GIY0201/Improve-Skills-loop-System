import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from portable_skill_learning.store import Event, Store


@pytest.fixture
def registered(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    store = Store(tmp_path / "state", timeout=0.01)
    store.register("p1", root)
    store.bind("p1", "codex", "standalone", "ambient", tmp_path / "sessions")
    return store, root


def event(root, **changes):
    return replace(Event(str(root), "codex", "standalone", "ambient",
                         "session", "turn", "input"), **changes)


def test_one_row_per_native_turn_and_replayed_stop_remains_an_observation(registered):
    store, root = registered
    assert store.ingest(event(root)) == "stored"
    assert store.ingest(event(root, kind="stop")) == "stored"
    assert store.ingest(event(root, kind="stop", active=True)) == "stored"
    assert store.ingest(event(root, kind="stop", active=True)) == "stored"
    assert store.ingest(event(root, turn="child", kind="child")) == "stored"
    assert store.ingest(event(root, turn="other")) == "stored"
    assert [row["turn"] for row in store.work("p1")] == ["other", "turn"]
    assert all(row["state"] == "observed" for row in store.work("p1"))
    assert len(store.observations("p1")) == 5
    store.finish(store.work("p1")[1], "confirmed", "native task_complete", "input-1")
    assert store.work("p1")[1]["state"] == "confirmed"


def test_project_scope_and_evaluation_omission(registered, tmp_path):
    store, root = registered
    another = tmp_path / "another"
    another.mkdir()
    store.register("p2", another)
    store.bind("p2", "codex", "standalone", "ambient", tmp_path / "sessions")
    for folder in (root, another):
        assert store.ingest(event(folder)) == "stored"
    assert store.ingest(event(root, evaluation=True)) == "excluded"
    assert store.ingest(event(tmp_path)) == "outside-project"
    assert len(store.observations("p1")) == len(store.observations("p2")) == 1
    nested = root / "nested"
    nested.mkdir()
    store.register("overlap", nested)
    assert store.ingest(event(nested)) == "ambiguous-project"
    with pytest.raises(ValueError, match="owned"):
        store.register("conflict", root)
    store.bind("p1", "codex", "traycer-managed", "sample", tmp_path / "sessions")
    assert store.ingest(event(root, surface="traycer-managed", profile="sample")) == "source-conflict"
    assert store.work("p1")[0]["state"] == "observed"
    assert store.ingest(event(root, turn="later", surface="traycer-managed", profile="sample")) == "source-conflict"
    assert store.ingest(event(root, profile="unbound")) == "unbound"


def test_lock_spools_distinct_events_and_restart_drains_once(registered):
    store, root = registered
    with sqlite3.connect(store.database) as locked:
        locked.execute("BEGIN IMMEDIATE")
        batch = [event(root), event(root), event(root, kind="stop")]
        with ThreadPoolExecutor(max_workers=3) as pool:
            assert set(pool.map(store.ingest, batch)) == {"spooled"}
        assert len(list(store.inbox.glob("*.json"))) == 2
        assert not store.work("p1")
    restarted = Store(store.directory, timeout=.01)
    assert restarted.drain() == 2
    assert restarted.drain() == 0
    assert len(restarted.observations("p1")) == 2
    assert len(restarted.work("p1")) == 1
    assert restarted.work("p1")[0]["state"] == "observed"


def test_spool_accepts_a_duplicate_when_windows_denies_replacement(registered, monkeypatch):
    store, root = registered
    replace_path = Path.replace

    def deny_replacing_existing_file(source, target):
        if target.parent == store.inbox and target.exists():
            raise PermissionError("a duplicate destination is still open")
        return replace_path(source, target)

    monkeypatch.setattr(Path, "replace", deny_replacing_existing_file)
    with sqlite3.connect(store.database) as locked:
        locked.execute("BEGIN IMMEDIATE")
        assert store.ingest(event(root)) == "spooled"
        assert store.ingest(event(root)) == "spooled"
        entry, = store.inbox.glob("*.json")
        entry.write_text("different content", encoding="utf-8")
        with pytest.raises(PermissionError):
            store.ingest(event(root))
        assert store.inbox.exists() and not list(store.inbox.glob("*.pending"))


def test_doctor_retains_distinct_capability_states(registered):
    store, _ = registered
    states = store.capabilities("p1", "standalone")[0]["states"]
    assert {state["state"] for state in states.values()} == {"untested"}
    store.set_capability("p1", "codex", "standalone", "ambient", "collect",
                         "insufficient", "completion was not written")
    store.set_capability("p1", "codex", "standalone", "ambient", "compare",
                         "permission", "selected profile needs login")
    states = store.capabilities("p1", "standalone")[0]["states"]
    assert [states[key]["state"] for key in ("collect", "apply", "compare")] == [
        "insufficient", "untested", "permission"
    ]
    assert json.loads(json.dumps(states)) == states
