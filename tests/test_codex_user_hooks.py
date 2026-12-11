import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from portable_skill_learning import cli, daily, guidance, install
from portable_skill_learning.adapters import codex
from portable_skill_learning.store import Event, Store


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    home = tmp_path / "home with spaces"
    root = tmp_path / "connected"
    neighboring = tmp_path / "unconnected"
    for path in (home, root, neighboring):
        path.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for key in ("CODEX_HOME", "TRAYCER_AGENT_ID", codex.EVALUATION):
        monkeypatch.delenv(key, raising=False)
    return home, root, neighboring, Store(tmp_path / "state")


def fire(store, monkeypatch, cwd, *, user=True, turn="turn", name="UserPromptSubmit"):
    payload = {"cwd": str(cwd), "session_id": "session", "turn_id": turn, "hook_event_name": name,
               "prompt": "Prepare a synthetic brief"}
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    args = ["hook", "--scope", "user"] if user else ["hook"]
    return cli._dispatch(cli._parser().parse_args(args), store)


def test_default_setup_reuses_one_profile_file_and_checks_connected_projects(workspace, monkeypatch):
    home, root, neighboring, store = workspace
    user_file = home / ".codex/hooks.json"
    user_file.parent.mkdir()
    other = {"hooks": [{"type": "command", "command": "example startup program"}]}
    original = {"hooks": {"SessionStart": [other]}, "description": "existing"}
    user_file.write_text(json.dumps(original), encoding="utf-8")
    preview = install.setup(store, root, ["codex"], dry_run=True)
    assert [Path(path) for path in preview["codex_user_hook_files"]] == [user_file]
    assert json.loads(user_file.read_bytes()) == original and not store.database.exists()

    first = install.setup(store, root, ["codex"])
    profile_file = user_file.read_bytes()
    configured = json.loads(profile_file)
    assert configured["hooks"]["SessionStart"] == [other]
    assert all(len(configured["hooks"][event]) == 1 for event in codex.EVENTS)
    assert not (root / ".codex/hooks.json").exists()
    assert first["connections"][0]["mode"] == "user-hook"
    assert install.connected_tools(store, root, first["project"]) == {"codex"}

    fire(store, monkeypatch, neighboring)
    assert store.observations(first["project"]) == []
    second = install.setup(store, neighboring, ["codex"])
    assert user_file.read_bytes() == profile_file
    assert not (neighboring / ".codex/hooks.json").exists()
    assert {row["project"] for row in daily.run_daily(store, "standalone", [], dry_run=True)["projects"]} == {
        first["project"], second["project"]}
    fire(store, monkeypatch, neighboring)
    assert len(store.observations(second["project"])) == 1
    install.teardown(store, root)
    fire(store, monkeypatch, root)
    assert not store.observations(first["project"])
    assert install.connected_tools(store, root, first["project"]) == set()
    assert user_file.read_bytes() == profile_file


def test_user_scope_checks_separate_repository_profile_and_low_level_registration(workspace, monkeypatch):
    home, root, neighboring, store = workspace
    main = install.setup(store, root, ["codex"])["project"]
    nested = root / "nested"
    nested.mkdir()
    (nested / ".git").mkdir()
    subfolder = root / "docs"
    subfolder.mkdir()
    store.register("other", neighboring)
    store.bind("other", "codex", "standalone", "standalone", home / ".codex/sessions")
    fire(store, monkeypatch, neighboring, turn="registered-only")
    fire(store, monkeypatch, nested, turn="nested")
    monkeypatch.setenv("TRAYCER_AGENT_ID", "test-profile")
    fire(store, monkeypatch, root, turn="different-surface")
    monkeypatch.delenv("TRAYCER_AGENT_ID")
    monkeypatch.setenv(codex.EVALUATION, "1")
    fire(store, monkeypatch, root, turn="eval")
    monkeypatch.delenv(codex.EVALUATION)
    fire(store, monkeypatch, subfolder, turn="allowed")

    assert [row["turn"] for row in store.observations(main)] == ["allowed"]
    assert not store.observations("other")


def test_upgrade_preserves_previous_hook_and_processes_once(workspace, monkeypatch):
    home, root, _, store = workspace
    legacy = install.setup(store, root, ["codex"], codex_scope="project")
    path = root / ".codex/hooks.json"
    original = path.read_bytes()
    project = legacy["project"]
    advances = []
    monkeypatch.setattr(cli, "_advance", lambda _, project: advances.append(project))
    monkeypatch.setattr(cli, "_prompt_hint", lambda *args: {"observed": True})
    assert fire(store, monkeypatch, root, user=False, turn="before") == {"observed": True}
    assert not fire(store, monkeypatch, root, user=True, turn="before-upgrade")
    migrated = install.setup(store, root, ["codex"])
    assert migrated["project"] == project and path.read_bytes() == original
    assert fire(store, monkeypatch, root, user=False, turn="legacy-wins") == {"observed": True}
    assert not fire(store, monkeypatch, root, user=True, turn="legacy-wins")
    assert fire(store, monkeypatch, root, user=True, turn="user-wins") == {"observed": True}
    assert not fire(store, monkeypatch, root, user=False, turn="user-wins")
    assert len(advances) == len(store.observations(project)) == 3

    install.setup(store, root, ["codex"], codex_scope="project")
    assert not fire(store, monkeypatch, root, user=True, turn="back-to-project")
    assert fire(store, monkeypatch, root, user=False, turn="back-to-project") == {"observed": True}
    assert path.read_bytes() == original


def test_duplicate_observation_claim_is_atomic(workspace):
    _, root, _, store = workspace
    project = install.setup(store, root, ["codex"])["project"]
    event = Event(str(root), "codex", "standalone", "standalone", "session", "turn", "stop")
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda user: store.ingest(event, codex_user=user, deduplicate=True),
                                 [False, True, True, False]))
    assert sorted(outcomes) == ["duplicate", "duplicate", "duplicate", "stored"]
    assert len(store.observations(project)) == 1


def test_pending_user_event_is_rechecked_after_teardown(workspace):
    _, root, _, store = workspace
    project = install.setup(store, root, ["codex"])["project"]
    event = Event(str(root), "codex", "standalone", "standalone", "session", "turn", "stop")
    with store.connection(write=True):
        assert store.ingest(event, codex_user=True) == "spooled"
    assert list(store.inbox.glob("*-user.json"))
    install.teardown(store, root)
    assert store.drain() == 1
    assert not store.observations(project)


def test_profile_approvals_are_reported_from_user_file(workspace):
    home, root, _, store = workspace
    project = install.setup(store, root, ["codex"])["project"]
    profile = home / ".codex"
    hooks = profile / "hooks.json"
    keys = guidance.engine_hook_keys(hooks, user_scope=True)
    lines = [f"[hooks.state.'{key}']\ntrusted_hash = 'fixture-only'" for key in keys]
    (profile / "config.toml").write_text("\n".join(lines), encoding="utf-8")

    [status] = guidance.codex_approval(store, project, root)
    assert status["scope"] == "user"
    assert status["hooks_expected"] == len(codex.EVENTS)
    assert not status["folder_trusted"] and status["approved"]


def test_conflicting_installation_preserves_user_settings(workspace):
    home, root, neighboring, store = workspace
    install.setup(store, root, ["codex"])
    user_file = home / ".codex/hooks.json"
    before = user_file.read_bytes()
    other = Store(neighboring.parent / "other-state")
    with pytest.raises(ValueError, match="already owns user hooks"):
        install.setup(other, neighboring, ["codex"])
    assert user_file.read_bytes() == before and not other.database.exists()
    result = install.setup(other, neighboring, ["codex"], codex_scope="project")
    assert result["connections"][0]["mode"] == "project-hook"


def test_user_hook_removal_waits_for_linked_projects_and_preserves_other_hooks(workspace):
    home, root, _, store = workspace
    user_file = home / ".codex/hooks.json"
    user_file.parent.mkdir()
    other = {"hooks": [{"type": "command", "command": "unrelated"}]}
    user_file.write_text(json.dumps({"hooks": {"Stop": [other]}}), encoding="utf-8")
    install.setup(store, root, ["codex"])
    before = user_file.read_bytes()
    with pytest.raises(ValueError, match="Disconnect"):
        install.uninstall_codex_user(store, ["codex"])
    assert user_file.read_bytes() == before
    install.teardown(store, root)
    assert [Path(path) for path in install.uninstall_codex_user(store, ["codex"])["updated_hook_files"]] == [
        user_file]
    assert json.loads(user_file.read_bytes())["hooks"]["Stop"] == [other]
    assert not install.uninstall_codex_user(store, ["codex"])["updated_hook_files"]
