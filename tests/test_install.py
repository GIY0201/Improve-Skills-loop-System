import json
import os
import stat
from pathlib import Path

import pytest

from portable_skill_learning import install
from portable_skill_learning.adapters import antigravity
from portable_skill_learning.cli import _dispatch, _parser
from portable_skill_learning.store import Store


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = tmp_path / "a project"
    home.mkdir()
    root.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    monkeypatch.setattr(install.shutil, "which", lambda _: None)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return home, root, Store(home / ".portable-skill-learning")


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_setup_detects_clients_and_is_idempotent(sandbox):
    home, root, store = sandbox
    for directory in (
        ".codex", ".claude", ".gemini/antigravity-cli/brain", ".gemini/antigravity/brain",
        ".gemini/antigravity-acp/brain", ".traycer/host/harness-accounts/codex/example/sessions",
        ".traycer/host/harness-accounts/claude-code/example/projects",
    ):
        (home / directory).mkdir(parents=True)
    parser = _parser()
    args = ["setup", "--project", str(root)]
    dry_run = _dispatch(parser.parse_args([*args, "--dry-run"]), store)
    assert dry_run["dry_run"] and not store.directory.exists() and not list(root.iterdir())
    result = _dispatch(parser.parse_args(args), store)
    assert {(row["tool"], row["surface"]) for row in result["connections"]} == {
        ("codex", "standalone"), ("codex", "traycer-ambient"), ("codex", "traycer-managed"),
        ("claude", "standalone"), ("claude", "traycer-ambient"), ("claude", "traycer-managed"),
        ("antigravity", "standalone"), ("antigravity", "standalone-app"), ("antigravity", "traycer-acp"),
    }
    assert len(result["hook_files"]) == 2
    assert len(result["codex_user_hook_files"]) == 2
    assert not (root / ".codex/hooks.json").exists()
    paths = [Path(path) for path in result["hook_files"]]
    contents = [path.read_bytes() for path in paths]
    assert _dispatch(parser.parse_args(args), store) == result
    assert [path.read_bytes() for path in paths] == contents
    assert len(store.bindings(result["project"])) == 9
    uninstall = _dispatch(parser.parse_args(["teardown", "--project", str(root)]), store)
    assert set(uninstall["updated_hook_files"]) == set(result["hook_files"])
    assert all(not path.exists() for path in paths)
    assert all(Path(path).is_file() for path in result["codex_user_hook_files"])
    assert store.codex_user_profiles(root) == set()
    assert store.database.exists()
    assert install.teardown(store, root)["updated_hook_files"] == []


def test_adds_hooks_without_losing_other_settings_or_later_edits(sandbox):
    _, root, store = sandbox
    codex = root / ".codex/hooks.json"
    claude = root / ".claude/settings.json"
    local = root / ".claude/settings.local.json"
    other_hook = {"hooks": [{"type": "command", "command": "other-hook"}]}
    original_codex = {"description": "Existing setup", "hooks": {"Stop": [other_hook]}}
    original_claude = {"permissions": {"allow": ["Read"]}, "hooks": {"Stop": []}}
    write(codex, original_codex)
    write(claude, original_claude)
    write(local, {"env": {"EXAMPLE": "keep"}})
    if os.name == "posix":
        claude.chmod(0o640)
    install.setup(store, root, ["codex", "claude"], codex_scope="project")
    if os.name == "posix":
        assert stat.S_IMODE(claude.stat().st_mode) == 0o640
    assert read(codex)["hooks"]["Stop"][0] == other_hook
    with_extra = read(claude)
    with_extra["hooks"]["Stop"].append(other_hook)
    with_extra["model"] = "example"
    write(claude, with_extra)
    install.teardown(store, root)
    assert read(codex) == original_codex
    assert read(claude) == {**original_claude, "hooks": {"Stop": [other_hook]}, "model": "example"}
    assert read(local) == {"env": {"EXAMPLE": "keep"}}


def test_conflict_preflights_all_hooks_before_writing(sandbox):
    home, root, store = sandbox
    (home / ".gemini/antigravity-cli").mkdir(parents=True)
    agy = root / ".agents/hooks.json"
    write(agy, {antigravity.HOOK_GROUP: {"PreInvocation": []}})
    before = agy.read_bytes()
    with pytest.raises(ValueError, match="already owns"):
        install.setup(store, root, ["antigravity", "codex", "claude"])
    assert agy.read_bytes() == before
    assert not (root / ".codex").exists() and not (root / ".claude").exists()
    assert not store.database.exists()


def test_interrupted_setup_can_be_cleaned(sandbox, monkeypatch):
    _, root, store = sandbox
    write_changes = install._write_changes

    def partial(changes):
        write_changes(changes[:1])
        raise OSError("Interrupted")

    monkeypatch.setattr(install, "_write_changes", partial)
    with pytest.raises(OSError, match="Interrupted"):
        install.setup(store, root, ["codex", "claude"], codex_scope="project")
    assert (root / ".claude/settings.json").is_file()
    assert not (root / ".codex/hooks.json").exists()
    monkeypatch.setattr(install, "_write_changes", write_changes)
    install.setup(store, root, ["codex", "claude"], codex_scope="project")
    install.teardown(store, root)
    assert not (root / ".claude/settings.json").exists() and not (root / ".codex/hooks.json").exists()


def test_acp_only_does_not_install_a_hook(sandbox):
    _, root, store = sandbox
    result = install.setup(store, root, ["traycer-acp"])
    assert result["hook_files"] == []
    assert result["connections"][0]["mode"] == "import-only"
    status = store.capabilities(result["project"], "traycer-acp")[0]["states"]
    assert status["apply"]["state"] == status["compare"]["state"] == "unsupported"
    assert not list(root.iterdir())


def test_input_only_antigravity_hook_upgrades_and_recovers_after_interruption(sandbox, monkeypatch):
    home, root, store = sandbox
    (home / ".gemini/antigravity-cli").mkdir(parents=True)
    path = root / ".agents/hooks.json"
    write(path, {"unrelated": {"enabled": False}})
    generated = antigravity.generated_hooks

    def input_only(store):
        settings = generated(store)
        del settings[antigravity.HOOK_GROUP]["Stop"]
        return settings

    monkeypatch.setattr(antigravity, "generated_hooks", input_only)
    install.setup(store, root, ["antigravity"])
    assert set(read(path)[antigravity.HOOK_GROUP]) == {"PreInvocation"}
    monkeypatch.setattr(antigravity, "generated_hooks", generated)

    def stopped(_):
        raise OSError("Interrupted")

    write_changes = install._write_changes
    monkeypatch.setattr(install, "_write_changes", stopped)
    with pytest.raises(OSError, match="Interrupted"):
        install.setup(store, root, ["antigravity"])
    monkeypatch.setattr(install, "_write_changes", write_changes)
    install.setup(store, root, ["antigravity"])
    assert read(path)[antigravity.HOOK_GROUP] == generated(store)[antigravity.HOOK_GROUP]
    install.teardown(store, root)
    assert read(path) == {"unrelated": {"enabled": False}}
